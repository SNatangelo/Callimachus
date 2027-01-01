# tests/test_reference_only_runtime.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import io
import hashlib

import pytest

from core.app import run as app_run
from core.app.cli import build_parser
from core.app.phases import report_gate
from core.app.runtime.repository import _runtime_state_from_repo
from core.infra.db import RunRepository
from core.infra.credential_catalog import capture_credential_inventory
from core.resolve import sources
from tests.test_infra import _current_fetch_task
from tests.test_report_bibliography import populated
from tests.test_recovery_regressions import make_run


class _TTY(io.StringIO):
    def isatty(self):
        return True


def test_parser_exposes_reference_only_mode():
    args = build_parser().parse_args(["--input", "paper.pdf", "--references-only"])

    assert args.references_only is True
    fork = build_parser().parse_args([
        "--run", "child", "--fork-reference-only-fetch", "parent"
    ])
    assert fork.fork_reference_only_fetch == "parent"


def test_reference_only_fetch_fork_preserves_parent_and_enters_fetch(tmp_path, monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_VERIFY_BACKENDS", "selected_backend")
    parent, repo, _refs = make_run(tmp_path, count=1)
    stored_ref = {"id": "r1", "ref_number": 1, "title": "Reference 1"}
    sources.store_text(
        parent, stored_ref,
        "abstract", "openalex", "Authenticated abstract.", mapping="fixture",
        identity_status="corroborated_bibliography", signal="title", score=1.0,
        library_ref=stored_ref,
    )
    repo.update_run_settings({"references_only": True, "no_fetch": False})
    repo.update_run_phase("done")
    repo.update_run_status("completed")
    repo.close()
    parent_db = tmp_path / "run" / "run.sqlite"
    parent_hash = hashlib.sha256(parent_db.read_bytes()).hexdigest()

    child = tmp_path / "fetch-child"
    result = app_run._fork_reference_only_fetch(
        parent, str(child), credential_inventory_at_start=list(
            capture_credential_inventory({})
        ),
    )

    assert result["parent_run_id"] == "recovery-test"
    assert hashlib.sha256(parent_db.read_bytes()).hexdigest() == parent_hash
    child_repo = RunRepository.open_readonly(str(child))
    try:
        assert child_repo.get_run().run_origin == "forked_from_reference_only"
        assert child_repo.get_run().phase == "fetch"
        assert child_repo.get_run_setting("references_only") is False
        assert child_repo.get_run_setting("no_fetch") is False
        assert child_repo.get_run_setting("verify_backends") == "selected_backend"
        provenance = child_repo.get_run_setting("frozen_fetch_provenance")
        assert provenance["baseline_run_id"] == "recovery-test"
        assert provenance["source_inventory_sha256"] == result["source_inventory_sha256"]
        assert len(child_repo.list_source_texts("r1")) == 1
        event = child_repo.list_phase_events()[0]
        assert event.phase == "fetch"
        assert event.payload == {
            "run_origin": "forked_from_reference_only",
            "parent_run_id": "recovery-test",
            "source_inventory_sha256": result["source_inventory_sha256"],
        }
    finally:
        child_repo.close()

    def pause_for_manual_fetch(state):
        child_repo = RunRepository.open(state["run_dir"])
        try:
            child_repo.create_task(
                task_id="fetch:manual", slot="fetch", ref_id="r1",
                task_payload=_current_fetch_task(child_repo),
            )
        finally:
            child_repo.close()
        return app_run.ACTION_REQUIRED

    monkeypatch.setitem(app_run.PHASE_FN, "fetch", pause_for_manual_fetch)
    assert app_run.drive(_runtime_state_from_repo(str(child))) == app_run.ACTION_REQUIRED
    child_repo = RunRepository.open_readonly(str(child))
    try:
        assert child_repo.get_run().phase == "fetch"
        assert child_repo.get_run().status == "paused"
        assert child_repo.get_task("fetch:manual").status == "pending"
    finally:
        child_repo.close()

    invalid = tmp_path / "not-reference-only"
    parent_repo = RunRepository.open(parent)
    try:
        parent_repo.update_run_settings({"references_only": False})
    finally:
        parent_repo.close()
    with pytest.raises(ValueError, match="references-only parent"):
        app_run._fork_reference_only_fetch(
            parent, str(invalid), credential_inventory_at_start=list(
                capture_credential_inventory({})
            ),
        )
    assert not invalid.exists()


def test_missing_backend_can_switch_to_reference_only(monkeypatch, tmp_path):
    state = {"run_dir": str(tmp_path), "phase": "verify"}
    saved = []
    monkeypatch.delenv("CITATION_VERIFIER_VERIFY_BACKENDS", raising=False)
    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    monkeypatch.setattr(app_run, "_save_state", lambda st: saved.append(dict(st)))

    decision = app_run._prepare_verify_backend(state, ask=lambda _prompt: "report")

    assert decision == "report"
    assert state["references_only"] is True
    assert saved[-1]["references_only"] is True


def test_missing_backend_selection_is_persisted_for_the_run(monkeypatch, tmp_path):
    state = {"run_dir": str(tmp_path), "phase": "verify"}
    saved = []
    monkeypatch.delenv("CITATION_VERIFIER_VERIFY_BACKENDS", raising=False)
    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    monkeypatch.setattr(app_run, "_save_state", lambda st: saved.append(dict(st)))

    decision = app_run._prepare_verify_backend(
        state,
        ask=lambda _prompt: "codex_cli",
    )

    assert decision == "verify"
    assert state["verify_backends"] == "codex_cli"
    assert saved[-1]["verify_backends"] == "codex_cli"


def test_missing_backend_without_interactive_input_pauses_before_verify(
    monkeypatch, tmp_path, capsys,
):
    from core.app.phases import verify as verify_phase

    state = {"run_dir": str(tmp_path), "phase": "verify"}
    monkeypatch.delenv("CITATION_VERIFIER_VERIFY_BACKENDS", raising=False)
    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    monkeypatch.setattr(
        verify_phase,
        "phase_verify",
        lambda _state: (_ for _ in ()).throw(
            AssertionError("Verify runtime must not start without a backend")
        ),
    )

    assert app_run.phase_verify(state) == app_run.ACTION_REQUIRED
    assert "Verify needs an LLM backend" in capsys.readouterr().err


def test_reference_only_resume_routes_around_fetch_work(monkeypatch, tmp_path):
    from core.app.phases import fetch as fetch_phase

    monkeypatch.setattr(
        fetch_phase,
        "phase_fetch",
        lambda _state: (_ for _ in ()).throw(AssertionError("Fetch must not run")),
    )
    state = {
        "run_dir": str(tmp_path),
        "phase": "fetch",
        "fetch_paused": True,
        "references_only": True,
    }

    assert app_run.phase_fetch(state) == "report"
    assert state["fetch_paused"] is False


def test_reference_only_and_backend_selection_round_trip_in_run_db(tmp_path):
    run = populated(tmp_path)
    repo = RunRepository.open(run)
    try:
        repo.update_run_settings(
            {"references_only": True, "verify_backends": "codex_cli"}
        )
    finally:
        repo.close()

    state = _runtime_state_from_repo(run)

    assert state["references_only"] is True
    assert state["verify_backends"] == "codex_cli"


def test_reference_only_phase_uses_standard_preview_template(tmp_path):
    run = populated(tmp_path)

    result = report_gate.phase_reference_report(
        {"run_dir": run, "references_only": True}
    )

    assert result == "done"
    html = (tmp_path / "run" / "report.preview.html").read_text(encoding="utf-8")
    assert '"preview":true' in html
    assert "Reference-check-only mode" in html
    assert not (tmp_path / "run" / "report.md").exists()
    repo = RunRepository.open_readonly(run)
    try:
        assert repo.get_run_setting("references_only") is True
        assert repo.get_run().phase == "done"
    finally:
        repo.close()
