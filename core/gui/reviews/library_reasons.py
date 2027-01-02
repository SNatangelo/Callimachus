# core/gui/reviews/library_reasons.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Localized reason and method text for the Library review dialog (no Qt)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def library_reason_text(
    text: Mapping[str, str], reason_code: Any, reason_params: Any = None
) -> str:
    """Return a localized reason without exposing backend diagnostics or codes."""
    fallback = text["library_reason_generic"]
    code = str(reason_code or "")
    template = text.get(f"library_reason_{code}")
    if not template:
        return fallback
    if code == "title_conflict":
        params = reason_params if isinstance(reason_params, Mapping) else {}
        return template.format(
            metadata_title=str(params.get("metadata_title") or ""),
            layout_title=str(params.get("layout_title") or ""),
        )
    return template


def library_recovery_reason_text(text: Mapping[str, str], source: Any, fallback: str) -> str:
    """Translate why a Library could not be used, moved or deleted, from its stable code.

    ``source`` is a store status or the reported error; an unknown reason keeps ``fallback``.
    """
    if isinstance(source, Mapping):
        code, params = source.get("reason_code"), source.get("reason_params")
    else:
        code = getattr(source, "reason_code", None)
        params = getattr(source, "reason_params", None)
    template = text.get(f"library_recovery_reason_{code}") if code else None
    if not template:
        return fallback
    return template.format(**(params if isinstance(params, Mapping) else {}))


def _row_reason_text(text: Mapping[str, str], row: Mapping[str, Any]) -> str:
    if not row.get("reason_code") and row.get("reason") in (None, ""):
        return ""
    return library_reason_text(text, row.get("reason_code"), row.get("reason_params"))


def _row_key(row: Mapping[str, Any]) -> tuple[str, str]:
    return (
        str(row.get("_session_id") or ""),
        str(row.get("_file_id") or row.get("sha256") or ""),
    )


def _method_label(method: str, text: Mapping[str, str]) -> str:
    if not method:
        return text["library_method_unavailable"]
    labels = {
        "pymupdf": "library_method_pdf_text",
        "fallback_stdlib": "library_method_basic_text",
        "pdf_metadata_normalized_layout": "library_method_metadata_layout",
        "pdf_layout_prominent_lines": "library_method_layout_title",
        "pdf_metadata": "library_method_pdf_title",
        "front_matter_identifier": "library_method_front_matter",
        "title_author_year": "library_method_title_author_year",
        "doi": "library_method_doi",
        "pmid": "library_method_pmid",
        "conflicting_pdf_title_evidence": "library_method_conflicting_pdf_title_evidence",
    }
    found = [
        text[label] for code, label in labels.items()
        if code in method
    ]
    if method.startswith("ocr:") or "ocr:" in method:
        found.append(text["library_method_ocr"])
    if found:
        return " · ".join(dict.fromkeys(found))
    return text["library_method_local"]
