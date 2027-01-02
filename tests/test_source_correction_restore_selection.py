# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A partial restore must not silently promote an old root report."""
from __future__ import annotations

from pathlib import Path

import pytest


def _run(tmp_path, *, attested=False, corrected=True):
    from core.infra.db import RunRepository
    from core.infra.db.models import ExecutionAssuranceRecord

    assurance = (ExecutionAssuranceRecord(initial_origin="agent", protection="agent_attested",
                                          agent_identity="test-agent") if attested else None)
    repo = RunRepository.create(
        str(tmp_path), run_id="restored-run", input_path="paper.pdf", input_sha256="a" * 64,
        accuracy="standard", style="vancouver", model_id=None, http_profile="plain",
        challenge_mode="off", fixture_fingerprint="restore-selection", execution_assurance=assurance,
    )
    repo.replace_parse_payload(
        claims=[], references=[{"ref_id": "r1", "ref_number": 1, "raw_entry": "Combined source"}], citations=[],
    )
    if corrected:
        target = repo.source_correction_target("r1")
        request = repo.create_source_correction_request(
            target_ref_id="r1", base_sha256=target["base_sha256"],
            source_texts=["First work", "Second work"], channel_id="b" * 64,
            producer_class="local_operator_unattested", producer_identity="desktop-control",
        )
        result = repo.apply_source_correction_request(request["request_id"])
        correction_id = result["correction_id"]
        assert repo.set_source_correction_work_state(correction_id, expected="pending", state="scheduled")
        assert repo.set_source_correction_work_state(correction_id, expected="scheduled", state="published")
    repo.update_run_phase("done")
    repo.update_run_status("completed")
    # Public export gates on semantic Verify before it reaches publication.
    repo.update_run_settings({"references_only": False})
    repo.close()
    for name in ("report.md", "report.journal.md", "report.html", "report.preview.html"):
        (tmp_path / name).write_text("Retained old report", encoding="utf-8")


def test_corrected_local_run_with_missing_revision_never_selects_root_report(tmp_path):
    from core.app.desktop import load_run_brief, load_run_summary
    from core.gui.reviews.source_correction_history import stored_reports
    from core.report.human.public_export import export_public_html
    from core.report.human.sealing import verify_html_report
    from core.report.publication import previous_journal_for_revision
    from core.verify.verify_run import verify

    _run(tmp_path)
    for summary in (load_run_brief(str(tmp_path)), load_run_summary(str(tmp_path))):
        assert summary["available"]
        assert not summary["report_present"] and not summary["report_html_present"]
        assert summary["report_html_path"] is None and summary["report_selection_error"]
    assert {row["path"] for row in stored_reports(str(tmp_path))} == {str(tmp_path / "report.html")}
    assert any("report publication unavailable" in item for item in verify(str(tmp_path))["failures"])
    assert not verify_html_report(str(tmp_path))["ok"]
    with pytest.raises(ValueError, match="publication is unavailable"):
        export_public_html(str(tmp_path), str(tmp_path.parent / "public.html"))
    with pytest.raises(ValueError, match="publication is unavailable"):
        previous_journal_for_revision(str(tmp_path))


def test_corrected_attested_run_queries_authority_even_without_live_publication_files(tmp_path, monkeypatch):
    from core.app.desktop import load_run_brief
    from core.infra.integrity.gate import RunIntegrityGate
    from core.report.publication import VERSION

    _run(tmp_path, attested=True)
    calls = []

    class Client:
        def request(self, operation, **kwargs):
            calls.append((operation, kwargs))
            return {"publication": {"version": VERSION, "publication_id": "1" * 32,
                                    "manifest_sha256": "b" * 64}, "pending": True}

    monkeypatch.setattr(RunIntegrityGate, "from_environment", lambda *_args: type("Gate", (), {"client": Client()})())
    summary = load_run_brief(str(tmp_path))
    assert calls == [("committed_report_publication", {"run_dir": str(tmp_path)})]
    assert not summary["report_present"] and not summary["report_html_present"]
    assert summary["report_selection_error"]


def test_authority_selected_revision_remains_usable_without_live_pointer(tmp_path, monkeypatch):
    from core.app.desktop import load_run_brief
    from core.infra.integrity.gate import RunIntegrityGate
    from core.report.publication import new_revision, stage_manifest

    _run(tmp_path, attested=True)
    publication_id, directory = new_revision(str(tmp_path))
    for name in ("report.md", "report.journal.md", "report.html"):
        Path(directory, name).write_text("Certified report", encoding="utf-8")
    pointer = stage_manifest(publication_id, directory)

    class Client:
        def request(self, operation, **kwargs):
            assert operation == "committed_report_publication" and kwargs["run_dir"] == str(tmp_path)
            return {"publication": pointer, "pending": True}

    monkeypatch.setattr(RunIntegrityGate, "from_environment", lambda *_args: type("Gate", (), {"client": Client()})())
    summary = load_run_brief(str(tmp_path))
    assert summary["report_authority_bound"] and summary["report_publication_pending"]
    assert summary["report_html_path"] == str(Path(directory, "report.html"))


def test_uncorrected_local_run_keeps_its_original_report_selection(tmp_path):
    from core.app.desktop import load_run_brief
    _run(tmp_path, corrected=False)
    assert load_run_brief(str(tmp_path))["report_html_path"] == str(tmp_path / "report.html")


def test_unrevised_attested_run_without_authority_does_not_select_root(tmp_path, monkeypatch):
    from core.app.desktop import load_run_brief
    _run(tmp_path, attested=True, corrected=False)
    monkeypatch.delenv("CITATION_VERIFIER_INTEGRITY_SOCKET", raising=False)
    summary = load_run_brief(str(tmp_path))
    assert summary["available"] and summary["report_selection_error"]
    assert not summary["report_html_present"] and summary["report_html_path"] is None


def test_attested_revision_without_html_never_falls_back_to_root_preview(tmp_path, monkeypatch):
    from core.app.desktop import load_run_brief
    from core.infra.integrity.gate import RunIntegrityGate
    from core.report.publication import new_revision, stage_manifest

    _run(tmp_path, attested=True)
    publication_id, directory = new_revision(str(tmp_path))
    for name in ("report.md", "report.journal.md"):
        Path(directory, name).write_text("Certified report", encoding="utf-8")
    pointer = stage_manifest(publication_id, directory)

    class Client:
        def request(self, operation, **kwargs):
            return {"publication": pointer, "pending": False}

    monkeypatch.setattr(RunIntegrityGate, "from_environment", lambda *_args: type("Gate", (), {"client": Client()})())
    summary = load_run_brief(str(tmp_path))
    assert summary["report_present"] and not summary["report_html_present"]
    assert summary["report_html_path"] is None


def test_background_desktop_does_not_open_restored_root_as_current(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from core.gui.desktop import create_desktop_window

    _run(tmp_path)
    monkeypatch.setattr("core.gui.desktop.user_data_root", lambda: tmp_path / "data")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = create_desktop_window(background_loading=True, latest_loader=lambda: None)
    try:
        window._run_dir = str(tmp_path)
        window._display_run_done = True
        window._latest_run_row = None
        window._history_rows = []
        assert window._current_report_path() is None
    finally:
        window.close()
        app.processEvents()
