# core/fetch/extraction/source_pdf_manifest.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Which files identify the PDF extraction code, and their build-time digests.

A packaged application has no ``.py`` files on disk, so the build records what
the extraction cache would otherwise read. Standard library only: the desktop
build loads this file by path.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
from pathlib import Path
import re


MANIFEST_NAME = "pdf-extraction-manifest.json"
_MANIFEST_FORMAT = 1
_EXTRA_DEPENDENCY_FILES = (
    "fetch/extraction/pdf.py",
    "fetch/extraction/pdf_quality.py",
    "fetch/extraction/pdfminer_columns.py",
    "fetch/extraction/pdfminer_pages.py",
    "fetch/extraction/pymupdf_layout.py",
    "fetch/extraction/source_pdf.py",
    "fetch/extraction/source_pdf_manifest.py",
    "shared/child_window.py",
    "shared/pdf_text.py",
)
_LIBRARIES = {"pymupdf": "PyMuPDF", "pdfminer": "pdfminer.six"}
_SHA256 = re.compile(r"[0-9a-f]{64}")


def dependency_files(core_root: Path) -> tuple[str, ...]:
    # PDF parsing reaches shared text, footnote, and reference-reader helpers.
    # Hashing the small parse source/config tree avoids an incomplete manual list.
    parse_root = core_root / "parse"
    parse_dependencies = {
        path.relative_to(core_root).as_posix()
        for path in parse_root.rglob("*")
        if path.suffix.lower() in {".py", ".json"}
    }
    return tuple(sorted(parse_dependencies.union(_EXTRA_DEPENDENCY_FILES)))


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_manifest(core_root: Path) -> dict:
    """Describe the extraction code and libraries that are about to be frozen."""
    libraries = {}
    for key, name in _LIBRARIES.items():
        distribution = importlib.metadata.distribution(name)
        # RECORD lists the wheel's file hashes: a rebuilt binary of the same
        # version is different extraction code.
        record = distribution.read_text("RECORD")
        if not record:
            raise RuntimeError(
                f"{name} has no RECORD file list: reinstall it from a wheel before building"
            )
        libraries[key] = {
            "version": distribution.version,
            "record_sha256": hashlib.sha256(record.encode("utf-8")).hexdigest(),
        }
    return {
        "format": _MANIFEST_FORMAT,
        "files": {
            relative: file_digest(core_root / relative)
            for relative in dependency_files(core_root)
        },
        "libraries": libraries,
    }


def read_manifest(path: Path) -> dict:
    """Return a complete manifest of the current format, or raise ``ValueError``."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        files, libraries = value["files"], value["libraries"]
        valid = (
            value["format"] == _MANIFEST_FORMAT
            and set(_EXTRA_DEPENDENCY_FILES) <= set(files)
            and any(name.startswith("parse/") and name.endswith(".py") for name in files)
            and all(_SHA256.fullmatch(digest) for digest in files.values())
            and set(libraries) == set(_LIBRARIES)
            and all(
                isinstance(item["version"], str) and item["version"]
                and _SHA256.fullmatch(item["record_sha256"])
                for item in libraries.values()
            )
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"PDF extraction manifest is unreadable ({type(exc).__name__})") from exc
    if not valid:
        raise ValueError("PDF extraction manifest is incomplete or of another format")
    return value
