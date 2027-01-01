# tests/test_answer_withdrawal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""An answer already given can be taken back while nothing has been built on it."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from core.app.answer_withdrawal import withdrawn_answers
from core.app.commands import tasks, tasks_withdraw
from core.app.fetch import answers as fetch_answers
from core.app.phases import fetch
from core.app.guided_fetch import GuidedFetchController, build_source_inventory, source_payload
from core.infra.db import ExecutionAssuranceRecord
from core.infra.db.repository import RunRepository
from core.infra.db.tasks.task_store import unanswered_fetch_refs
from core.infra.integrity import AuthorityError, IntegrityInterrupted, IntegrityInUse
from core.infra.integrity.admission import admit_task_answer_locally
from tests import test_web_research_phase as web_research_tests
from tests.test_guided_fetch_stage_persistence import _protected_gate, _run_with_browser_task

_CITATION = (
    "Smith J (2020) A cited article 1. Journal of Tests 12(3): 10-20. doi:10.5555/cited.1"
)
_AGENT = ExecutionAssuranceRecord(
    "agent", "agent_unprotected_acknowledged", agent_identity="test-runner",
    failure_reason="fixture", acknowledged_at="2026-12-22T10:00:00+00:00",
)


@pytest.fixture()
def run(tmp_path):
    return _fetch_run(tmp_path / "run")


def _fetch_run(path, **kwargs) -> str:
    kwargs.setdefault("grouped", False)
    kwargs.setdefault("citation", _CITATION)
    _run_with_browser_task(path, **kwargs)
    with _open(path) as repo:
        repo.update_run_phase("fetch")
        repo.update_run_status("paused")
    return str(path)


class _open:
    def __init__(self, run):
        self.repo = RunRepository.open(str(run))

    def __enter__(self):
        return self.repo

    def __exit__(self, *_exc):
        self.repo.close()


def _text_file(folder, name="article.txt", ending="") -> str:
    path = Path(folder) / name
    path.write_text(
        "A cited article 1.\nJohn Smith\n" + (
            "This study presents a careful evaluation of deterministic citation "
            "verification across a broad collection of scholarly records. "
        ) * 60 + ending,
        encoding="utf-8",
    )
    return str(path)


def _abstract_file(folder, name="abstract.txt") -> str:
    path = Path(folder) / name
    path.write_text(
        "A cited article 1.\nJohn Smith\nPublished 2020.\n\nAbstract\n" + (
            "This study presents a careful evaluation of deterministic citation "
            "verification across a broad collection of scholarly records. "
        ) * 10,
        encoding="utf-8",
    )
    return str(path)


def _answer(run, payload, task_id="fetch:r1", agent_identity=None):
    with _open(run) as repo:
        assurance = repo.get_execution_assurance()
    admit_task_answer_locally(
        run_dir=run, task_id=task_id, raw_payload=payload, assurance=assurance,
        agent_identity=agent_identity,
    )


def _resume_fetch(run):
    fetch_answers._ingest_fetch_answers({"run_dir": run})


def _cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["tasks.py", *args])
    return tasks.main()


def _raiser(error):
    def fail(*_args, **_kwargs):
        raise error
    return fail


def _task(run, task_id="fetch:r1"):
    with _open(run) as repo:
        return repo.get_task(task_id)


def _sources(run, ref_id="r1"):
    with _open(run) as repo:
        return repo.list_source_texts(ref_id)


def test_a_recorded_answer_is_withdrawn_and_another_one_is_accepted(run, monkeypatch, capsys):
    _answer(run, {"found": False})
    with pytest.raises(SystemExit, match="tasks withdraw-answer"):
        _cli(monkeypatch, "answer-fetch", "--run", run, "--task", "fetch:r1", "--not-found")

    assert _cli(
        monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r1",
        "--reason", "Marked by mistake",
    ) == 0

    task = _task(run)
    assert (task.status, task.generation) == ("pending", 1)
    with _open(run) as repo:
        assert repo.get_latest_task_answer("fetch:r1") is None
        assert len(repo.list_task_answers("fetch:r1")) == 1
        assert unanswered_fetch_refs(repo) == ["r1"]
        [record] = withdrawn_answers(repo, "fetch:r1")
    assert record["reason"] == "Marked by mistake"
    assert record["withdrawn_by"] == "user"
    capsys.readouterr()
    _cli(monkeypatch, "show", "--run", run, "--task", "fetch:r1")
    assert "Marked by mistake" in capsys.readouterr().out

    _answer(run, {"found": False})
    assert _task(run).status == "answered"


def test_an_applied_not_found_answer_is_withdrawn(run):
    _answer(run, {"found": False})
    _resume_fetch(run)
    assert _task(run).status == "applied"
    tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert _task(run).status == "pending"


def test_an_applied_source_is_withdrawn_and_does_not_come_back(run, tmp_path):
    _answer(run, source_payload(file_path=_text_file(tmp_path)))
    _resume_fetch(run)
    [source] = _sources(run)
    intake = Path(run) / "sources" / "provided" / "fulltexts"
    [supplied] = intake.iterdir()

    tasks_withdraw.withdraw_answer(run, "fetch:r1")

    assert _task(run).status == "pending"
    assert _sources(run) == []
    assert (Path(run) / source.stored_path).is_file()
    assert list(intake.iterdir()) == []
    with _open(run) as repo:
        [record] = withdrawn_answers(repo, "fetch:r1")
    assert record["source_rows"][0]["source_text_id"] == source.source_text_id
    assert record["files"][0]["from"].endswith(supplied.name)
    assert (Path(run) / record["files"][0]["to"]).is_file()

    # The next answer registers its own text and its own archived copy.
    _answer(run, source_payload(file_path=_text_file(tmp_path, "right.txt", "An appendix.")))
    _resume_fetch(run)
    [replacement] = _sources(run)
    assert replacement.sha256 != source.sha256
    [kept] = intake.iterdir()
    assert "An appendix." in kept.read_text(encoding="utf-8")
    # That second answer replaced nothing that still stood: it can go too.
    tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert _sources(run) == []


def test_a_group_answer_is_withdrawn_for_all_its_references(tmp_path):
    run = _fetch_run(tmp_path / "run", grouped=True, ref_ids=("r1", "r2"), citation=None)
    text = tmp_path / "article.txt"
    text.write_text("A cited article 1. John Smith. " * 80, encoding="utf-8")
    _answer(run, {"items": [
        {"ref_id": "r1", **source_payload(file_path=str(text))},
        {"ref_id": "r2", "found": False},
    ]}, task_id="browser:one")
    _resume_fetch(run)
    assert len(_sources(run)) == 1
    answer = tasks_withdraw.withdraw_answer(run, "browser:one")
    assert answer.ref_ids == ("r1", "r2")
    assert _sources(run) == []
    assert _task(run, "browser:one").status == "pending"


def test_a_replacement_of_an_earlier_source_is_refused(run, tmp_path):
    _answer(run, source_payload(file_path=_text_file(tmp_path)))
    _resume_fetch(run)
    replacement = tasks.request_guided_fulltext(run, "r1", replace_existing=True)
    _answer(
        run, source_payload(file_path=_text_file(tmp_path, "other.txt", "An appendix.")),
        task_id=replacement,
    )
    with pytest.raises(ValueError, match="another request for the same reference is open"):
        tasks_withdraw.withdraw_answer(run, "fetch:r1")
    _resume_fetch(run)
    before = _sources(run)
    with pytest.raises(ValueError, match="earlier text that cannot be put back"):
        tasks_withdraw.withdraw_answer(run, replacement)
    with pytest.raises(ValueError, match="replaced later"):
        tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert _sources(run) == before


@pytest.mark.parametrize(("phase", "status", "message"), [
    ("verify", "paused", "no longer paused in Fetch.*--fresh-start"),
    ("done", "completed", "completed run is immutable.*--remediate-completed"),
])
def test_an_applied_answer_stands_once_the_run_moved_on(run, phase, status, message):
    _answer(run, {"found": False})
    _resume_fetch(run)
    with _open(run) as repo:
        repo.update_run_phase(phase)
        repo.update_run_status(status)
    with pytest.raises(ValueError, match=message):
        tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert _task(run).status == "applied"


def test_nothing_to_withdraw_says_so(run):
    with pytest.raises(ValueError, match="still waiting for one"):
        tasks_withdraw.withdraw_answer(run, "fetch:r1")
    with pytest.raises(ValueError, match="task not found"):
        tasks_withdraw.withdraw_answer(run, "fetch:r9")
    with _open(run) as repo:
        repo.apply_task("fetch:r1")
    with pytest.raises(ValueError, match="closed by the program"):
        tasks_withdraw.withdraw_answer(run, "fetch:r1")


def test_a_run_in_use_is_left_alone(run):
    _answer(run, {"found": False})
    with _open(run) as repo:
        repo.start_session(pid=1, host="elsewhere")
    with pytest.raises(ValueError, match="this run is in use"):
        tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert _task(run).status == "answered"


@pytest.mark.parametrize(("error", "code", "shown"), [
    (IntegrityInUse("held by pid 101"), 3, "held by pid 101"),
    (IntegrityInterrupted("stopped half-way"), 2, "stopped half-way"),
    (AuthorityError("not reachable"), "integrity gate rejected the withdrawal: not reachable", ""),
], ids=["in_use", "interrupted", "authority"])
def test_the_command_line_says_why_the_run_cannot_be_changed(
    run, monkeypatch, capsys, error, code, shown,
):
    _answer(run, {"found": False})
    gate = SimpleNamespace(begin_transition=_raiser(error))
    monkeypatch.setattr(tasks, "_answer_gate", lambda _args: gate)

    with pytest.raises(SystemExit) as stopped:
        _cli(monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r1")

    assert stopped.value.code == code
    assert capsys.readouterr().err.strip() == shown
    assert _task(run).status == "answered"


def test_a_failed_withdrawal_puts_the_files_back(run, tmp_path, monkeypatch):
    _answer(run, source_payload(file_path=_text_file(tmp_path)))
    _resume_fetch(run)
    [supplied] = (Path(run) / "sources" / "provided" / "fulltexts").iterdir()
    monkeypatch.setattr(
        tasks_withdraw, "reopen_for_withdrawal", _raiser(ValueError("changed meanwhile")),
    )
    with pytest.raises(ValueError, match="changed meanwhile"):
        tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert supplied.is_file()
    assert len(_sources(run)) == 1
    assert _task(run).status == "applied"
    assert not list((Path(run) / "sources" / "answer_withdrawals").rglob("*.json"))


class _Killed(BaseException):
    """The process ends here: no handler of the program runs."""


@pytest.mark.parametrize("killed_in", ["_write_record", "reopen_for_withdrawal"])
def test_a_retry_after_a_kill_still_says_what_was_set_aside(run, tmp_path, monkeypatch, killed_in):
    _answer(run, source_payload(file_path=_text_file(tmp_path)))
    _resume_fetch(run)
    [supplied] = (Path(run) / "sources" / "provided" / "fulltexts").iterdir()

    def interrupted(error):
        with monkeypatch.context() as patch:
            patch.setattr(tasks_withdraw, killed_in, _raiser(error))
            with pytest.raises(type(error)):
                tasks_withdraw.withdraw_answer(run, "fetch:r1", reason="Wrong file")

    interrupted(_Killed())
    assert not supplied.exists()
    assert _task(run).status == "applied"
    # A retry that fails in the ordinary way puts the file back as well.
    interrupted(ValueError("changed meanwhile"))
    assert supplied.is_file()
    interrupted(_Killed())

    tasks_withdraw.withdraw_answer(run, "fetch:r1", reason="Wrong file")

    with _open(run) as repo:
        [record] = withdrawn_answers(repo, "fetch:r1")
    [moved] = record["files"]
    assert moved["from"] == supplied.relative_to(run).as_posix()
    assert (Path(run) / moved["to"]).is_file()
    assert not supplied.exists()


@pytest.mark.parametrize("error", [OSError("disk full"), SystemExit("gate closed")])
def test_a_draft_that_cannot_be_closed_does_not_deny_the_withdrawal(
    run, tmp_path, monkeypatch, capsys, error,
):
    controller = GuidedFetchController(run)
    controller.stage_source("r1", source_payload(file_path=_text_file(tmp_path)))
    controller.proceed()
    with monkeypatch.context() as patch:
        patch.setattr(tasks_withdraw, "_write_guided_fetch_stage_event", _raiser(error))
        assert _cli(patch, "withdraw-answer", "--run", run, "--task", "fetch:r1") == 0
    output = capsys.readouterr().out
    assert "answer withdrawn: fetch:r1" in output
    assert f"note: the Guided Fetch draft of this answer could not be closed ({error})" in output
    assert _task(run).status == "pending"
    # What the note tells the user to do is enough to go on.
    reopened = GuidedFetchController(run)
    assert reopened.discard_source("r1")
    reopened.stage_source("r1", source_payload(file_path=_text_file(tmp_path, "right.txt", "x")))
    assert reopened.proceed()["staged_ref_ids"] == ["r1"]


def test_an_agent_withdraws_only_what_an_agent_answered(tmp_path, monkeypatch):
    run = _fetch_run(tmp_path / "run", assurance=_AGENT, ref_ids=("r1", "r2"), citation=None)
    _answer(run, {"found": False})
    _answer(run, {"found": False}, task_id="fetch:r2", agent_identity="test-runner")
    as_agent = ("--agent-identity", "test-runner")
    with pytest.raises(SystemExit, match="only the user can withdraw it"):
        _cli(monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r1", *as_agent)
    assert _cli(
        monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r2", *as_agent,
    ) == 0
    # Without an identity the withdrawal is the user's: only a person can say so.
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit, match="human confirmation required"):
        _cli(monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r1")
    assert [_task(run, item).status for item in ("fetch:r1", "fetch:r2")] == [
        "answered", "pending",
    ]


def test_a_guided_fetch_source_is_withdrawn_and_another_one_goes_through(run, tmp_path):
    controller = GuidedFetchController(run)
    controller.stage_source("r1", source_payload(file_path=_text_file(tmp_path)))
    controller.proceed()
    recorded = build_source_inventory(run)["references"][0]["fetch"]["recorded_answer"]
    assert recorded == {
        "task_id": "fetch:r1", "task_generation": 0, "status": "answered", "reference_count": 1,
    }

    controller.withdraw_answer("fetch:r1", expected_task_generation=0)

    inventory = build_source_inventory(run)
    assert inventory["staging_issues"] == []
    assert inventory["staged_sources"] == []
    assert inventory["references"][0]["fetch"]["recorded_answer"] is None
    with pytest.raises(ValueError, match="still waiting for one"):
        controller.withdraw_answer("fetch:r1", expected_task_generation=0)
    reopened = GuidedFetchController(run)
    for current in (controller, reopened):
        assert current._stage_issues == {}
    controller.stage_source("r1", source_payload(file_path=_text_file(tmp_path, "right.txt", "x")))
    assert controller.proceed()["staged_ref_ids"] == ["r1"]


def test_a_protected_run_checkpoints_the_withdrawal(tmp_path, monkeypatch):
    protected_root = tmp_path / "protected"
    protected_root.mkdir()
    run = _fetch_run(protected_root / "run")
    _answer(run, source_payload(file_path=_text_file(tmp_path)))
    _resume_fetch(run)
    gate = _protected_gate(tmp_path, protected_root)
    gate.enroll(run)
    monkeypatch.setattr(tasks, "_answer_gate", lambda _args: gate)

    tasks_withdraw.withdraw_answer(run, "fetch:r1")

    assert _task(run).status == "pending"
    assert gate.client.check(run)["status"] == "clean"
    record = json.loads(next(
        (Path(run) / "sources" / "answer_withdrawals").glob("*/record.json")
    ).read_text(encoding="utf-8"))
    assert record["answer_state"] == "applied"



def test_a_withdrawal_whose_record_fails_is_not_called_rejected(tmp_path, monkeypatch):
    """The database has changed by then; the next resume undoes it."""
    protected_root = tmp_path / "protected"
    protected_root.mkdir()
    run = _fetch_run(protected_root / "run")
    _answer(run, {"found": False})
    _resume_fetch(run)
    gate = _protected_gate(tmp_path, protected_root)
    gate.enroll(run)
    monkeypatch.setattr(tasks, "_answer_gate", lambda _args: gate)
    before = _task(run).status

    with monkeypatch.context() as patch:
        patch.setattr(gate.client, "commit_transition", _raiser(AuthorityError("not reachable")))
        with pytest.raises(SystemExit) as stopped:
            _cli(patch, "withdraw-answer", "--run", run, "--task", "fetch:r1")

    message = str(stopped.value)
    assert message.startswith("answer withdrawn, but the integrity record")
    assert "not reachable" in message and "The next resume can bring the answer back" in message
    assert _task(run).status == "pending"
    assert gate.recover_pipeline_transition(run)["status"] == "recovered"
    assert _task(run).status == before != "pending"


def test_an_unused_parse_review_answer_is_withdrawn(tmp_path):
    from core.app.phases import parse as parse_phase
    from tests.test_parse_review_pause_resume import _repo

    repo = _repo(tmp_path)
    run = str(tmp_path)
    try:
        parse_phase._emit_manual_parse_review_tasks(
            {"run_dir": run, "manual_review": True, "manual_review_ref_numbers": [1]}, repo, {},
        )
        [task] = repo.list_tasks(slot="parse_review")
        answer = {
            "target_sha256": task.task_payload["target_sha256"], "reason": "reviewed",
            "action": "correct_identity", "title": "Wrong title", "doi": None,
        }
        repo.submit_task_answer(task_id=task.task_id, actor_type="user", raw_payload=answer)
    finally:
        repo.close()

    tasks_withdraw.withdraw_answer(run, task.task_id)

    with _open(run) as repo:
        repo.submit_task_answer(
            task_id=task.task_id, actor_type="user",
            raw_payload={**answer, "title": "Correct title"},
        )
    parse_phase.phase_parse(
        {"run_dir": run, "phase": "parse", "manual_review": True, "parse_review_paused": True},
        _progress=lambda _message: None, _configure_debug_mode=lambda _st: None,
        _repo_open=RunRepository.open, _save_state=lambda _state: None,
    )
    with _open(run) as repo:
        assert repo.effective_reference_identity("ref-1")["title"] == "Correct title"
    with pytest.raises(ValueError, match="later results are built on it.*--fresh-start"):
        tasks_withdraw.withdraw_answer(run, task.task_id)


def test_an_unused_identity_decision_is_withdrawn(tmp_path):
    from tests.infra.test_source_identity_attestation_repository import (
        _answer as decide, _repo_with_attestation,
    )

    repo, _path, target = _repo_with_attestation(tmp_path)
    run = str(tmp_path / "run")
    try:
        decide(repo, target, action="keep_unverified")
    finally:
        repo.close()
    tasks_withdraw.withdraw_answer(run, "identity-review")
    with _open(run) as repo:
        second = decide(repo, target)
        repo.apply_source_identity_attestation("identity-review")
        decision = repo.source_identity_attestation_for("source-1")
        assert (decision["answer_id"], decision["action"]) == (second, "attest_identity")
    with pytest.raises(ValueError, match="later results are built on it"):
        tasks_withdraw.withdraw_answer(run, "identity-review")


research_run = web_research_tests.run
served = web_research_tests.served


def test_an_unused_research_answer_is_withdrawn(research_run, served):
    web_research_tests._phase(research_run)
    web_research_tests._answer(research_run)
    tasks_withdraw.withdraw_answer(research_run, "research:r1")
    web_research_tests._answer(
        research_run, ("https://example.org/review", "supports", web_research_tests.QUOTE),
    )
    assert web_research_tests._phase(research_run) == "report"
    assert web_research_tests._state(research_run)[1] == [("r1", "c1", "accepted", "supports")]
    with pytest.raises(ValueError, match="later results are built on it"):
        tasks_withdraw.withdraw_answer(research_run, "research:r1")


def test_a_file_resume_takes_again_is_named_after_the_withdrawal(run, monkeypatch, capsys):
    folder = Path(run) / "user_sources" / "fulltexts"
    folder.mkdir(parents=True)
    kept = _text_file(folder, "smith.txt", ending="Published 2020.")
    _answer(run, source_payload(file_path=kept))

    _cli(monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r1")
    out = capsys.readouterr().out
    assert "smith.txt" in out and "user_sources/fulltexts" in out
    assert Path(kept).is_file()

    # Why the note matters: what Resume does with that folder brings the text back.
    fetch._ingest_user_source_directories(
        run, {r["id"]: r for r in fetch._load_parse_payload(run)["references"]},
        fetch._resolve_map(run),
    )
    assert _sources(run)


def test_a_file_named_in_the_fulltext_index_is_named_too(run):
    folder = Path(run) / "user_sources" / "fulltexts"
    folder.mkdir(parents=True)
    Path(folder, "mapped.txt").write_text("Any words.", encoding="utf-8")
    Path(folder, "fulltext-index.txt").write_text(
        "mapped.txt = doi:10.5555/cited.1\n", encoding="utf-8",
    )
    _answer(run, source_payload(file_path=_text_file(folder.parent)))
    answer = tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert answer.resume_checks == (("user_sources/fulltexts", ("mapped.txt",), False),)


@pytest.mark.parametrize("found", [True, False])
def test_no_note_without_such_a_file_or_a_withdrawn_text(run, tmp_path, monkeypatch, capsys, found):
    folder = Path(run) / "user_sources" / "fulltexts"
    folder.mkdir(parents=True)
    other = folder / "other.txt"
    other.write_text("Notes on something else entirely.", encoding="utf-8")
    if not found:
        # "Not found" withdrawn: a file there undoes nothing.
        _text_file(folder, "smith.txt", ending="Published 2020.")
    _answer(run, source_payload(file_path=_text_file(tmp_path)) if found else {"found": False})

    _cli(monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r1")

    assert "user_sources" not in capsys.readouterr().out
    # Only looked at: no rename, no index created.
    assert other.is_file() and not (folder / "fulltext-index.txt").exists()


def test_a_folder_that_cannot_be_checked_does_not_stop_the_withdrawal(run, tmp_path, monkeypatch):
    _answer(run, source_payload(file_path=_text_file(tmp_path)))
    monkeypatch.setattr(
        tasks_withdraw.provided_assignment, "files_assigned_to", _raiser(OSError("locked")),
    )
    answer = tasks_withdraw.withdraw_answer(run, "fetch:r1")
    # Nothing is named, and the person is told that the folder was not checked.
    assert answer.resume_checks == (("user_sources/fulltexts", (), True),)
    assert _task(run).status == "pending"


def test_a_run_without_that_folder_gets_no_note(run, tmp_path):
    _answer(run, source_payload(file_path=_text_file(tmp_path)))
    assert not (Path(run) / "user_sources" / "fulltexts").exists()
    answer = tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert answer.resume_checks == ()


def test_a_console_that_cannot_write_the_name_still_reports_success(run, monkeypatch):
    folder = Path(run) / "user_sources" / "fulltexts"
    folder.mkdir(parents=True)
    kept = _text_file(folder, "smith \u6587\u732e.txt", ending="Published 2020.")
    _answer(run, source_payload(file_path=kept))
    console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)

    assert _cli(monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r1") == 0

    console.flush()
    assert b"smith ??.txt" in console.buffer.getvalue()


@pytest.mark.skipif(os.name != "nt", reason="elsewhere Resume goes on without the index")
def test_an_index_that_is_a_folder_names_nothing(run):
    folder = Path(run) / "user_sources" / "fulltexts"
    (folder / "fulltext-index.txt").mkdir(parents=True)
    kept = _text_file(folder, "smith.txt", ending="Published 2020.")
    _answer(run, source_payload(file_path=kept))
    assert tasks_withdraw.withdraw_answer(run, "fetch:r1").resume_checks == (("user_sources/fulltexts", (), True),)


def test_a_folder_too_big_to_read_is_said_to_be_unchecked(run, monkeypatch, capsys):
    folder = Path(run) / "user_sources" / "fulltexts"
    folder.mkdir(parents=True)
    kept = _text_file(folder, "smith.txt", ending="Published 2020.")
    _answer(run, source_payload(file_path=kept))
    monkeypatch.setattr(tasks_withdraw.provided_assignment, "TIME_LIMIT_SECONDS", 0)

    _cli(monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r1")

    assert "not checked to the end" in capsys.readouterr().out


def test_the_file_named_like_the_withdrawn_one_is_read_first(run, monkeypatch):
    folder = Path(run) / "user_sources" / "fulltexts"
    folder.mkdir(parents=True)
    Path(folder, "aaa.txt").write_text("short", encoding="utf-8")
    kept = _text_file(folder, "smith.txt", ending="Published 2020.")
    clock = iter([0.0, 0.0, 100.0])
    monkeypatch.setattr(
        tasks_withdraw.provided_assignment, "time",
        SimpleNamespace(monotonic=lambda: next(clock)),
    )
    _answer(run, source_payload(file_path=kept))
    answer = tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert answer.resume_checks == (("user_sources/fulltexts", ("smith.txt",), True),)


def test_an_abstract_resume_takes_again_is_named_after_the_withdrawal(run, monkeypatch, capsys):
    folder = Path(run) / "user_sources" / "abstracts"
    folder.mkdir(parents=True)
    kept = _abstract_file(folder, "smith.txt")
    _answer(run, source_payload(file_path=kept, tier="abstract"))

    _cli(monkeypatch, "withdraw-answer", "--run", run, "--task", "fetch:r1")
    out = capsys.readouterr().out
    assert "smith.txt" in out and "user_sources/abstracts" in out
    assert "user_sources/fulltexts" not in out
    assert Path(kept).is_file()

    # Why the note matters: what Resume does with that folder brings the text back.
    fetch._ingest_user_source_directories(
        run, {r["id"]: r for r in fetch._load_parse_payload(run)["references"]},
        fetch._resolve_map(run),
    )
    assert [row.tier for row in _sources(run)] == ["abstract"]


def test_a_big_abstracts_folder_is_said_to_be_unchecked(run, tmp_path, monkeypatch):
    folder = Path(run) / "user_sources" / "abstracts"
    folder.mkdir(parents=True)
    _abstract_file(folder, "smith.txt")
    _answer(run, source_payload(file_path=_abstract_file(tmp_path), tier="abstract"))
    monkeypatch.setattr(tasks_withdraw.provided_assignment, "TIME_LIMIT_SECONDS", 0)
    answer = tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert answer.resume_checks == (("user_sources/abstracts", (), True),)


@pytest.mark.parametrize("name", ["other.txt", "smith.pdf", "deeper/smith.txt"])
def test_no_abstract_note_for_what_resume_leaves(run, tmp_path, name):
    folder = Path(run) / "user_sources" / "abstracts"
    (folder / "deeper").mkdir(parents=True)
    if name == "other.txt":
        (folder / name).write_text("Abstract\n" + "Tomatoes and gardening. " * 40, encoding="utf-8")
    else:
        _abstract_file(folder, name)
    _answer(run, source_payload(file_path=_abstract_file(tmp_path), tier="abstract"))
    assert tasks_withdraw.withdraw_answer(run, "fetch:r1").resume_checks == ()


def test_resume_takes_a_withdrawn_abstract_again(run, monkeypatch):
    folder = Path(run) / "user_sources" / "abstracts"
    folder.mkdir(parents=True)
    _answer(run, source_payload(file_path=_abstract_file(folder, "smith.txt"), tier="abstract"))
    tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert _sources(run) == []

    fetch._ingest_user_source_directories(
        run, {r["id"]: r for r in fetch._load_parse_payload(run)["references"]},
        fetch._resolve_map(run),
    )
    assert [row.tier for row in _sources(run)] == ["abstract"]
