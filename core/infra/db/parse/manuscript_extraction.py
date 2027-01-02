#!/usr/bin/env python3
# core/infra/db/parse/manuscript_extraction.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""How the manuscript was read: format, citation mode, parser, OCR, PDF flags.

Parse records these facts beside the manuscript text so the report can show
the parser and citation mode of the run, a machine-OCR'd input and a suspect
PDF text layer, instead of the placeholders a DB-only projection used to give.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Mapping

from core.infra.db.fetch_traces import SOURCE_FLAGS
from core.parse import reference_list_notices
from core.parse.extractors.pdf_layout import PREHEADING_BLOCK_RELOCATED

JsonDict = dict[str, Any]

EXTRACTION_KEYS = frozenset({"format", "citation_mode", "parser_version", "ocr", "ocr_method"})
# A manuscript PDF carries Fetch's text-quality flags and the flag Parse's
# layout pass adds when it moves a pre-heading bibliography block
# (core/parse/extractors/pdf_layout.py PREHEADING_BLOCK_RELOCATED).
MANUSCRIPT_PDF_FLAGS = frozenset(SOURCE_FLAGS) | {PREHEADING_BLOCK_RELOCATED}
# A place where Parse read a raised number after a bare "10" as a power although it may
# be a citation (core/parse/power_or_citation.py): kept as one entry of the flag list.
_POSSIBLE_CITATION = "possible_citation_after_ten: "
# A numbered reference list that was not read or not matched
# (core/parse/reference_list_notices.py), as JSON: one more entry of the same list.
_LIST_NOTICE = "reference_list_notice: "
# A raised number that Parse did not read as a citation because the document cites
# with brackets (core/parse/citation_schemes/_one_style.py), one entry each.
_RAISED_NOT_READ = "raised_number_not_read: "


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"manuscript {name} must be non-empty text")
    return value


def replace_manuscript_extraction(
    conn: sqlite3.Connection,
    extraction: Mapping[str, Any] | None,
    extract: Mapping[str, Any] | None,
) -> None:
    """Store the manuscript extraction facts; None stores none."""
    conn.execute("DELETE FROM manuscript_extraction")
    if extraction is None:
        return
    if not isinstance(extraction, Mapping) or set(extraction) != EXTRACTION_KEYS:
        raise ValueError("manuscript extraction must carry exactly its declared fields")
    ocr = extraction["ocr"]
    if type(ocr) is not bool:
        raise ValueError("manuscript ocr must be a boolean")
    ocr_method = extraction["ocr_method"]
    if ocr:
        ocr_method = _text(ocr_method, "ocr_method")
    elif ocr_method is not None:
        raise ValueError("manuscript ocr_method requires an OCR'd manuscript")
    extract = extract or {}
    if not isinstance(extract, Mapping):
        raise ValueError("parse extract is invalid")
    flags = extract.get("pdf_structure_flags") or []
    if (
        type(flags) is not list
        or any(not isinstance(flag, str) or flag not in MANUSCRIPT_PDF_FLAGS for flag in flags)
        or len(set(flags)) != len(flags)
    ):
        raise ValueError("manuscript pdf_structure_flags are not known extraction flags")
    places = extract.get("possible_citations") or []
    if type(places) is not list:
        raise ValueError("manuscript possible_citations must be a list")
    unread = extract.get("raised_not_read") or []
    if type(unread) is not list:
        raise ValueError("manuscript raised_not_read must be a list")
    entries = flags + [
        _RAISED_NOT_READ + _text(place, "raised number") for place in unread] + [
        _POSSIBLE_CITATION + _text(place, "possible citation") for place in places] + [
        _LIST_NOTICE + json.dumps(notice, ensure_ascii=False, sort_keys=True)
        for notice in reference_list_notices.checked(
            extract.get(reference_list_notices.KEY) or [])]
    conn.execute(
        "INSERT INTO manuscript_extraction("
        "singleton,format,citation_mode,parser_version,ocr,ocr_method,pdf_structure_flags_json"
        ") VALUES(1,?,?,?,?,?,?)",
        (
            _text(extraction["format"], "format"),
            _text(extraction["citation_mode"], "citation_mode"),
            _text(extraction["parser_version"], "parser_version"),
            int(ocr),
            ocr_method,
            json.dumps(entries),
        ),
    )


def read_manuscript_extraction(conn: sqlite3.Connection) -> JsonDict | None:
    row = conn.execute("SELECT * FROM manuscript_extraction WHERE singleton=1").fetchone()
    if row is None:
        return None
    entries = json.loads(row["pdf_structure_flags_json"])
    if any(type(entry) is not str for entry in entries):
        raise RuntimeError("stored manuscript extraction flags are invalid")
    places = [entry[len(_POSSIBLE_CITATION):] for entry in entries
              if entry.startswith(_POSSIBLE_CITATION)]
    try:
        notices = reference_list_notices.checked([
            json.loads(entry[len(_LIST_NOTICE):]) for entry in entries
            if entry.startswith(_LIST_NOTICE)])
    except ValueError as error:
        raise RuntimeError("stored reference list notices are invalid") from error
    flags = [entry for entry in entries
             if not entry.startswith((_POSSIBLE_CITATION, _LIST_NOTICE, _RAISED_NOT_READ))]
    unread = [entry[len(_RAISED_NOT_READ):] for entry in entries
              if entry.startswith(_RAISED_NOT_READ)]
    if any(flag not in MANUSCRIPT_PDF_FLAGS for flag in flags):
        raise RuntimeError("stored manuscript extraction flags are invalid")
    return {
        "format": row["format"],
        "citation_mode": row["citation_mode"],
        "parser_version": row["parser_version"],
        "ocr": bool(row["ocr"]),
        "ocr_method": row["ocr_method"],
        "pdf_structure_flags": flags,
        "possible_citations": places,
        reference_list_notices.KEY: notices,
        **({"raised_not_read": unread} if unread else {}),
    }
