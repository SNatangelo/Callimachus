# core/report/ai_summary/selection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Tell, at once, which report file the application opens for a run.

A run has one current report, and an AI summary is inside it. Seals and results
are verified when a report is generated, exported or checked from the command
line; opening a file only reads its seal line.

Runs made by an earlier trial version kept the page with the summary as a
separate file. Such a page still opens when it was made from exactly the
current report.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import stat
from typing import NamedTuple

from core.report.ai_summary.artifact_io import (
    SummaryGenerationError, _directory, _is_reparse, _read_file, _root, _sha256, _strict_json,
)


_MAX_HTML_BYTES = 32 * 1024 * 1024
_SEAL_BYTES = 64 * 1024  # the seal line is the end of the page
_SEPARATE_MANIFEST_SCHEMA = "callimachus.ai-summary-seal.v1"
_REVISION_NAME = re.compile(r"[0-9]{6}\Z")


class ReportChoice(NamedTuple):
    path: str
    summary: str  # "ready", "missing" (none was made) or "unusable"


def page_has_summary(report_html: str | os.PathLike[str]) -> bool:
    """Whether the report page says that it carries a summary."""
    from core.report.human.sealing import SEAL_SCHEMA_WITH_SUMMARY, parse_html_seal

    try:
        with open(report_html, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - _SEAL_BYTES))
            end = stream.read().decode("utf-8", errors="ignore")
        return parse_html_seal(end)["schema"] == SEAL_SCHEMA_WITH_SUMMARY
    except (OSError, ValueError):
        return False


def report_to_open(run_dir: str | os.PathLike[str], canonical_path: str) -> ReportChoice:
    """The current report, or its separate page with the summary in an older run."""
    if page_has_summary(canonical_path):
        return ReportChoice(canonical_path, "ready")
    try:
        directory = _separate_summary(_root(run_dir))
        if directory is None:
            return ReportChoice(canonical_path, "missing")
        payload = _strict_json(_read_file(directory / "manifest.json"))["payload"]
        written_for = payload["input"]
        canonical = Path(canonical_path)
        report = directory / "report.html"
        if (
            payload["schema"] == _SEPARATE_MANIFEST_SCHEMA
            and written_for["report_html_sha256"] == _sha256(_read_file(canonical, _MAX_HTML_BYTES))
            and written_for["report_md_sha256"]
            == _sha256(_read_file(canonical.with_name("report.md"), _MAX_HTML_BYTES))
            and payload["html_sha256"] == _sha256(_read_file(report, _MAX_HTML_BYTES))
        ):
            return ReportChoice(str(report), "ready")
    except (SummaryGenerationError, OSError, KeyError, TypeError):
        pass
    return ReportChoice(canonical_path, "unusable")


def _separate_summary(root: Path) -> Path | None:
    """The newest complete summary folder written by an earlier trial version."""
    revisions = root / "ai-summary" / "revisions"
    if not os.path.lexists(revisions):
        return None
    _directory(revisions.parent)
    _directory(revisions)
    complete = []
    for path in revisions.iterdir():
        info = os.lstat(path)
        if _is_reparse(info):
            raise SummaryGenerationError("AI summary revisions cannot contain links")
        if (
            stat.S_ISDIR(info.st_mode) and _REVISION_NAME.fullmatch(path.name)
            and os.path.lexists(path / "manifest.json")
        ):
            complete.append(path)
    return max(complete, default=None, key=lambda path: path.name)
