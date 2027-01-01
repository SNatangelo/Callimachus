#!/usr/bin/env python3
# core/infra/db/row_projection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Stable dictionaries projected from persisted DB records."""

from __future__ import annotations

import copy

from .models import CitationRecord, ClaimRecord, JsonDict, ReferenceRecord

def _claim_dict(row: ClaimRecord, marker_numbers: list[object]) -> JsonDict:
    out: JsonDict = {
        "id": row.claim_id,
        "claim_id": row.claim_id,
        "sentence": row.sentence,
        "context_window": row.context_window,
        "marker_raw": row.marker_raw,
        "claim_scope": row.claim_scope,
        "parser_sentence_index": row.parser_sentence_index,
        "marker_group_index": row.marker_group_index,
        "marker_group_count": row.marker_group_count,
        "marker_start": row.marker_start,
        "marker_end": row.marker_end,
        "marker_display": row.marker_display,
        "marker_numbers": marker_numbers,
        "claim_order": row.claim_order,
    }
    if row.structural_provenance is not None:
        out["structural_provenance"] = row.structural_provenance
    return out

def _reference_dict(row: ReferenceRecord) -> JsonDict:
    out = {
        "id": row.ref_id,
        "ref_id": row.ref_id,
        "ref_number": row.ref_number,
        "raw_entry": row.raw_entry,
        "title": row.title,
        "doi": row.doi,
        "pmid": row.pmid,
        "isbn": row.isbn,
        "url": row.url,
        "year": row.year,
        "ay_surname": row.ay_surname,
        "ay_year": row.ay_year,
        "ay_suffix": row.ay_suffix,
        "source_type": row.source_type,
        "source_kind": row.source_kind,
        "indexability": row.indexability,
        "source_type_confidence": row.source_type_confidence,
    }
    if row.source_type_evidence is not None:
        out["source_type_evidence"] = list(row.source_type_evidence)
    if row.cited_coordinates:
        out["cited_coordinates"] = [dict(coordinate) for coordinate in row.cited_coordinates]
    if row.bibliographic_parse is not None:
        out["bibliographic_parse"] = copy.deepcopy(row.bibliographic_parse)
        for name in ("authors", "first_author", "journal", "booktitle", "volume", "issue", "pages", "publisher", "place", "editors"):
            field = row.bibliographic_parse["fields"].get(name)
            if field is not None:
                out[name] = copy.deepcopy(field["value"])
    return out

def _citation_dict(row: CitationRecord) -> JsonDict:
    return {
        "citation_id": row.citation_id,
        "claim_id": row.claim_id,
        "ref_id": row.ref_id,
        "ref_number": row.ref_number,
    }
