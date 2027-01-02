# tests/test_parse_review_pause_resume.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from hashlib import sha256
from types import SimpleNamespace

import pytest

from core.app.parse_review import ParseReviewController
from core.app.phases import parse as parse_phase
from core.app.run import _apply_resume_table_verification, phase_parse
from core.app.runtime.repository import _runtime_state_from_repo, _save_state
from core.infra.db.repository import RunRepository
from core.infra.db.run_setting_storage import normalize_setting


def _repo(tmp_path):
    repo = RunRepository.create(
        str(tmp_path), run_id="review", input_path="input.md", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="f",
    )
    repo.replace_parse_payload(
        claims=[{"claim_id": "claim-1", "sentence": "Claim", "marker_numbers": [1]}],
        references=[{"ref_id": "ref-1", "ref_number": 1, "raw_entry": "Alpha (2020)"}],
        citations=[{"claim_id": "claim-1", "ref_id": "ref-1", "ref_number": 1}],
        footnote_notes=[{
            "note_id": "note-1", "manuscript_id": "m", "note_number": 1,
            "raw_note": "Alpha (2020)", "extraction_status": "sources_extracted",
        }],
        footnote_note_sources=[{
            "note_id": "note-1", "ref_id": "ref-1", "source_order": 0,
            "raw_start": 0, "raw_end": len("Alpha (2020)"),
        }],
        claim_footnotes=[{"claim_id": "claim-1", "note_id": "note-1"}],
        footnote_note_parents=[{"note_id": "note-1", "ref_id": "ref-1"}],
    )
    return repo


def test_manual_parse_review_resume_applies_without_reparsing(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    st = {
        "run_dir": str(tmp_path), "phase": "parse", "manual_review": True,
        "parse_review_paused": True, "manual_review_ref_numbers": [1],
    }
    try:
        assert parse_phase._emit_manual_parse_review_tasks(st, repo, {
            "footnote_notes": [{"note_id": "note-1", "extraction_status": "ambiguous"}],
        }) == 2
        assert parse_phase._emit_manual_parse_review_tasks(st, repo, {
            "footnote_notes": [{"note_id": "note-1", "extraction_status": "ambiguous"}],
        }) == 2
        for task in repo.list_tasks(slot="parse_review"):
            target_hash = task.task_payload["target_sha256"]
            answer = {"target_sha256": target_hash, "reason": "reviewed"}
            if task.task_payload["review_kind"] == "footnote_source_review":
                answer["action"] = "no_sources"
            else:
                answer.update(action="correct_identity", title="Correct title", doi=None)
            repo.submit_task_answer(task_id=task.task_id, actor_type="user", raw_payload=answer)
    finally:
        repo.close()

    def fail_if_reparsed(*_args, **_kwargs):
        raise AssertionError("paused Parse review must not rerun parser")

    monkeypatch.setattr(parse_phase.parse_manuscript, "parse", fail_if_reparsed)
    saved = []
    result = parse_phase.phase_parse(
        st, _progress=lambda _message: None, _configure_debug_mode=lambda _st: None,
        _repo_open=RunRepository.open, _save_state=lambda state: saved.append(dict(state)),
    )
    assert result == "resolve"
    assert st["parse_review_paused"] is False
    assert saved
    repo = RunRepository.open(str(tmp_path))
    try:
        assert {task.status for task in repo.list_tasks(slot="parse_review")} == {"applied"}
        assert repo.effective_footnote_sources("note-1") == []
        assert repo.effective_reference_identity("ref-1")["title"] == "Correct title"
    finally:
        repo.close()


def test_manual_parse_review_pending_remains_paused(tmp_path):
    repo = _repo(tmp_path)
    st = {"run_dir": str(tmp_path), "phase": "parse", "parse_review_paused": True,
          "manual_review_ref_numbers": [1]}
    try:
        repo.create_manual_parse_review(
            task_id="review-pending", review_kind="footnote_source_review",
            target_id="note-1", instructions="review",
        )
    finally:
        repo.close()
    saved = []
    assert parse_phase.phase_parse(
        st, _progress=lambda _message: None, _configure_debug_mode=lambda _st: None,
        _repo_open=RunRepository.open, _save_state=lambda state: saved.append(dict(state)),
    ) == parse_phase.ACTION_REQUIRED
    assert saved[-1]["manual_review_ref_numbers"] == [1]


def test_skipped_manual_parse_reviews_resume_without_effective_overlay(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    st = {
        "run_dir": str(tmp_path), "phase": "parse", "manual_review": True,
        "parse_review_paused": True, "manual_review_ref_numbers": [1],
    }
    try:
        assert parse_phase._emit_manual_parse_review_tasks(st, repo, {
            "footnote_notes": [{"note_id": "note-1", "extraction_status": "ambiguous"}],
        }) == 2
        effective_before = repo.effective_parse_payload()
    finally:
        repo.close()

    def local_resolution(run_dir, *_args, **_kwargs):
        repo = RunRepository.open_readonly(run_dir)
        try:
            assurance = repo.get_execution_assurance()
        finally:
            repo.close()
        return SimpleNamespace(gate=None, assurance=assurance)

    monkeypatch.setattr("core.app.parse_review.resolve_existing", local_resolution)
    answers = ParseReviewController(str(tmp_path)).skip_remaining_reviews()
    assert len(answers) == 2
    assert len({answer["answer_id"] for answer in answers}) == 2

    def fail_if_reparsed(*_args, **_kwargs):
        raise AssertionError("skipped Parse review must not rerun parser")

    monkeypatch.setattr(parse_phase.parse_manuscript, "parse", fail_if_reparsed)
    saved = []
    result = parse_phase.phase_parse(
        st, _progress=lambda _message: None, _configure_debug_mode=lambda _st: None,
        _repo_open=RunRepository.open, _save_state=lambda state: saved.append(dict(state)),
    )
    assert result == "resolve"
    assert st["parse_review_paused"] is False
    assert saved

    repo = RunRepository.open(str(tmp_path))
    try:
        tasks = repo.list_tasks(slot="parse_review")
        assert len(tasks) == 2
        assert {task.status for task in tasks} == {"applied"}
        assert {
            repo.get_latest_task_answer(task.task_id).raw_payload["action"]
            for task in tasks
        } == {"skip_review"}
        assert repo.effective_parse_payload() == effective_before
        assert repo.effective_footnote_sources("note-1") == [{
            "ref_id": "ref-1", "source_order": 0,
            "raw_start": 0, "raw_end": len("Alpha (2020)"),
        }]
        assert repo.effective_reference_identity("ref-1")["title"] is None
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM manual_footnote_source_overrides"
        ).fetchone()[0] == 0
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM manual_reference_identity_overrides"
        ).fetchone()[0] == 0
    finally:
        repo.close()


def test_manual_parse_review_without_tasks_continues_to_resolve(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    repo.close()
    parse_payload = {
        "manuscript": {"format": "txt", "full_text": "Claim [1].", "sha256": "x",
                       "citation_mode": "numeric", "parser_version": "test", "ocr": False, "ocr_method": None},
        "claims": [{"claim_id": "claim-1", "sentence": "Claim [1].", "marker_numbers": [1]}],
        "references": [{"ref_id": "ref-1", "ref_number": 1, "raw_entry": "Alpha (2020)"}],
        "citations": [{"claim_id": "claim-1", "ref_id": "ref-1", "ref_number": 1}],
        "_debug": {"reference_coverage": {
            "cited": 1, "total": 1, "pct": 100.0, "in_prose": 1,
            "in_tables": 0, "uncited": [], "warning": None, "fatal": False,
        }},
    }
    monkeypatch.setattr(parse_phase.parse_manuscript, "parse", lambda *_args, **_kwargs: (parse_payload, ""))
    st = {
        "run_dir": str(tmp_path), "input": "input.md", "phase": "parse",
        "manual_review": True, "style": "vancouver",
    }
    saved = []
    assert parse_phase.phase_parse(
        st, _progress=lambda _message: None, _configure_debug_mode=lambda _st: None,
        _repo_open=RunRepository.open, _save_state=lambda state: saved.append(dict(state)),
    ) == "resolve"
    assert not st.get("parse_review_paused")
    repo = RunRepository.open(str(tmp_path))
    try:
        assert repo.list_tasks(slot="parse_review") == []
    finally:
        repo.close()


def test_manual_review_ref_numbers_are_closed_and_canonical():
    assert normalize_setting("manual_review_ref_numbers", [3, 1, 3]) == [1, 3]
    with pytest.raises(ValueError):
        normalize_setting("manual_review_ref_numbers", [0])


def test_manual_review_settings_round_trip(tmp_path):
    repo = _repo(tmp_path)
    try:
        repo.update_run_settings({
            "manual_review": True,
            "parse_review_paused": True,
            "manual_review_ref_numbers": [3, 1, 3],
        })
        settings = repo.list_run_settings()
    finally:
        repo.close()
    assert settings["manual_review"] is True
    assert settings["parse_review_paused"] is True
    assert settings["manual_review_ref_numbers"] == [1, 3]


def _table_run(tmp_path, *, verify_tables):
    tmp_path.mkdir(exist_ok=True)
    paper = tmp_path / "input.md"
    paper.write_text(
        "The treatment improved survival in the published study [1].\n\n"
        "[2] | 28.4 | 3.1\n\n"
        "## References\n\n"
        "[1] Smith J. Treatment outcomes. Test Journal. 2020;10:12-17.\n"
        "[2] Brown A. Benchmark results. Test Journal. 2021;11:13-18.\n",
        encoding="utf-8",
    )
    repo = RunRepository.create(
        str(tmp_path), run_id="table-review", input_path=str(paper),
        input_sha256=sha256(paper.read_bytes()).hexdigest(),
        accuracy="standard", style="vancouver", model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="f",
    )
    repo.close()
    return {
        "run_dir": str(tmp_path), "input": str(paper), "phase": "parse",
        "style": "vancouver", "verify_table_citations": verify_tables,
        "manual_review": True, "manual_review_ref_numbers": [1],
    }


def _parse_table_state(state):
    repo = RunRepository.open(state["run_dir"])
    try:
        return (
            sorted(citation.ref_number for citation in repo.list_citations()),
            [citation["ref_number"] for citation in repo.parse_table_citations()],
            repo.get_run_setting("verify_table_citations"),
        )
    finally:
        repo.close()


def test_table_opt_in_survives_pre_parse_resume(tmp_path, monkeypatch):
    monkeypatch.setenv(parse_phase.parse_manuscript.ENV_VERIFY_TABLE_CITATIONS, "0")
    state = _table_run(tmp_path, verify_tables=True)
    _save_state(state)
    resumed = _runtime_state_from_repo(state["run_dir"])
    assert phase_parse(resumed) == parse_phase.ACTION_REQUIRED
    assert _parse_table_state(resumed) == ([1, 2], [], True)
    paused = _runtime_state_from_repo(state["run_dir"])
    _apply_resume_table_verification(paused, requested=True)
    assert phase_parse(paused) == parse_phase.ACTION_REQUIRED
    assert _parse_table_state(paused) == ([1, 2], [], True)


def test_table_policies_are_isolated_and_cannot_change_during_review(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv(parse_phase.parse_manuscript.ENV_VERIFY_TABLE_CITATIONS, "0")
    enabled = _table_run(tmp_path / "enabled", verify_tables=True)
    disabled = _table_run(tmp_path / "disabled", verify_tables=False)
    assert phase_parse(enabled) == parse_phase.ACTION_REQUIRED
    assert phase_parse(disabled) == parse_phase.ACTION_REQUIRED

    paused = _runtime_state_from_repo(disabled["run_dir"])
    with pytest.raises(RuntimeError, match="after parsing"):
        _apply_resume_table_verification(paused, requested=True)
    assert _parse_table_state(paused) == ([1], [2], False)
