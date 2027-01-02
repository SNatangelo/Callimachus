# tests/test_verify_provider_rate_limit.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Orderly Verify stop when a typed provider rate limit leaves a role empty.

No live provider calls: the claim-evidence runtime is never constructed.
"""
from __future__ import annotations

import _thread
import json
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.app.phases import verify as verify_phase
from core.app.runtime.settings import PROVIDER_RATE_LIMITED
from core.infra.db import RunRepository
from core.verify.claim_evidence import ProviderRateLimitedError
from tests.test_recovery_regressions import make_run


def _future(result=None, error=None):
    future = Future()
    if error is not None:
        future.set_exception(error)
    else:
        future.set_result(result)
    return future


def _stop(retry_at_ms=None):
    return ProviderRateLimitedError(
        "jury1", (("claude_cli", "default", "claude-haiku-4-5"),), retry_at_ms,
    )


def test_real_worker_failure_wins_over_orderly_rate_limit_stop():
    stop = _stop()
    failure = RuntimeError("ledger broken")
    outcomes, error = verify_phase._collect_worker_outcomes([
        _future({"status": "supported"}), _future(error=stop),
        _future(error=failure), _future(error=_stop()),
    ])
    assert outcomes == [{"status": "supported"}, None, None, None]
    assert error is failure

    outcomes, error = verify_phase._collect_worker_outcomes([
        _future(error=stop), _future({"status": "supported"}),
    ])
    assert outcomes == [None, {"status": "supported"}]
    assert error is stop


def test_phase_verify_turns_rate_limit_stop_into_dedicated_result(
    tmp_path, monkeypatch, capsys,
):
    import core.verify.backends._chat_transport as chat_transport

    monkeypatch.setattr(chat_transport, "configure_debug_trace", lambda *_: None)
    for name in (
        "_retire_web_secondhand_tasks", "_materialize_resolve_abstracts",
        "_apply_answered_source_identity_attestations",
    ):
        monkeypatch.setattr(verify_phase, name, lambda _run: None)
    monkeypatch.setattr(verify_phase, "_emit_verify_tasks", lambda _st: {"pairs": 2})

    def stopped(_st):
        raise _stop(retry_at_ms=1_796_814_600_000)

    monkeypatch.setattr(verify_phase, "_execute_claim_evidence_tasks", stopped)
    result = verify_phase.phase_verify({"run_dir": str(tmp_path)})

    assert result == PROVIDER_RATE_LIMITED
    stderr = capsys.readouterr().err
    # The CLI's final message says what the GUI warning says (en locale).
    assert stderr.startswith("[verify] provider rate limited: ")
    assert _english()["provider_rate_limited_until"].format(
        time="2026-12-09T11:10:00Z") in stderr
    assert "No jury1 model left (claude_cli:claude-haiku-4-5)" in stderr


def test_cli_stop_message_without_provider_time_matches_gui_warning(capsys):
    verify_phase._report_provider_rate_limited(_stop())
    stderr = capsys.readouterr().err
    assert _english()["provider_rate_limited"] in stderr
    assert "(from " not in stderr


def test_rate_limit_exclusion_is_announced_without_invented_time(capsys):
    verify_phase._report_rate_limit_exclusion(("alpha", "key", "model-one"), 31_000)
    line = capsys.readouterr().err.strip()
    assert line == "[verify] rate limit: " + _english()[
        "provider_model_excluded"].format(model="alpha:model-one")


def test_credential_rejection_is_announced_without_secrets(capsys):
    verify_phase._report_credential_rejected(("alpha", "alpha:2"))
    line = capsys.readouterr().err.strip()
    assert line.startswith("[verify] credential rejected: alpha alpha:2 ")


def test_phase_verify_prints_credential_warnings_after_the_run(
    tmp_path, monkeypatch,
):
    import core.verify.backends._chat_transport as chat_transport

    monkeypatch.setattr(chat_transport, "configure_debug_trace", lambda *_: None)
    for name in (
        "_retire_web_secondhand_tasks", "_materialize_resolve_abstracts",
        "_apply_answered_source_identity_attestations",
    ):
        monkeypatch.setattr(verify_phase, name, lambda _run: None)
    monkeypatch.setattr(verify_phase, "_emit_verify_tasks", lambda _st: {"pairs": 1})
    monkeypatch.setattr(verify_phase, "_execute_claim_evidence_tasks", lambda _st: 1)
    monkeypatch.setattr(verify_phase, "run_claim_aggregation", lambda _st: None)
    seen = []
    monkeypatch.setattr(
        verify_phase, "_print_phase_credential_warnings",
        lambda run, phase, *, since=None, environ=None: seen.append((run, phase, since)),
    )
    assert verify_phase.phase_verify({"run_dir": str(tmp_path)}) == "report"
    assert [(run, phase) for run, phase, _since in seen] == [(str(tmp_path), "verify")]
    assert seen[0][2]


def _english():
    path = (Path(verify_phase.__file__).resolve().parents[2]
            / "gui" / "assets" / "locales" / "en.json")
    return json.loads(path.read_text(encoding="utf-8"))


def test_drive_stops_rate_limited_verify_as_resumable_interrupted_run(
    tmp_path, monkeypatch,
):
    from core.app import run as driver

    run, repo, _refs = make_run(tmp_path)
    repo.update_run_phase("verify")
    repo.close()
    state = driver._runtime_state_from_repo(run)
    monkeypatch.setitem(
        driver.PHASE_FN, "verify", lambda _st: PROVIDER_RATE_LIMITED,
    )

    assert driver.drive(state) == PROVIDER_RATE_LIMITED

    repo = RunRepository.open(run)
    try:
        current = repo.get_run()
        assert (current.phase, current.status) == ("verify", "interrupted")
        assert repo.can_resume()
    finally:
        repo.close()


def test_unavailable_model_is_announced_and_maps_to_localized_status(capsys):
    # B11-02 (D-3): the run that skips an unavailable model says so; the GUI
    # shows the same notice through the activity line parser.
    from core.gui.analysis.activity_text import _announce_credential_rejected

    verify_phase._report_lane_unavailable(("alpha", "alpha:2", "model-one"))
    line = capsys.readouterr().err.strip()
    assert line.startswith("[verify] model unavailable: alpha:model-one alpha:2 ")
    assert "skipped for this run; the next run tries it again" in line
    shown = []
    _announce_credential_rejected(line, _english(), lambda message, ms: shown.append(message))
    assert shown == [_english()["provider_model_unavailable"].format(
        model="alpha:model-one", alias="alpha:2")]


def test_provider_wait_is_announced_and_shown_in_the_desktop(capsys):
    from core.gui.analysis.activity_text import _cooldown_activity, _cooldown_seconds

    resume_at_ms = 1_796_814_600_250
    verify_phase._report_provider_wait(("alpha", "alpha:2", "model-one"), 6_200, resume_at_ms)
    lines = capsys.readouterr().err.splitlines()
    clock = time.strftime("%H:%M:%S", time.localtime(1_796_814_601))
    assert lines == [
        "[verify] provider wait: waiting 7s, as asked by the provider of "
        f"alpha:model-one; Verify goes on by itself at {clock}."
    ]
    assert _cooldown_seconds(lines[0]) == 7
    folder = Path(verify_phase.__file__).resolve().parents[2] / "gui" / "assets" / "locales"
    for language, words in (("en", "goes on by itself"), ("it", "riprende da sola")):
        text = json.loads((folder / f"{language}.json").read_text(encoding="utf-8"))
        shown = _cooldown_activity(lines[0], text)
        assert words in shown and clock in shown
    # The other pauses keep their own words.
    other = "[S2] cooldown: waiting 12s"
    assert _cooldown_seconds(other) == 12
    assert _cooldown_activity(other, text) == other


@pytest.mark.parametrize("while_handing_out", [False, True])
def test_an_interrupt_ends_the_verify_waits_within_a_second(tmp_path, monkeypatch, while_handing_out):
    # Ctrl+C and the desktop Stop both raise KeyboardInterrupt in this thread.
    stopped, waiting = threading.Event(), threading.Event()
    executed, closed = [], []

    class Runtime:
        aggregate_in_flight = 2

        def execute(self, task, *, source_text, task_id=None):
            executed.append(task_id)
            waiting.set()
            stopped.wait(8)
            raise RuntimeError("stopped")

        def stop(self):
            stopped.set()

        def close(self):
            closed.append("runtime")

    repository = SimpleNamespace(
        get_run=lambda: SimpleNamespace(run_id="run-1"),
        close=lambda: closed.append("repository"),
    )
    tasks = [
        (f"task-{n}", {"kind": "claim_evidence", "claim_id": f"c{n}", "ref_id": "r1"})
        for n in range(6)
    ]
    monkeypatch.setattr(verify_phase, "_pending_tasks", lambda *_a: tasks)
    monkeypatch.setattr(verify_phase, "_repo_open", lambda _run: repository)
    monkeypatch.setattr(
        verify_phase, "_read_claim_evidence_source",
        lambda *_a: (SimpleNamespace(tier="fulltext"), "source"))
    monkeypatch.setattr(verify_phase, "_sync_verify_runtime_setting", lambda _r: None)
    monkeypatch.setattr(
        verify_phase.ClaimEvidenceRuntime, "for_run", lambda *_a, **_k: Runtime())
    interrupted_at = []

    class Executor(verify_phase.ThreadPoolExecutor):
        def submit(self, *args):
            # The stop arrives between the second pair and the third.
            if len(handed_out) == 2:
                interrupted_at.append(time.monotonic())
                raise KeyboardInterrupt
            handed_out.append(args)
            return super().submit(*args)

    def interrupt():
        waiting.wait(5)
        interrupted_at.append(time.monotonic())
        _thread.interrupt_main()

    handed_out = []
    if while_handing_out:
        monkeypatch.setattr(verify_phase, "ThreadPoolExecutor", Executor)
    else:
        threading.Thread(target=interrupt, daemon=True).start()
    with pytest.raises(KeyboardInterrupt):
        verify_phase._execute_claim_evidence_tasks({"run_dir": str(tmp_path)})
    assert time.monotonic() - interrupted_at[0] < 2
    assert len(executed) <= 2, "no other pair may start after the stop"
    assert closed == ["runtime", "repository"]
