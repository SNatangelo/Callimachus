#!/usr/bin/env python3
# core/infra/db/resolve_attempt_metadata_readers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Readers for metadata-match and link-context attempt rows."""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from .resolve_attempt_fields import (
    GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD,
    JsonDict,
    METADATA_COORDINATE_COMPARISONS_FIELD,
    PUBLISHER_NATIVE_URI_PROOF_FIELD,
    REGISTERED_COORDINATE_CERTIFICATE_FIELD,
    TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD,
)
from .resolve_attempt_metadata_validation import (
    _is_minimal_metadata_match,
    _validate_metadata_match,
)


def _dense(rows: list[sqlite3.Row], key: str, label: str) -> None:
    if [row[key] for row in rows] != list(range(len(rows))):
        raise RuntimeError(f"typed resolve attempt {label} order is sparse")


def _boolean(value: Any, label: str) -> bool:
    if type(value) is not int or value not in (0, 1):
        raise RuntimeError(f"typed resolve attempt {label} boolean is invalid")
    return bool(value)


def _read_metadata(conn: sqlite3.Connection, ref_id: str, order: int) -> JsonDict:
    row = conn.execute(
        "SELECT * FROM resolve_attempt_metadata_matches WHERE ref_id=? AND attempt_order=?",
        (ref_id, order),
    ).fetchone()
    if row is None:
        raise RuntimeError("typed resolve attempt metadata is missing")
    scalar_fields = (
        "score", "title_overlap", "author_match", "cited_first_author",
        "matched_first_author", "year_match", "matched_year", "venue_overlap",
        "matched_venue", "year_mismatch_plausible", "ordinal_conflict",
        "author_conflict", "year_conflict", "venue_conflict", "metadata_conflict",
    )
    out: JsonDict = {}
    bool_fields = {
        "author_match", "year_match", "year_mismatch_plausible", "ordinal_conflict",
        "author_conflict", "year_conflict", "venue_conflict", "metadata_conflict",
    }
    for name in scalar_fields:
        present = _boolean(row[f"{name}_present"], f"metadata {name} presence")
        if present:
            value = row[name]
            if name == "year_match" and value is None:
                pass  # present NULL records an uncompared year
            elif name in bool_fields:
                value = _boolean(value, f"metadata {name}")
            out[name] = value
        elif row[name] is not None:
            raise RuntimeError("typed resolve attempt metadata has an absent value")
    proof_json = row["publisher_native_uri_proof_json"]
    if proof_json is not None:
        try:
            out[PUBLISHER_NATIVE_URI_PROOF_FIELD] = json.loads(proof_json)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("typed resolve attempt publisher native URI proof is malformed") from exc
    registered_coordinate_certificate_json = row["registered_coordinate_certificate_json"]
    if registered_coordinate_certificate_json is not None:
        try:
            out[REGISTERED_COORDINATE_CERTIFICATE_FIELD] = json.loads(
                registered_coordinate_certificate_json,
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                "typed resolve attempt registered coordinate certificate is malformed"
            ) from exc
    generic_certificate_json = row["generic_article_locator_certificate_json"]
    if generic_certificate_json is not None:
        try:
            out[GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD] = json.loads(
                generic_certificate_json,
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                "typed resolve attempt generic article locator certificate is malformed"
            ) from exc
    venue_composition_json = row["titleless_native_venue_composition_json"]
    if venue_composition_json is not None:
        try:
            out[TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD] = json.loads(
                venue_composition_json,
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                "typed resolve attempt generic locator venue companion is malformed"
            ) from exc
    for kind, key in (("cited", "cited_ordinals"), ("matched", "matched_ordinals")):
        children = list(conn.execute(
            "SELECT ordinal_order,ordinal_value FROM resolve_attempt_metadata_ordinals "
            "WHERE ref_id=? AND attempt_order=? AND ordinal_kind=? ORDER BY ordinal_order",
            (ref_id, order, kind),
        ))
        _dense(children, "ordinal_order", f"metadata {kind} ordinals")
        present = _boolean(row[f"{key}_present"], f"metadata {key} presence")
        if len(children) != row[f"{key}_count"] or (not present and children):
            raise RuntimeError("typed resolve attempt metadata ordinal count is inconsistent")
        if present:
            out[key] = [child["ordinal_value"] for child in children]
    conflicts = list(conn.execute(
        "SELECT conflict_order,conflict FROM resolve_attempt_metadata_hard_conflicts "
        "WHERE ref_id=? AND attempt_order=? ORDER BY conflict_order",
        (ref_id, order),
    ))
    _dense(conflicts, "conflict_order", "metadata hard conflicts")
    conflicts_present = _boolean(row["hard_conflicts_present"], "metadata conflict presence")
    if len(conflicts) != row["hard_conflicts_count"] or (not conflicts_present and conflicts):
        raise RuntimeError("typed resolve attempt metadata conflict count is inconsistent")
    if conflicts_present:
        out["hard_conflicts"] = [child["conflict"] for child in conflicts]
    comparisons = list(conn.execute(
        """
        SELECT comparison_order,coordinate_kind,cited_value,matched_value,status
        FROM resolve_attempt_metadata_coordinate_comparisons
        WHERE ref_id=? AND attempt_order=? ORDER BY comparison_order
        """,
        (ref_id, order),
    ))
    _dense(comparisons, "comparison_order", "metadata coordinate comparisons")
    comparisons_present = _boolean(
        row["coordinate_comparisons_present"],
        "metadata coordinate comparison presence",
    )
    if len(comparisons) != row["coordinate_comparisons_count"] or (
        comparisons_present != bool(comparisons)
    ):
        raise RuntimeError(
            "typed resolve attempt metadata coordinate comparison count is inconsistent"
        )
    if comparisons_present:
        out[METADATA_COORDINATE_COMPARISONS_FIELD] = [
            {
                "kind": child["coordinate_kind"],
                "cited_value": child["cited_value"],
                "matched_value": child["matched_value"],
                "status": child["status"],
            }
            for child in comparisons
        ]
    expected_kind = "minimal" if _is_minimal_metadata_match(set(out)) else "ordinary"
    try:
        _validate_metadata_match(out)
    except ValueError as exc:
        raise RuntimeError("typed resolve attempt metadata is inconsistent") from exc
    if row["metadata_kind"] != expected_kind:
        raise RuntimeError("typed resolve attempt metadata kind is inconsistent")
    return out


def _read_link_context(
    conn: sqlite3.Connection,
    ref_id: str,
    order: int,
    link_order: int,
) -> JsonDict:
    row = conn.execute(
        "SELECT * FROM resolve_attempt_link_contexts WHERE ref_id=? AND attempt_order=? AND link_order=?",
        (ref_id, order, link_order),
    ).fetchone()
    if row is None:
        raise RuntimeError("typed resolve attempt link context is missing")
    out: JsonDict = {}
    for name in (
        "title",
        "provider",
        "provider_record_id",
        "first_author",
        "canonical_url",
        "landing_page_url",
        "expected_document_title",
        "official_document_relation",
    ):
        if _boolean(row[f"{name}_present"], f"link context {name} presence"):
            out[name] = row[name]
        elif row[name] is not None:
            raise RuntimeError("typed resolve attempt link context has an absent value")
    year_kind = row["year_kind"]
    if year_kind == "null":
        out["year"] = None
    elif year_kind == "integer":
        out["year"] = row["year_integer"]
    elif year_kind == "text":
        out["year"] = row["year_text"]
    elif year_kind != "absent":
        raise RuntimeError("typed resolve attempt link context year is invalid")
    confidence_kind = row["source_confidence_kind"]
    if confidence_kind == "null":
        out["source_confidence"] = None
    elif confidence_kind == "integer":
        out["source_confidence"] = row["source_confidence_integer"]
    elif confidence_kind == "real":
        out["source_confidence"] = row["source_confidence_real"]
    elif confidence_kind != "absent":
        raise RuntimeError("typed resolve attempt link context confidence is invalid")
    if _boolean(row["canonical_host_present"], "link context canonical host presence"):
        out["canonical_host"] = _boolean(row["canonical_host"], "link context canonical host")
    elif row["canonical_host"] is not None:
        raise RuntimeError("typed resolve attempt link context has absent canonical host")
    if _boolean(row["official_present"], "link context official presence"):
        out["official"] = _boolean(row["official"], "link context official")
    elif row["official"] is not None:
        raise RuntimeError("typed resolve attempt link context has an absent official flag")
    authors = list(conn.execute(
        "SELECT author_order,author FROM resolve_attempt_link_context_authors "
        "WHERE ref_id=? AND attempt_order=? AND link_order=? ORDER BY author_order",
        (ref_id, order, link_order),
    ))
    _dense(authors, "author_order", "link context authors")
    authors_present = _boolean(row["authors_present"], "link context authors presence")
    if len(authors) != row["authors_count"] or (not authors_present and authors):
        raise RuntimeError("typed resolve attempt link context author count is inconsistent")
    if authors_present:
        out["authors"] = [child["author"] for child in authors]
    identifiers = list(conn.execute(
        "SELECT identifier_order,identifier_type,identifier_value "
        "FROM resolve_attempt_link_context_identifiers "
        "WHERE ref_id=? AND attempt_order=? AND link_order=? ORDER BY identifier_order",
        (ref_id, order, link_order),
    ))
    _dense(identifiers, "identifier_order", "link context identifiers")
    identifiers_present = _boolean(row["identifiers_present"], "link context identifiers presence")
    if len(identifiers) != row["identifiers_count"] or (not identifiers_present and identifiers):
        raise RuntimeError("typed resolve attempt link context identifier count is inconsistent")
    if identifiers_present:
        out["identifiers"] = {
            child["identifier_type"]: child["identifier_value"] for child in identifiers
        }
        if len(out["identifiers"]) != len(identifiers):
            raise RuntimeError("typed resolve attempt link context identifiers are duplicated")
    return out
