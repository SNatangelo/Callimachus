#!/usr/bin/env python3
# core/infra/db/resolve_title_alias_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed persistence for selected-result title aliases and binding IDs."""

from __future__ import annotations

import sqlite3
from typing import Any, Mapping


def normalize_identifier_rows(value: Any) -> list[tuple[str, str]]:
    """Validate the resolver's ordered identifier mapping for alias replay."""
    if value is None:
        return []
    if not isinstance(value, dict):
        raise ValueError("title alias binding identifiers must be an object")
    rows: list[tuple[str, str]] = []
    for scheme, identifier_value in value.items():
        if (
            not isinstance(scheme, str) or not scheme or scheme.strip() != scheme
            or scheme.casefold() != scheme or "\x00" in scheme
            or not isinstance(identifier_value, str) or not identifier_value
            or identifier_value.strip() != identifier_value or "\x00" in identifier_value
        ):
            raise ValueError("title alias binding identifier is malformed")
        rows.append((scheme, identifier_value))
    return rows


def prepare_title_alias_binding(
    result: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """Validate a complete selected-result alias set before any storage write."""
    if not isinstance(result, Mapping):
        raise ValueError("resolution result must be an object")
    if result.get("matched_title_aliases") is None:
        return [], []
    from core.resolve.evidence.title_records import selected_title_aliases

    aliases = selected_title_aliases({}, dict(result))
    if not aliases:
        return [], []
    identifier_rows = normalize_identifier_rows(result.get("identifiers"))
    return aliases, identifier_rows


def validate_title_alias_binding(
    result: Mapping[str, Any],
    aliases: list[dict[str, Any]],
    identifiers: Mapping[str, str],
) -> None:
    """Replay selected identifier and native-record validation for stored rows."""
    from core.resolve.evidence.title_records import (
        resolution_title_alias_context,
        validate_title_aliases,
    )

    context = dict(result)
    context["matched_title_aliases"] = aliases
    context["identifiers"] = dict(identifiers)
    selected_identifier, provider_record_ids = resolution_title_alias_context(
        {}, context,
    )
    validated = validate_title_aliases(
        aliases, selected_identifier, provider_record_ids=provider_record_ids,
    )
    if validated != aliases:
        raise ValueError("stored title aliases are not in canonical order or shape")


def replace_resolve_title_alias_binding(
    conn: sqlite3.Connection,
    ref_id: str,
    aliases: list[dict[str, Any]],
    identifier_rows: list[tuple[str, str]],
) -> None:
    """Atomically replace ordered alias rows and their admitted ID context."""
    conn.execute("DELETE FROM resolve_title_aliases WHERE ref_id=?", (ref_id,))
    conn.execute("DELETE FROM resolve_result_identifiers WHERE ref_id=?", (ref_id,))
    for ordinal, alias in enumerate(aliases):
        identifier = alias["identifier"]
        conn.execute(
            """INSERT INTO resolve_title_aliases(
                 ref_id,ordinal,title,provider,provider_record_id,
                 identifier_scheme,identifier_value,source_field
               ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                ref_id, ordinal, alias["title"], alias["provider"],
                alias["provider_record_id"], identifier["scheme"],
                identifier["value"], alias["source_field"],
            ),
        )
    for ordinal, (scheme, value) in enumerate(identifier_rows):
        conn.execute(
            "INSERT INTO resolve_result_identifiers(ref_id,ordinal,scheme,value) VALUES(?,?,?,?)",
            (ref_id, ordinal, scheme, value),
        )


def read_resolve_title_alias_binding(
    conn: sqlite3.Connection,
    ref_id: str,
    result: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Read, order-check, and revalidate a persisted alias set as a whole."""
    alias_rows = list(conn.execute(
        """SELECT ordinal,title,provider,provider_record_id,
                  identifier_scheme,identifier_value,source_field
           FROM resolve_title_aliases WHERE ref_id=? ORDER BY ordinal""",
        (ref_id,),
    ))
    identifier_rows = list(conn.execute(
        "SELECT ordinal,scheme,value FROM resolve_result_identifiers WHERE ref_id=? ORDER BY ordinal",
        (ref_id,),
    ))
    if [row["ordinal"] for row in alias_rows] != list(range(len(alias_rows))):
        raise ValueError("stored title alias order is sparse")
    if [row["ordinal"] for row in identifier_rows] != list(range(len(identifier_rows))):
        raise ValueError("stored title alias binding identifier order is sparse")
    identifiers: dict[str, str] = {}
    for row in identifier_rows:
        scheme, value = row["scheme"], row["value"]
        if (
            not isinstance(scheme, str) or not scheme or scheme.strip() != scheme
            or scheme.casefold() != scheme or "\x00" in scheme
            or not isinstance(value, str) or not value or value.strip() != value
            or "\x00" in value or scheme in identifiers
        ):
            raise ValueError("stored title alias binding identifier is malformed")
        identifiers[scheme] = value
    aliases = [
        {
            "title": row["title"],
            "provider": row["provider"],
            "provider_record_id": row["provider_record_id"],
            "identifier": {
                "scheme": row["identifier_scheme"],
                "value": row["identifier_value"],
            },
            "source_field": row["source_field"],
        }
        for row in alias_rows
    ]
    if not aliases:
        if identifier_rows:
            raise ValueError("stored title alias binding has identifiers without aliases")
        return None
    validate_title_alias_binding(result, aliases, identifiers)
    return {"matched_title_aliases": aliases, "identifiers": identifiers}
