# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resuming an interrupted or completed run (real CLI, offline doubles only)."""
from __future__ import annotations

from tests._cli_lab import Lab


def _driver_main(lab, *argv):
    """Call the CLI entry point that turns Ctrl+C into exit 130."""
    from core.app import run as driver

    return lab._call(driver.main, [str(arg) for arg in argv])


def _verify_runtime(lab):
    repo = lab.repo()
    try:
        return repo.get_run_setting("verify_runtime")
    finally:
        repo.close()


def test_resuming_a_completed_run_keeps_its_sealed_verify_runtime(tmp_path):
    lab = Lab(tmp_path)
    lab.completed_parent()
    sealed = _verify_runtime(lab)
    lab.environ.update(CITATION_VERIFIER_REASONING="on", CITATION_VERIFIER_CONTEXT_PROFILE="small")
    rc, output = lab.resume()
    assert rc == 0, output[-2000:]
    assert "differs from the run's frozen Verify runtime" in output
    assert _verify_runtime(lab) == sealed
    rc, output = lab.cli("--run", lab.run_dir, "--status")
    assert "GATE: ok" in output, output[-2000:]


def test_resume_with_changed_verify_settings_names_them_and_exits_cleanly(tmp_path):
    from unittest import mock

    from core.app.phases import verify as verify_phase

    lab = Lab(tmp_path)
    real_sync = verify_phase._sync_verify_runtime_setting
    calls = []

    def interrupt_after_freeze(repository):
        # Verify froze its policy just before this call: stop here once.
        calls.append(1)
        if len(calls) == 1:
            raise KeyboardInterrupt
        return real_sync(repository)

    rc, output = lab.start()
    if rc == 10:
        lab.tasks("skip-fetch", "--run", lab.run_dir)
    with mock.patch.object(verify_phase, "_sync_verify_runtime_setting", interrupt_after_freeze):
        rc, output = _driver_main(lab, "--run", lab.run_dir, "--resume")
    assert rc == 130, output[-2000:]
    frozen = _verify_runtime(lab)

    lab.environ["CITATION_VERIFIER_VERIFY_MAX_IN_FLIGHT"] = "2"
    rc, output = lab.resume()
    assert isinstance(rc, str), (rc, output[-2000:])
    assert "Verify settings differ from the ones this run froze" in rc
    assert "max_in_flight" in rc.lower() or "in_flight" in rc.lower(), rc

    del lab.environ["CITATION_VERIFIER_VERIFY_MAX_IN_FLIGHT"]
    lab.environ["CITATION_VERIFIER_REASONING"] = "on"
    rc, output = lab.resume()
    assert isinstance(rc, str) and "reasoning" in rc.lower(), (rc, output[-2000:])

    del lab.environ["CITATION_VERIFIER_REASONING"]
    rc, output = lab.resume()
    assert rc == 0, output[-2000:]
    assert lab.run_row()["phase"] == "done"
    # Verify projects its frozen backend/model labels; nothing else moved.
    labels = {"backend", "model"}
    final = _verify_runtime(lab)
    assert {k: v for k, v in final.items() if k not in labels} == {
        k: v for k, v in frozen.items() if k not in labels
    }


def test_a_mid_verify_resume_with_a_different_runtime_judges_nothing(tmp_path):
    from unittest import mock

    from core.app.phases import verify as verify_phase

    lab = Lab(tmp_path)
    real_sync = verify_phase._sync_verify_runtime_setting
    calls = []

    def interrupt_after_freeze(repository):
        calls.append(1)
        if len(calls) == 1:
            raise KeyboardInterrupt
        return real_sync(repository)

    rc, output = lab.start()
    if rc == 10:
        lab.tasks("skip-fetch", "--run", lab.run_dir)
    with mock.patch.object(verify_phase, "_sync_verify_runtime_setting", interrupt_after_freeze):
        rc, output = _driver_main(lab, "--run", lab.run_dir, "--resume")
    assert rc == 130, output[-2000:]
    frozen = _verify_runtime(lab)
    assert lab.jury.requests == []

    # require_fulltext is part of the runtime the report states, not of the
    # frozen provider policy: the resume must refuse before judging a pair.
    lab.environ["CITATION_VERIFIER_REQUIRE_FULLTEXT"] = "1"
    rc, output = lab.resume()
    assert isinstance(rc, str), (rc, output[-2000:])
    assert "Verify runtime differs" in rc and "require_fulltext" in rc, rc
    assert "--fresh-start" in rc
    assert lab.jury.requests == []
    assert _verify_runtime(lab) == frozen

    del lab.environ["CITATION_VERIFIER_REQUIRE_FULLTEXT"]
    rc, output = lab.resume()
    assert rc == 0, output[-2000:]
    assert lab.run_row()["phase"] == "done"
    assert len(lab.jury.asked("explanation_evidence")) == 2


def test_a_published_verify_terminal_has_already_applied_its_task(tmp_path):
    from unittest import mock

    from core.verify.claim_evidence.runtime import ClaimEvidenceRuntime

    lab = Lab(tmp_path)
    rc, output = lab.start()
    if rc == 10:
        lab.tasks("skip-fetch", "--run", lab.run_dir)
    real_execute = ClaimEvidenceRuntime.execute
    published = []

    def execute_then_interrupt(self, task, **kwargs):
        terminal = real_execute(self, task, **kwargs)
        published.append(kwargs.get("task_id"))
        # Nothing after the controller returned has run for this pair.
        raise KeyboardInterrupt

    with mock.patch.object(ClaimEvidenceRuntime, "execute", execute_then_interrupt):
        rc, output = _driver_main(lab, "--run", lab.run_dir, "--resume")
    assert rc != 0, output[-2000:]
    assert published and all(published), published
    statuses = {
        row["task_id"]: row["status"]
        for row in lab.sql("SELECT task_id, status FROM tasks WHERE task_kind='claim_evidence'")
    }
    assert {statuses[handle] for handle in published} == {"applied"}, statuses
    assert lab.jury.requests

    rc, output = lab.resume()
    assert rc == 0, output[-2000:]
    assert lab.run_row()["phase"] == "done"
    # The verdict published before the interruption is kept: no pair is asked twice.
    assert len(lab.jury.asked("explanation_evidence")) == 2


def test_an_interruption_after_the_parse_payload_still_emits_the_requested_review(tmp_path):
    from unittest import mock

    from core.app.phases import parse as parse_phase

    lab = Lab(tmp_path)
    real = parse_phase._report_coverage
    calls = []

    def interrupt_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise KeyboardInterrupt
        return real(*args, **kwargs)

    with mock.patch.object(parse_phase, "_report_coverage", interrupt_once):
        rc, output = _driver_main(
            lab, "--input", lab.input, "--run", lab.run_dir, "--accuracy", "standard",
            "--style", "vancouver", "--proceed", "--manual-review-ref-number", "1",
        )
        assert rc == 130, output[-2000:]
        assert lab.run_row()["phase"] == "parse"
        rc, output = lab.resume()
    assert rc == 10, output[-2000:]
    assert lab.sql("SELECT COUNT(*) AS n FROM tasks WHERE task_kind='manual_parse_review'")[0]["n"] >= 1


def test_a_source_file_edited_on_disk_stops_resume_and_tasks_with_a_clear_message(tmp_path):
    import os
    from unittest import mock

    from core.app.phases import verify as verify_phase

    lab = Lab(tmp_path)
    real_sync = verify_phase._sync_verify_runtime_setting
    calls = []

    def interrupt_after_emission(repository):
        # Verify tasks exist by now: stop once before any pair is judged.
        calls.append(1)
        if len(calls) == 1:
            raise KeyboardInterrupt
        return real_sync(repository)

    rc, output = lab.start()
    if rc == 10:
        lab.tasks("skip-fetch", "--run", lab.run_dir)
    with mock.patch.object(verify_phase, "_sync_verify_runtime_setting", interrupt_after_emission):
        rc, output = _driver_main(lab, "--run", lab.run_dir, "--resume")
    assert rc == 130, output[-2000:]
    rows = lab.sql(
        "SELECT DISTINCT s.stored_path FROM task_claim_evidence_details AS d "
        "JOIN source_texts AS s ON s.source_text_id = d.source_text_id"
    )
    assert rows, "the interrupted Verify left no claim-evidence task"
    stored_path = rows[0]["stored_path"]
    path = os.path.join(lab.run_dir, *stored_path.split("/"))
    with open(path, "rb") as handle:
        original = handle.read()
    with open(path, "ab") as handle:
        handle.write(b"\nedited after Fetch\n")

    rc, output = lab.resume()
    assert isinstance(rc, str), (rc, output[-2000:])
    assert rc.startswith("Run stopped: the stored source text " + stored_path), rc
    assert "Restore the original file and resume" in rc
    assert lab.run_row()["phase"] == "verify"
    # The stop leaves a resumable run that keeps its recorded phase.
    assert lab.run_row()["status"] == "interrupted"
    repo = lab.repo()
    try:
        assert repo.can_resume() and repo.can_restart()
    finally:
        repo.close()
    rc, output = lab.tasks("list", "--run", lab.run_dir, "--slot", "verify")
    assert isinstance(rc, str) and rc.startswith("tasks: the stored source text"), (rc, output[-2000:])

    with open(path, "wb") as handle:
        handle.write(original)
    rc, output = lab.resume()
    assert rc == 0, output[-2000:]
    assert lab.run_row()["phase"] == "done"


def test_a_mid_verify_runtime_refusal_comes_before_any_verify_work(tmp_path):
    import pytest
    from unittest import mock

    from core.app.phases import verify as verify_phase

    calls = []

    def record(name, result=None):
        def call(*_args, **_kwargs):
            calls.append(name)
            return result
        return call

    work = {
        "_retire_web_secondhand_tasks": None,
        "_materialize_resolve_abstracts": None,
        "_apply_answered_source_identity_attestations": None,
        "_emit_verify_tasks": {"pairs": 0},
        "_execute_claim_evidence_tasks": 0,
    }
    with mock.patch.multiple(
        verify_phase, **{name: record(name, result) for name, result in work.items()}
    ):
        with pytest.raises(SystemExit, match="Verify runtime differs.*require_fulltext"):
            verify_phase.phase_verify({
                "run_dir": str(tmp_path), "_verify_runtime_mismatch": ("require_fulltext",),
            })
    # No task is retired, no attestation applied and no task emitted.
    assert calls == []


def test_a_phase_change_without_a_run_database_stops_the_driver(tmp_path):
    import pytest

    from core.app.runtime.repository import _repo_mark_phase

    with pytest.raises(SystemExit, match="no sqlite run database found"):
        _repo_mark_phase(str(tmp_path), "fetch", status="active", event_type="enter")
