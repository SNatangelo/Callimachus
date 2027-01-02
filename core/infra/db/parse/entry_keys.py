#!/usr/bin/env python3
# core/infra/db/parse/entry_keys.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The closed key contract of stored Parse claims and references.

The run database keeps claims and references in fixed columns and rebuilds
them from fixed key lists; a key outside those lists used to vanish without
an error, so a later reader found ``None`` and its rule never fired (the
classifier's ``source_type_evidence`` reached Resolve this way).  Every key a
Parse entry may carry is named here: kept by the store, rebuilt on read from
the bibliographic parse, or read only inside Parse and deliberately not
kept.  Any other key is refused.
"""

from __future__ import annotations

from typing import Any, Mapping

# Kept in reference_entries and its typed tables.
REFERENCE_STORED_KEYS = frozenset({
    "id", "ref_id", "ref_number", "raw_entry", "title", "doi", "pmid", "isbn",
    "url", "year", "ay_surname", "ay_year", "ay_suffix", "source_type",
    "source_kind", "indexability", "source_type_confidence",
    "source_type_evidence", "bibliographic_parse", "cited_coordinates",
})

# Rebuilt on read from the stored bibliographic parse; a value it does not
# carry would not come back.
REFERENCE_PROJECTED_KEYS = (
    "authors", "first_author", "journal", "booktitle", "volume", "issue",
    "pages", "publisher", "place", "editors",
)

# Read only inside Parse (matching, coverage, the parse debug view); no
# reader after Parse needs them.  ``further_reading`` reaches the coverage
# tables, not the reference row.
REFERENCE_PARSE_ONLY_KEYS = frozenset({
    "issn", "fulltext_status", "provided_source", "accessed_at", "manuscript_id",
    "provenance", "url_discovered_via", "title_source", "split_from_ref_number",
    "citation_text_mismatch", "linked_target", "ay_aliases", "further_reading",
})

# Kept in claims and claim_marker_members.
CLAIM_STORED_KEYS = frozenset({
    "id", "claim_id", "sentence", "context_window", "marker_raw", "claim_scope",
    "parser_sentence_index", "marker_group_index", "marker_group_count",
    "marker_start", "marker_end", "marker_display", "marker_numbers", "claim_order",
    "structural_provenance",
})

# Read only inside Parse; no reader after Parse needs them.
CLAIM_PARSE_ONLY_KEYS = frozenset({
    "section", "is_multisource", "char_start", "char_end", "manuscript_id",
})


def _refuse_unknown(kind: str, entry: Mapping[str, Any], known: frozenset[str]) -> None:
    if not isinstance(entry, Mapping):
        raise ValueError(f"Parse {kind} must be an object")
    unknown = sorted(str(key) for key in entry if key not in known)
    if unknown:
        raise ValueError(f"Parse {kind} has keys the run database does not store: {unknown}")


def validate_claim_keys(claim: Mapping[str, Any]) -> None:
    _refuse_unknown("claim", claim, CLAIM_STORED_KEYS | CLAIM_PARSE_ONLY_KEYS)


def validate_reference_keys(ref: Mapping[str, Any]) -> None:
    """Refuse a key the store would drop, and a projection it would not rebuild."""
    _refuse_unknown(
        "reference", ref,
        REFERENCE_STORED_KEYS | frozenset(REFERENCE_PROJECTED_KEYS) | REFERENCE_PARSE_ONLY_KEYS,
    )
    record = ref.get("bibliographic_parse")
    fields = record.get("fields") if isinstance(record, Mapping) else None
    for name in REFERENCE_PROJECTED_KEYS:
        if ref.get(name) is None:
            continue
        field = fields.get(name) if isinstance(fields, Mapping) else None
        if not isinstance(field, Mapping) or field.get("value") != ref[name]:
            raise ValueError(
                f"reference {name} is not the bibliographic parse value the store rebuilds it from"
            )
