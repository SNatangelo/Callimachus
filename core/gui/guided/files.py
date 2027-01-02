# core/gui/guided/files.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source-file checks and sidecar readers for Guided Fetch."""
from __future__ import annotations

import hashlib
from pathlib import Path

from core.shared.filesystem_paths import io_path


def _preflight_source_file(path: str, tier: str, run_dir: str | None = None) -> str:
    """Check readable source bytes before staging, without admitting evidence."""
    from core.fetch.extraction import fetch_html
    from core.parse import extract as parse_extract

    candidate = Path(path)
    candidate_io = Path(io_path(candidate))
    suffix = candidate.suffix.lower()
    try:
        parse_extract.probe_file(str(candidate_io))
    except (OSError, RuntimeError, ValueError) as exc:
        detail = str(exc).replace("\u2014", ":")
        raise ValueError(f"Cannot read {candidate.name}: {detail}") from exc
    try:
        if suffix in {".htm", ".html", ".xhtml"} and fetch_html.is_challenge_html(
            candidate_io.read_bytes().decode("utf-8", errors="replace")
        ):
            raise ValueError("the HTML contains a browser challenge or login page")
        from core.fetch.extraction import source_pdf
        text, _format, details = source_pdf.extract_text(str(candidate_io), run_dir)
    except (OSError, RuntimeError, ValueError) as exc:
        if suffix == ".pdf" and tier == "fulltext":
            # A valid PDF with no extractable text can enter the existing OCR path.
            return "ocr_pending"
        detail = str(exc).replace("\u2014", ":")
        raise ValueError(f"Cannot read text from {candidate.name}: {detail}") from exc
    if not text.strip():
        if suffix == ".pdf" and tier == "fulltext":
            return "ocr_pending"
        raise ValueError(f"{candidate.name} contains no readable text")
    if suffix in {".htm", ".html", ".xhtml"} and tier == "fulltext" and (
        details.get("html_outcome") == "abstract_only"
        or not fetch_html.html_fulltext_ok(text)
    ):
        raise ValueError(
            f"{candidate.name} does not contain readable full text. "
            "Choose Abstract if it is an authentic abstract, or capture the full article."
        )
    return "readable"


def _source_file_stamp(path: str) -> tuple[int, int, int, int] | None:
    """Return a cheap identity stamp used to detect changes while a save waits."""
    candidate = Path(io_path(path))
    try:
        if candidate.is_symlink() or not candidate.is_file():
            return None
        info = candidate.stat()
    except OSError:
        return None
    return (
        int(info.st_dev),
        int(info.st_ino),
        int(info.st_size),
        int(info.st_mtime_ns),
    )


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    candidate = Path(io_path(path))
    if candidate.is_symlink() or not candidate.is_file():
        raise ValueError("captured source must be a regular, non-symlink file")
    with candidate.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_preview(path: str) -> str | None:
    """Read the start of a source text; None when it cannot be read."""
    try:
        with Path(io_path(path)).open("r", encoding="utf-8", errors="replace") as source:
            return source.read(100_000)
    except (OSError, ValueError):
        return None


def _read_parsed_text(path: str | None) -> str | None:
    """Read an existing parsed text sidecar completely, without source extraction."""
    if not isinstance(path, str) or Path(path).suffix.lower() != ".txt":
        return None
    try:
        with Path(io_path(path)).open("r", encoding="utf-8", errors="replace") as source:
            return source.read()
    except (OSError, ValueError):
        return None
