# tests/_parse_fixtures.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Hand-built Parse entries reduced to what the run database keeps.

The store refuses a reference or claim key it would not keep, and a projected
reference field (authors, journal...) that is not the bibliographic-parse value
it rebuilds that field from. Parse never produces either; a test that builds
its entries by hand (venue, edition, a flat author list without a parse record)
passes them through these helpers, which drop exactly what the store used to
drop in silence, so what the test reads back is unchanged.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from core.infra.db.parse.entry_keys import (
    CLAIM_PARSE_ONLY_KEYS,
    CLAIM_STORED_KEYS,
    REFERENCE_PARSE_ONLY_KEYS,
    REFERENCE_PROJECTED_KEYS,
    REFERENCE_STORED_KEYS,
)

_REFERENCE_KEYS = (
    REFERENCE_STORED_KEYS | frozenset(REFERENCE_PROJECTED_KEYS) | REFERENCE_PARSE_ONLY_KEYS
)
_CLAIM_KEYS = CLAIM_STORED_KEYS | CLAIM_PARSE_ONLY_KEYS


def _stored_reference(ref: Mapping[str, Any]) -> dict[str, Any]:
    out = {key: value for key, value in ref.items() if key in _REFERENCE_KEYS}
    record = out.get("bibliographic_parse")
    fields = record.get("fields") if isinstance(record, Mapping) else None
    for name in REFERENCE_PROJECTED_KEYS:
        field = fields.get(name) if isinstance(fields, Mapping) else None
        if out.get(name) is not None and (
            not isinstance(field, Mapping) or field.get("value") != out[name]
        ):
            del out[name]
    return out


def stored_references(refs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [_stored_reference(ref) for ref in refs]


def stored_claims(claims: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{key: value for key, value in claim.items() if key in _CLAIM_KEYS} for claim in claims]
