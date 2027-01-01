# core/infra/db/user_source_audit_optional.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional fields of a user-source ingest audit item.

An unresolved supplied file is renamed so a later resume skips it; the audit
keeps its original name (``renamed_from``), or the error that prevented the
rename (``error``).  Only the scored variants carry them.  The strict item
rules belong to the audit storage, which passes them in as ``StrictAudit``.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, NamedTuple

OPTIONAL_FIELDS = ("renamed_from", "error")
OPTIONAL_VARIANTS = frozenset({"scored", "scored_signal", "tie"})


class StrictAudit(NamedTuple):
    """The storage's rules for an audit item without optional fields."""

    variant: Callable[[dict[str, Any]], str]
    fields: Mapping[str, set[str]]
    normalize: Callable[[Any], dict[str, Any]]
    text: Callable[[Any, str], str]


def audit_variant(item: dict[str, Any], strict: StrictAudit) -> str:
    try:
        return strict.variant(item)
    except ValueError:
        pass
    extras = [name for name in OPTIONAL_FIELDS if name in item]
    if len(extras) != 1:
        raise ValueError("user source audit item has invalid variant")
    variant = strict.variant({k: v for k, v in item.items() if k != extras[0]})
    if variant not in OPTIONAL_VARIANTS:
        raise ValueError("user source audit item has invalid variant")
    return variant


def normalize_item(item: Any, strict: StrictAudit) -> dict[str, Any]:
    if type(item) is not dict:
        raise ValueError("invalid user source audit item")
    extras = set(item) - strict.fields[audit_variant(item, strict)]
    normalized = strict.normalize({k: v for k, v in item.items() if k not in extras})
    for name in sorted(extras):
        normalized[name] = strict.text(item[name], name)
    return normalized


def stored_fields(variant: str, raw: dict[str, Any], strict: StrictAudit) -> set[str]:
    fields = set(strict.fields[variant])
    if variant in OPTIONAL_VARIANTS:
        fields |= {name for name in OPTIONAL_FIELDS if raw[name] is not None}
    return fields
