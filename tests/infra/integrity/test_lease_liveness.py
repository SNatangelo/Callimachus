# tests/infra/integrity/test_lease_liveness.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Two processes, one authority: who may undo, take over or check open work."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.app.commands import tasks_admission
from core.infra.db import RunRepository
from core.infra.integrity import (
    ArtifactIntegrityViolation,
    AuthorityError,
    AuthorityIntegrityError,
    AuthorityInterrupted,
    AuthorityInUse,
    AuthorityPermissionError,
    ContentStoreIntegrityViolation,
    IntegrityAuthorityClient,
    IntegrityGateError,
    IntegrityInterrupted,
    IntegrityInUse,
    RunIntegrityGate,
)
from core.infra.integrity import client as client_module
from core.infra.integrity.admission import admit_task_answer
from core.infra.integrity.authority_check import compare_run
from core.infra.integrity.authority_support import CONTENT_STORE_SUBJECT_ID
from core.infra.integrity.liveness import ALIVE, DEAD, UNKNOWN, process_liveness
from core.report.integrity_projection import _local_report_integrity, trusted_report_integrity
from tests.infra.integrity.test_gate import HASH, _DirectClient, _gate_with_content_store


ONE = "uid:1000:pid:101"
TWO = "uid:1000:pid:202"


@pytest.fixture
def world(tmp_path):
    """Two enrolled runs that share one Library, and the state of each process."""
    states: dict[str, str] = {}
    first, protected_root, store_root = _gate_with_content_store(
        tmp_path, lambda identity: states.get(identity, ALIVE)
    )
    authority = first.client.authority
    runs = []
    for number in (1, 2):
        run_dir = protected_root / f"run-{number}"
        RunRepository.create(
            str(run_dir), run_id=f"run-{number}", input_path="paper.pdf",
            input_sha256=HASH, accuracy="standard", style=None, model_id=None,
            http_profile="default", challenge_mode="off", fixture_fingerprint="fixture",
        ).close()
        (run_dir / "artifact.txt").write_text("original", encoding="utf-8")
        first.enroll(str(run_dir))
        runs.append(str(run_dir))
    return SimpleNamespace(
        authority=authority, states=states, run_1=runs[0], run_2=runs[1],
        store=Path(store_root),
        one=RunIntegrityGate(_DirectClient(authority, ONE, ONE)),
        two=RunIntegrityGate(_DirectClient(authority, TWO, TWO)),
    )


def _violations(world, subject):
    return sum(
        event["kind"] == "violation" for event in world.authority._read_events(subject)
    )


def _artifact(run_dir):
    return Path(run_dir, "artifact.txt")


# A resume against a living owner ------------------------------------------


@pytest.mark.parametrize("state", [ALIVE, UNKNOWN])
def test_a_resume_never_undoes_the_work_of_an_owner_that_may_be_alive(world, state):
    lease = world.one.begin_transition(world.run_1, checkpoint_kind="report")
    _artifact(world.run_1).write_text("being written", encoding="utf-8")
    world.states[ONE] = state

    with pytest.raises(IntegrityInUse, match="pid 101") as refused:
        world.two.recover_pipeline_transition(world.run_1)

    assert refused.value.exit_code == 3
    assert _artifact(world.run_1).read_text(encoding="utf-8") == "being written"
    world.one.commit_transition(world.run_1, lease)
    assert world.two.preflight(world.run_1)["status"] == "clean"


def test_a_resume_undoes_the_work_of_a_dead_owner(world):
    world.one.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    _artifact(world.run_1).write_text("half", encoding="utf-8")
    (world.store / "half").write_text("half", encoding="utf-8")
    world.states[ONE] = DEAD

    assert world.two.recover_pipeline_transition(world.run_1)["status"] == "recovered"
    assert _artifact(world.run_1).read_text(encoding="utf-8") == "original"
    assert not (world.store / "half").exists()


def test_a_refused_recovery_leaves_both_halves_of_the_pair_untouched(world):
    world.one.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    (world.store / "object").write_text("live", encoding="utf-8")

    with pytest.raises(IntegrityInUse):
        world.two.recover_pipeline_transition(world.run_1)

    assert (world.store / "object").exists()


def test_a_resume_undoes_a_task_answer_cut_off_by_the_end_of_the_service(world):
    # What `admit_task_answer` opens: no process, on behalf of any caller.
    world.authority.begin_transition(
        world.run_1, caller_role="trusted_writer", authenticated_caller="uid:777",
        checkpoint_kind="external_input",
    )
    world.states["caller:uid:777"] = process_liveness("caller:uid:777")
    _artifact(world.run_1).write_text("half", encoding="utf-8")

    assert world.two.recover_pipeline_transition(world.run_1)["status"] == "recovered"
    assert _artifact(world.run_1).read_text(encoding="utf-8") == "original"


def test_a_dead_step_of_another_user_is_not_undone(world):
    world.authority.begin_transition(
        world.run_1, caller_role="trusted_writer", authenticated_caller="uid:777",
        authenticated_process=ONE, checkpoint_kind="unit",
    )
    world.states[ONE] = DEAD
    with pytest.raises(IntegrityGateError, match="another authenticated caller"):
        world.two.recover_pipeline_transition(world.run_1)


# The shared Library --------------------------------------------------------


@pytest.mark.parametrize("wrote", [False, True])
def test_a_library_held_by_a_live_run_is_reported_as_in_use(world, wrote):
    lease = world.one.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    if wrote:
        (world.store / "object").write_text("by run 1", encoding="utf-8")
        with pytest.raises(IntegrityInUse, match="in use by run run-1"):
            world.two.preflight_content_store(world.run_2)
    else:
        assert world.two.preflight_content_store(world.run_2)["status"] == "clean"

    with pytest.raises(IntegrityInUse, match=r"run run-1 \(pid 101\)") as refused:
        world.two.begin_pipeline_transition(world.run_2, checkpoint_kind="unit")

    # Never the error whose handler offers to mark the run unprotected for ever.
    assert not isinstance(refused.value, IntegrityGateError)
    assert _violations(world, CONTENT_STORE_SUBJECT_ID) == 0
    world.one.commit_pipeline_transition(world.run_1, lease)
    second = world.two.begin_pipeline_transition(world.run_2, checkpoint_kind="unit")
    world.two.commit_pipeline_transition(world.run_2, second)


@pytest.mark.parametrize("entry", ["preflight", "begin"])
def test_any_run_frees_a_library_left_by_a_dead_run(world, entry, capsys):
    lease = world.one.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    (world.store / "half").write_text("half", encoding="utf-8")
    world.states[ONE] = DEAD

    if entry == "preflight":
        assert world.two.preflight_content_store(world.run_2)["status"] == "clean"
    else:
        second = world.two.begin_pipeline_transition(world.run_2, checkpoint_kind="unit")
        world.two.commit_pipeline_transition(world.run_2, second)

    assert "Run run-1 stopped while writing to the shared Library" in capsys.readouterr().err
    assert not (world.store / "half").exists()
    events = world.authority._read_events(CONTENT_STORE_SUBJECT_ID)
    assert [
        event["lease_id"] for event in events if event["kind"] == "crash_recovery"
    ] == [lease.content_store_lease_id]
    assert _violations(world, CONTENT_STORE_SUBJECT_ID) == 0
    with pytest.raises(AuthorityIntegrityError, match="closed"):
        world.one.client.commit_content_store_transition(
            world.run_1, lease.content_store_lease_id
        )
    # The dead run is still resumable, although its Library half is gone.
    assert world.two.recover_pipeline_transition(world.run_1)["status"] == "recovered"
    assert world.two.preflight(world.run_1)["status"] == "clean"


def test_a_library_whose_owner_cannot_be_verified_is_neither_freed_nor_called_clean(world):
    world.one.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    world.states[ONE] = UNKNOWN
    for ask in (
        lambda: world.two.preflight_content_store(world.run_2),
        lambda: world.two.begin_pipeline_transition(world.run_2, checkpoint_kind="unit"),
        lambda: world.two.preflight(world.run_1),
    ):
        with pytest.raises(IntegrityInUse, match="cannot be verified"):
            ask()


def test_a_run_refused_after_the_library_was_taken_releases_the_library(world):
    held = world.one.begin_transition(world.run_1, checkpoint_kind="unit")
    with pytest.raises(IntegrityInUse, match="another operation"):
        world.two.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    world.one.abort_transition(world.run_1, held, reason="done")
    other = world.one.begin_pipeline_transition(world.run_2, checkpoint_kind="unit")
    world.one.commit_pipeline_transition(world.run_2, other)


def test_a_library_changed_without_a_transition_stays_blocked(world):
    (world.store / "planted").write_text("planted", encoding="utf-8")
    with pytest.raises(ContentStoreIntegrityViolation):
        world.two.preflight_content_store(world.run_2)
    with pytest.raises(IntegrityGateError, match="altered artifacts"):
        world.two.begin_pipeline_transition(world.run_2, checkpoint_kind="unit")
    assert (world.store / "planted").exists()


# A check while work is open -------------------------------------------------


def test_a_check_during_an_open_transition_records_no_violation(world):
    lease = world.one.begin_transition(world.run_1, checkpoint_kind="unit")
    assert world.two.preflight(world.run_1)["status"] == "clean"
    _artifact(world.run_1).write_text("good new content", encoding="utf-8")

    with pytest.raises(IntegrityInUse, match="another operation"):
        world.two.preflight(world.run_1)
    with pytest.raises(IntegrityInUse):
        world.two.begin_transition(world.run_1, checkpoint_kind="external_input")

    world.one.commit_transition(world.run_1, lease)
    assert _violations(world, "run-1") == 0
    assert world.two.preflight(world.run_1)["status"] == "clean"


def test_an_interrupted_run_asks_for_a_resume_and_records_nothing(world):
    world.one.begin_transition(world.run_1, checkpoint_kind="unit")
    _artifact(world.run_1).write_text("half", encoding="utf-8")
    world.states[ONE] = DEAD

    for ask in (
        lambda: world.two.preflight(world.run_1),
        lambda: world.two.begin_transition(world.run_1, checkpoint_kind="unit"),
    ):
        with pytest.raises(IntegrityInterrupted, match="Resume it") as stopped:
            ask()
        assert stopped.value.exit_code == 2
    assert _violations(world, "run-1") == 0


# Work given up by a process that lives on ------------------------------------


def test_a_failed_step_is_recoverable_while_its_process_stays_open(world):
    lease = world.one.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    _artifact(world.run_1).write_text("half", encoding="utf-8")
    (world.store / "half").write_text("half", encoding="utf-8")
    for _ in range(2):
        world.one.abort_pipeline_transition(world.run_1, lease, reason="step raised")

    events = world.authority._read_events("run-1")
    assert sum(event["kind"] == "transition_abandoned" for event in events) == 1
    with pytest.raises(IntegrityGateError, match="given up"):
        world.one.commit_transition(world.run_1, lease.run_lease_id)
    with pytest.raises(IntegrityGateError, match="given up"):
        world.one.commit_pipeline_transition(world.run_1, lease)
    assert world.two.preflight_content_store(world.run_2)["status"] == "clean"
    assert world.one.recover_pipeline_transition(world.run_1)["status"] == "recovered"
    assert _artifact(world.run_1).read_text(encoding="utf-8") == "original"


# Overrides, identities and answers -------------------------------------------


def test_an_override_never_closes_the_transition_of_a_live_owner(world):
    lease = world.one.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    _artifact(world.run_1).write_text("live", encoding="utf-8")
    (world.store / "live").write_text("live", encoding="utf-8")

    with pytest.raises(IntegrityInUse):
        world.two.preflight(world.run_1, debug_override=True, override_reason="look")
    with pytest.raises(AuthorityInUse):
        world.two.client.override(world.run_1, "look")
    with pytest.raises(AuthorityInUse):
        world.two.client.override_content_store(world.run_2, "look")

    world.one.commit_pipeline_transition(world.run_1, lease)


@pytest.mark.parametrize("wrote", [False, True])
def test_an_override_frees_what_an_unverifiable_owner_blocks(world, wrote):
    lease = world.one.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    if wrote:
        _artifact(world.run_1).write_text("half", encoding="utf-8")
        (world.store / "half").write_text("half", encoding="utf-8")
    world.states[ONE] = UNKNOWN
    override = {"debug_override": True, "override_reason": "I closed that program"}

    with pytest.raises(IntegrityInUse, match="--debug-override-artifact-integrity"):
        world.two.preflight(world.run_1)
    with pytest.raises(IntegrityInUse, match="shared Library .*--debug-override"):
        world.two.preflight_content_store(world.run_2)

    # Another run frees the Library; its owner's run is freed by its own resume.
    store = world.two.preflight_content_store(world.run_2, **override)
    run = world.two.preflight(world.run_1, **override)

    state = "debug_overridden" if wrote else "clean"
    assert (store["status"], run["status"]) == (state, state)
    assert (store["audit_ready"], run["audit_ready"]) == (False, False)
    for subject, lease_id in (
        ("run-1", lease.run_lease_id),
        (CONTENT_STORE_SUBJECT_ID, lease.content_store_lease_id),
    ):
        closed = [
            event for event in world.authority._read_events(subject)
            if event["kind"] == "transition_abort" and event["lease_id"] == lease_id
        ]
        assert len(closed) == 1
        assert "could not be verified as stopped" in closed[0]["reason"]
        assert "I closed that program" in closed[0]["reason"]
    with pytest.raises(IntegrityGateError, match="already closed"):
        world.one.commit_transition(world.run_1, lease.run_lease_id)
    again = world.two.begin_pipeline_transition(world.run_1, checkpoint_kind="unit")
    world.two.commit_pipeline_transition(world.run_1, again)


def test_an_override_of_an_interrupted_run_records_what_it_accepts(world):
    world.one.begin_transition(world.run_1, checkpoint_kind="unit")
    _artifact(world.run_1).write_text("half", encoding="utf-8")
    world.states[ONE] = DEAD

    checked = world.two.preflight(
        world.run_1, debug_override=True, override_reason="look at the half step"
    )

    assert checked["status"] == "debug_overridden"
    assert _violations(world, "run-1") == 1


def test_a_process_that_could_never_be_told_dead_gets_no_transition(world):
    world.states[TWO] = UNKNOWN
    with pytest.raises(AuthorityPermissionError, match="verifiable"):
        world.two.client.begin_transition(
            world.run_1, "unit", transition_id="t", content_store_required=False
        )
    with pytest.raises(AuthorityPermissionError, match="verifiable"):
        world.two.client.begin_content_store_transition(world.run_1, "t")


@pytest.mark.parametrize("error, code, text", [
    (AuthorityInUse("held"), 3, "Send it again when the run pauses"),
    (AuthorityInterrupted("half"), 2, "Resume the run"),
])
def test_an_answer_refused_by_open_work_says_what_to_do(error, code, text, capsys):
    class Client:
        def admit_task_answer(self, *_args):
            raise error

    with pytest.raises(IntegrityInUse, match=text) as refused:
        RunIntegrityGate(Client()).admit_task_answer("run", "task", {})

    stop = tasks_admission._answer_refused(refused.value)
    assert stop.code == code
    assert text in str(stop)
    assert text in capsys.readouterr().err


@pytest.mark.parametrize("code, expected", [
    ("in_use", AuthorityInUse), ("interrupted", AuthorityInterrupted), (None, AuthorityError),
])
def test_the_client_keeps_the_kind_of_a_refusal(monkeypatch, code, expected):
    class Connection:
        def settimeout(self, _seconds): pass
        def connect(self, _path): pass
        def close(self): pass

    response = {"version": client_module.AUTHORITY_PROTOCOL_VERSION, "ok": False,
                "message": "why", **({"code": code} if code else {})}
    monkeypatch.setattr(client_module, "socket", SimpleNamespace(
        AF_UNIX=1, SOCK_STREAM=1, socket=lambda *_args: Connection()))
    monkeypatch.setattr(client_module, "send_frame", lambda *_args: None)
    monkeypatch.setattr(client_module, "receive_frame", lambda *_args: response)

    with pytest.raises(AuthorityError, match="why") as refused:
        IntegrityAuthorityClient("socket").request("check", run_dir="run")
    assert isinstance(refused.value, AuthorityInUse) is (code is not None)
    assert isinstance(refused.value, expected)


def test_a_change_without_any_transition_is_still_a_violation(world):
    _artifact(world.run_1).write_text("tampered", encoding="utf-8")
    with pytest.raises(ArtifactIntegrityViolation):
        world.two.preflight(world.run_1)
    assert _violations(world, "run-1") == 1


@pytest.mark.parametrize("error", [IntegrityInUse("held"), IntegrityInterrupted("half")])
def test_a_report_on_a_run_in_use_stops_without_offering_to_unprotect_it(
    monkeypatch, capsys, error
):
    def resolve(*_args, **_kwargs):
        raise error

    # The package exports a function of the same name.
    render = import_module("core.report.render")
    monkeypatch.setattr(render, "resolve_existing", resolve)
    monkeypatch.setattr(
        render, "downgrade_after_authority_failure",
        lambda *_args: pytest.fail("the downgrade was offered"),
    )
    monkeypatch.setattr("sys.argv", ["render", "--run", "run"])
    with pytest.raises(SystemExit) as stopped:
        render.main()
    assert stopped.value.code == error.exit_code
    assert str(error) in capsys.readouterr().err


def test_a_report_inside_its_own_step_names_the_real_difference(world):
    lease = world.one.begin_pipeline_transition(world.run_1, checkpoint_kind="report")
    trusted_report_integrity(world.one, world.run_1)  # nothing changed: it goes on
    (world.store / "object").write_text("changed", encoding="utf-8")
    with pytest.raises(ContentStoreIntegrityViolation, match="mismatch"):
        trusted_report_integrity(world.one, world.run_1)
    _artifact(world.run_1).write_text("changed", encoding="utf-8")
    with pytest.raises(ArtifactIntegrityViolation, match="mismatch"):
        trusted_report_integrity(world.one, world.run_1)

    # Everybody else still has to wait for it.
    with pytest.raises(IntegrityInUse, match="pid 101"):
        world.two.preflight(world.run_1)
    with pytest.raises(IntegrityInUse, match="pid 101"):
        world.two.preflight_content_store(world.run_2)
    world.one.commit_pipeline_transition(world.run_1, lease)
    assert world.two.preflight(world.run_1)["status"] == "clean"


# Replies of the service ------------------------------------------------------


def test_a_malformed_violation_is_an_integrity_error(world, monkeypatch):
    checked = world.one.client.check(world.run_1)
    for reply in (
        {}, {"differences": None, "violation": {}}, {"differences": [{}], "violation": {}},
        {"differences": [], "violation": None},
    ):
        monkeypatch.setattr(world.one.client, "check", lambda _run, reply=reply: {
            **checked, "status": "violated", "restored": True, **reply,
        })
        with pytest.raises(IntegrityGateError, match="malformed violation"):
            world.one.preflight(world.run_1, mirror_audit_records=False)


def test_an_older_service_is_called_older_not_malformed(world, monkeypatch):
    checked = world.one.client.check(world.run_1)
    del checked["audit_records"]["settled_violation_ids"]
    monkeypatch.setattr(world.one.client, "check", lambda _run: checked)
    with pytest.raises(IntegrityGateError, match="older version"):
        world.one.preflight(world.run_1)
    del checked["audit_records"]["recoveries"]
    with pytest.raises(IntegrityGateError, match="malformed"):
        world.one.preflight(world.run_1)


# Violations recorded earlier -------------------------------------------------


def _check_as_in_3_0(world, run_dir):
    """The former check compared at once, whatever transition was open."""
    authority = world.authority
    snapshot = authority._snapshot(run_dir)
    return compare_run(
        authority, snapshot, authority._read_events(snapshot.run_id),
        authenticated_caller="uid:test",
    )


def test_a_run_stuck_by_a_check_during_its_own_step_opens_again(world):
    lease = world.one.begin_transition(world.run_1, checkpoint_kind="unit")
    _artifact(world.run_1).write_text("good new content", encoding="utf-8")
    assert _check_as_in_3_0(world, world.run_1)["status"] == "violated"
    world.one.commit_transition(world.run_1, lease)

    assert world.two.preflight(world.run_1)["status"] == "clean"
    # Without the authority the mirror can neither blame the run nor clear it.
    assert _local_report_integrity(world.run_1)["run"]["state"] == "unverifiable"
    # The record itself stays, and the next step works.
    assert _violations(world, "run-1") == 1
    following = world.two.begin_transition(world.run_1, checkpoint_kind="unit")
    world.two.commit_transition(world.run_1, following)
    assert world.two.preflight(world.run_1)["audit_ready"] is True


def test_a_file_changed_and_put_back_keeps_the_run_blocked_and_says_so(world):
    _artifact(world.run_1).write_text("changed by hand", encoding="utf-8")
    with pytest.raises(ArtifactIntegrityViolation, match="mismatch"):
        world.one.preflight(world.run_1)
    with pytest.raises(IntegrityGateError, match="differ from their signed record"):
        _local_report_integrity(world.run_1)
    _artifact(world.run_1).write_text("original", encoding="utf-8")

    for _ in range(2):
        with pytest.raises(
            ArtifactIntegrityViolation, match=r"artifact\.txt\) and match .* debug override"
        ):
            world.one.preflight(world.run_1)
    with pytest.raises(IntegrityGateError, match="match their signed record again"):
        world.one.begin_transition(world.run_1, checkpoint_kind="external_input")
    with pytest.raises(AuthorityIntegrityError, match="match their signed record again"):
        admit_task_answer(
            world.authority, run_dir=world.run_1, task_id="any", raw_payload={},
            producer="agent:test", authenticated_uid=1000,
        )
    assert _violations(world, "run-1") == 1

    checked = world.one.preflight(
        world.run_1, debug_override=True, override_reason="I put the file back"
    )
    assert (checked["status"], checked["audit_ready"]) == ("debug_overridden", False)
    assert world.one.preflight(world.run_1)["status"] == "debug_overridden"
    world.one.begin_transition(world.run_1, checkpoint_kind="unit")


def test_a_later_step_does_not_settle_a_change_made_before_it(world, monkeypatch):
    _artifact(world.run_1).write_text("changed by hand", encoding="utf-8")
    assert _check_as_in_3_0(world, world.run_1)["status"] == "violated"
    _artifact(world.run_1).write_text("original", encoding="utf-8")
    # 3.0 called the restored run clean, so it began and signed another step.
    with monkeypatch.context() as patched:
        checkpoint = world.authority._latest_checkpoint(
            world.authority._read_events("run-1")
        )["record"]
        patched.setattr(world.authority, "check", lambda *_a, **_k: {
            "status": "clean", "checkpoint": checkpoint,
        })
        lease = world.one.begin_transition(world.run_1, checkpoint_kind="unit")
    _artifact(world.run_1).write_text("signed step", encoding="utf-8")
    world.one.commit_transition(world.run_1, lease)

    with pytest.raises(ArtifactIntegrityViolation, match="No step of the run"):
        world.two.preflight(world.run_1)


def test_a_step_that_signed_nothing_does_not_settle_what_was_seen_during_it(world):
    lease = world.one.begin_transition(world.run_1, checkpoint_kind="unit")
    _artifact(world.run_1).write_text("seen", encoding="utf-8")
    _check_as_in_3_0(world, world.run_1)
    _artifact(world.run_1).write_text("original", encoding="utf-8")
    world.one.abort_transition(world.run_1, lease, reason="nothing written")

    with pytest.raises(ArtifactIntegrityViolation, match="No step of the run"):
        world.two.preflight(world.run_1)


def test_an_override_settles_the_earlier_observations_too(world):
    for content in ("first change", "second change"):
        _artifact(world.run_1).write_text(content, encoding="utf-8")
        with pytest.raises(ArtifactIntegrityViolation):
            world.one.preflight(world.run_1)

    world.one.preflight(world.run_1, debug_override=True, override_reason="inspect")

    assert _violations(world, "run-1") == 2
    assert world.two.preflight(world.run_1)["status"] == "debug_overridden"
    assert _local_report_integrity(world.run_1)["run"]["state"] == "debug_overridden"


def test_a_library_file_put_back_reads_clean_as_before(world):
    planted = world.store / "planted"
    planted.write_text("planted", encoding="utf-8")
    with pytest.raises(ContentStoreIntegrityViolation):
        world.two.preflight_content_store(world.run_2)
    planted.unlink()

    assert world.two.preflight_content_store(world.run_2)["status"] == "clean"
