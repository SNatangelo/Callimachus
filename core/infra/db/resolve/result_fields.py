#!/usr/bin/env python3
# core/infra/db/resolve/result_fields.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The closed key contract of a stored Resolve result.

Every key a resolve payload may carry is named here together with where it
lives: a ``resolve_results`` column or one of its typed tables
(``STORED_KEYS``), the ``resolve_result_fields`` row that keeps the
resolver's own output for the report, Fetch and the Library
(``RESOLVER_FIELD_KEYS``), or a projection the store rebuilds on read
(``DERIVED_KEYS``).  Any other key is refused: a key the store does not know
was dropped in silence before, and the warning it carried (a partial title
match, an existence search that found nothing, a recovered one-edit DOI)
never reached the report.
"""

from __future__ import annotations

import json
import math
import sqlite3
from typing import Any, Mapping

from core.infra.db.value_contracts import _clean_text, _sanitize_json_value

JsonDict = dict[str, Any]

# Kept in resolve_results or its typed tables by upsert_resolve_result.
STORED_KEYS = frozenset({
    "ref_id", "status", "via", "matched_title", "abstract", "abstract_via",
    "retracted", "fulltext_exists", "oa_status", "work_type", "fulltext_links",
    "auxiliary_fulltext_links", "resolution_basis", "existence_confidence",
    "reason", "reference_status_tag", "fabrication_risk", "tag_reason",
    "evidence_profile", "attempts", "checked_at", "trace",
    "coordinate_identity_proof", "matched_title_aliases", "resolved_identifier",
    "selected_metadata_receipt", "title_discrepancy", "bibliographic_integrity",
    "venue_notice", "venue_notice_payloads", "published_edition_observation",
    "published_edition_payloads", "library_reuse",
})

# The selected record's bibliographic fields (scalar text or integer).
MATCHED_METADATA_KEYS = (
    "matched_year", "matched_venue", "matched_volume", "matched_issue",
    "matched_page", "matched_publisher", "matched_url", "matched_journal_abbrev",
    "matched_booktitle", "matched_page_start", "matched_page_end",
    "matched_article_number", "matched_website", "matched_site_name",
    "matched_access_date", "matched_language", "matched_note", "matched_edition",
    "matched_series", "matched_chapter", "matched_publisher_place", "matched_issn",
    "publication_date",
)

_TEXT_FIELDS = (
    "oa_declared_status", "book_availability", "availability_note",
    "fulltext_exists_refined_by", "title_guard",
)
_JSON_FIELDS = (
    "identifier_check", "identifiers", "oa_license_urls", "matched_authors",
    "matched_author_records",
)

# Kept in resolve_result_fields.
RESOLVER_FIELD_KEYS = frozenset({
    "title_overlap", "title_flag", "existence_corroboration",
    "identifier_error_recovered", *_TEXT_FIELDS, *_JSON_FIELDS,
    *MATCHED_METADATA_KEYS,
})

# Projections rebuilt on read, never stored on their own: the reference
# number comes from the reference, identity and retraction from the typed
# trace, the evidence payload from the top-level fields it repeats, and the
# trace sections and Library check time from the trace and checked_at.
DERIVED_KEYS = frozenset({
    "ref_number", "identity", "identity_state", "retraction", "evidence_payload",
    "fulltext_availability", "resolver_attempts", "identifier_validations",
    "retraction_checks", "weak_corroboration_events", "library_checked_at",
})

# A Library-reused resolution also carries its catalog row; the Library keeps
# those fields, the run stores only the reuse marker and check time.
LIBRARY_ROW_KEYS = frozenset({
    "work_id", "match_basis", "metadata", "retraction_status",
    "retraction_checked_via",
})

# The evidence payload repeats top-level fields; the store rebuilds it.
_EVIDENCE_PAYLOAD_KEYS = frozenset({
    "fulltext_links", "auxiliary_fulltext_links", "oa_status", "fulltext_exists",
    "abstract", "matched_title", "work_type", "via", "fulltext_availability",
    "matched_title_aliases", "coordinate_identity_proof",
})

_TITLE_FLAGS = frozenset({"warn", "mismatch"})
_CORROBORATIONS = frozenset({"corroborated", "searched_not_found", "none"})


def validate_payload_keys(payload: Mapping[str, Any]) -> None:
    """Refuse a resolve payload carrying a key the store would not keep."""
    known = STORED_KEYS | RESOLVER_FIELD_KEYS | DERIVED_KEYS
    if payload.get("library_reuse") is True:
        known = known | LIBRARY_ROW_KEYS
    unknown = sorted(str(key) for key in payload if key not in known)
    if unknown:
        raise ValueError(f"resolve result has keys the run database does not store: {unknown}")
    evidence_payload = payload.get("evidence_payload")
    if evidence_payload is not None:
        if not isinstance(evidence_payload, Mapping):
            raise ValueError("evidence_payload must be an object")
        extra = sorted(str(key) for key in evidence_payload if key not in _EVIDENCE_PAYLOAD_KEYS)
        if extra:
            raise ValueError(f"evidence_payload has keys the run database does not store: {extra}")
    availability = payload.get("fulltext_availability")
    if availability is not None:
        profile = payload.get("evidence_profile")
        stored = profile.get("fulltext_availability") if isinstance(profile, Mapping) else None
        if stored != availability:
            raise ValueError("fulltext_availability must be the one the evidence profile stores")


def _text(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text or null")
    return _clean_text(value)


def _string_list(value: Any, name: str) -> list[str] | None:
    if value is None:
        return None
    if type(value) is not list or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{name} must be a list of text or null")
    return [_clean_text(item) or "" for item in value]


def _author_list(value: Any, name: str) -> list[Any] | None:
    """Names as text, or author objects as a Library-reused result carries them."""
    if value is None:
        return None
    if type(value) is not list or not all(isinstance(item, (str, dict)) for item in value):
        raise ValueError(f"{name} must be a list of names or author objects, or null")
    return [
        _clean_text(item) or "" if isinstance(item, str) else _sanitize_json_value(item)
        for item in value
    ]


def _identifier_map(value: Any) -> JsonDict | None:
    """The result's identifiers as the provider gave them: scheme -> text or number."""
    if value is None:
        return None
    if not isinstance(value, dict) or not all(
        isinstance(scheme, str) and scheme.strip() and "\x00" not in scheme
        and (type(item) is int or (isinstance(item, str) and item.strip() and "\x00" not in item))
        for scheme, item in value.items()
    ):
        raise ValueError("identifiers must map a scheme to text or a number, or be null")
    return dict(value)


def _metadata_value(value: Any, name: str) -> Any:
    """A selected-record field: a number, text, or (for ISSNs) a list of text."""
    if type(value) is int:
        return value
    if type(value) is list and name == "matched_issn":
        return _string_list(value, name)
    return _text(value, name)


def _object_list(value: Any, name: str) -> list[JsonDict] | None:
    if value is None:
        return None
    if type(value) is not list or not all(isinstance(item, dict) for item in value):
        raise ValueError(f"{name} must be a list of objects or null")
    return _sanitize_json_value(value)


def prepare_resolver_fields(payload: Mapping[str, Any]) -> JsonDict | None:
    """Validate the resolver fields of one payload; None when it has none."""
    overlap = payload.get("title_overlap")
    if overlap is not None:
        if (type(overlap) not in (int, float) or not math.isfinite(overlap)
                or not 0 <= overlap <= 1):
            raise ValueError("title_overlap must be a fraction or null")
        overlap = float(overlap)
    flag = payload.get("title_flag")
    if flag is not None and flag not in _TITLE_FLAGS:
        raise ValueError("title_flag must be warn, mismatch or null")
    corroboration = payload.get("existence_corroboration")
    if corroboration is not None and corroboration not in _CORROBORATIONS:
        raise ValueError("existence_corroboration is not a known outcome")
    recovered = payload.get("identifier_error_recovered")
    if recovered is not None and type(recovered) is not bool:
        raise ValueError("identifier_error_recovered must be a boolean or null")
    identifier_check = payload.get("identifier_check")
    if identifier_check is not None and not isinstance(identifier_check, dict):
        raise ValueError("identifier_check must be an object or null")
    identifiers = _identifier_map(payload.get("identifiers"))
    metadata: JsonDict = {}
    for key in MATCHED_METADATA_KEYS:
        value = payload.get(key)
        if value is None:
            continue
        metadata[key] = _metadata_value(value, key)
    fields: JsonDict = {
        "title_overlap": overlap,
        "title_flag": flag,
        "existence_corroboration": corroboration,
        "identifier_error_recovered": recovered,
        **{key: _text(payload.get(key), key) for key in _TEXT_FIELDS},
        "identifier_check": (
            _sanitize_json_value(identifier_check) if identifier_check is not None else None
        ),
        "identifiers": identifiers,
        "oa_license_urls": _string_list(payload.get("oa_license_urls"), "oa_license_urls"),
        "matched_authors": _author_list(payload.get("matched_authors"), "matched_authors"),
        "matched_author_records": _object_list(
            payload.get("matched_author_records"), "matched_author_records",
        ),
        "matched_metadata": metadata or None,
    }
    return fields if any(value is not None for value in fields.values()) else None


def _json(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=False, allow_nan=False)


def replace_resolver_fields(conn: sqlite3.Connection, ref_id: str, fields: JsonDict | None) -> None:
    conn.execute("DELETE FROM resolve_result_fields WHERE ref_id=?", (ref_id,))
    if fields is None:
        return
    recovered = fields["identifier_error_recovered"]
    conn.execute(
        """INSERT INTO resolve_result_fields(
             ref_id, title_overlap, title_flag, existence_corroboration,
             identifier_error_recovered, oa_declared_status, book_availability,
             availability_note, fulltext_exists_refined_by, title_guard,
             identifier_check_json, identifiers_json, oa_license_urls_json,
             matched_authors_json, matched_author_records_json, matched_metadata_json
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            ref_id, fields["title_overlap"], fields["title_flag"],
            fields["existence_corroboration"],
            None if recovered is None else int(recovered),
            *(fields[key] for key in _TEXT_FIELDS),
            *(_json(fields[key]) for key in _JSON_FIELDS),
            _json(fields["matched_metadata"]),
        ),
    )


def read_resolver_fields(conn: sqlite3.Connection, ref_id: str) -> JsonDict:
    """The stored resolver fields as payload keys; absent ones are omitted."""
    row = conn.execute(
        "SELECT * FROM resolve_result_fields WHERE ref_id=?", (ref_id,),
    ).fetchone()
    if row is None:
        return {}
    out: JsonDict = {}
    for key in ("title_overlap", "title_flag", "existence_corroboration", *_TEXT_FIELDS):
        if row[key] is not None:
            out[key] = row[key]
    if row["identifier_error_recovered"] is not None:
        out["identifier_error_recovered"] = bool(row["identifier_error_recovered"])
    for key in _JSON_FIELDS:
        if row[f"{key}_json"] is not None:
            out[key] = json.loads(row[f"{key}_json"])
    if row["matched_metadata_json"] is not None:
        metadata = json.loads(row["matched_metadata_json"])
        if not isinstance(metadata, dict) or set(metadata) - set(MATCHED_METADATA_KEYS):
            raise RuntimeError("stored matched metadata is not in its closed shape")
        out.update(metadata)
    return out
