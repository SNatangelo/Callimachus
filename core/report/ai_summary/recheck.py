# core/report/ai_summary/recheck.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Confirm that nothing a verified snapshot was built from has changed since."""

from __future__ import annotations

from typing import Any, Mapping

from core.report.ai_summary.artifact_io import (
    SummaryGenerationError, _canonical_json, _sha256,
)


def require_unchanged(snapshot: Mapping[str, Any]) -> None:
    """Refuse when the publication, the run or its results differ from ``snapshot``.

    The snapshot already passed the full verification and rebuild. The same
    published bytes with the same recomputed results need no second rebuild, so
    this compares contents (never dates or sizes) without rendering.
    """
    from core.infra.db import RunRepository
    from core.report.human.projection import build_human_report_projection
    from core.report.io import load_run_projection
    from core.report.publication import current as current_publication

    root = str(snapshot["root"])
    try:
        publication = current_publication(root, capture_files=True)
        repo = RunRepository.open_readonly(root)
        try:
            run = repo.get_run()
        finally:
            repo.close()
        projection = load_run_projection(root)
        manuscript_text = projection.get("manuscript_text")
        results = _canonical_json(build_human_report_projection(projection).as_dict())
    except Exception as exc:
        raise SummaryGenerationError(
            "canonical report changed during summary generation"
        ) from exc
    before = snapshot["publication"]
    if (
        any(publication.get(key) != before.get(key) for key in (
            "directory", "publication", "authority_bound", "pending", "files",
        ))
        or run.phase != "done" or run.status != "completed"
        or type(manuscript_text) is not str
        or _sha256(manuscript_text.encode("utf-8")) != snapshot["binding"]["manuscript_text_sha256"]
        or _sha256(results) != snapshot["results_sha256"]
    ):
        raise SummaryGenerationError("canonical report changed during summary generation")
