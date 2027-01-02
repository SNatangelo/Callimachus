# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report revisions must stay inside their owning run."""
from __future__ import annotations

import os
import subprocess

import pytest

from core.report.publication import new_revision


def test_revision_rejects_linked_or_junction_revision_directory(tmp_path):
    run = tmp_path / "run"
    outside = tmp_path / "outside"
    run.mkdir()
    outside.mkdir()
    link = run / "report-revisions"
    if os.name == "nt":
        result = subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(link), str(outside)],
            capture_output=True, text=True, check=False,
        )
        if result.returncode:
            pytest.skip("Windows junction creation is unavailable")
    else:
        os.symlink(outside, link, target_is_directory=True)
    with pytest.raises(ValueError, match="real directory"):
        new_revision(str(run))
    assert list(outside.iterdir()) == []


def test_attested_history_without_authority_remains_readable_without_live_pointer_fallback(tmp_path, monkeypatch):
    from core.app.desktop import load_run_brief
    from core.infra.db import RunRepository
    from core.infra.db.models import ExecutionAssuranceRecord
    from core.report.publication import stage_manifest, stage_pointer

    repo = RunRepository.create(
        str(tmp_path), run_id="offline-history", input_path="paper.pdf", input_sha256="a" * 64,
        accuracy="standard", style=None, model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="offline", execution_assurance=ExecutionAssuranceRecord(
            initial_origin="agent", protection="agent_attested", agent_identity="test-agent",
        ),
    )
    repo.update_run_phase("done")
    repo.update_run_status("completed")
    repo.close()
    (tmp_path / "report.html").write_text("old root report", encoding="utf-8")
    publication_id, directory = new_revision(str(tmp_path))
    from pathlib import Path
    Path(directory, "report.md").write_text("candidate", encoding="utf-8")
    Path(directory, "report.journal.md").write_text("candidate journal", encoding="utf-8")
    Path(directory, "report.html").write_text("candidate html", encoding="utf-8")
    stage_pointer(str(tmp_path), stage_manifest(publication_id, directory))
    monkeypatch.delenv("CITATION_VERIFIER_INTEGRITY_SOCKET", raising=False)
    brief = load_run_brief(str(tmp_path))
    assert brief["available"] and brief["run_id"] == "offline-history"
    assert not brief["report_present"] and not brief["report_html_present"]
    assert brief["report_html_path"] is None and brief["report_selection_error"]


def test_stored_reports_include_parent_and_pending_artifacts_without_claiming_current(tmp_path):
    from pathlib import Path
    from core.gui.reviews.source_correction_history import stored_reports
    from core.report.publication import new_revision

    publication_id, directory = new_revision(str(tmp_path))
    Path(directory, "report.md").write_text("candidate", encoding="utf-8")
    archive = tmp_path / "source-revisions" / ("a" * 64)
    archive.mkdir(parents=True)
    (archive / "report.md").write_text("parent", encoding="utf-8")
    reports = stored_reports(str(tmp_path))
    assert {row["path"] for row in reports} == {str(Path(directory, "report.md")), str(archive / "report.md")}
    assert {row["kind"] for row in reports} == {"revision", "parent"}
