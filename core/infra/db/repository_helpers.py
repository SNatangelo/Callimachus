#!/usr/bin/env python3
# core/infra/db/repository_helpers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""Module-level helpers shared by RunRepository and its phase store modules (moved from repository.py)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from core.infra.db.value_contracts import _clean_text, _validate_identifier

JsonDict = dict[str, Any]


_SETTING_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_resolved_identifier(value: Any) -> JsonDict | None:
    """Validate the single resolver-confirmed identifier for Fetch rehydration."""
    if value is None:
        return None
    if (
        type(value) is not dict
        or not {"type", "value"} <= set(value)
        or set(value) - {"type", "value", "validated_via"}
    ):
        raise ValueError("resolved_identifier must contain only type, value, and optional validated_via")
    identifier_type = value["type"]
    identifier_value = value["value"]
    if (
        type(identifier_type) is not str
        or type(identifier_value) is not str
        or not identifier_type.strip()
        or not identifier_value.strip()
        or "\x00" in identifier_type
        or "\x00" in identifier_value
    ):
        raise ValueError("resolved_identifier.type and resolved_identifier.value must be nonempty text")
    validated_via = value.get("validated_via")
    if validated_via is not None and (
        type(validated_via) is not str or not validated_via.strip() or "\x00" in validated_via
    ):
        raise ValueError("resolved_identifier.validated_via must be nonempty text when present")
    return {
        "type": identifier_type,
        "value": identifier_value,
        **({"validated_via": validated_via} if validated_via is not None else {}),
    }


def _validate_setting_key(key: str) -> str:
    cleaned = _clean_text(key) or ""
    if not _SETTING_KEY_RE.fullmatch(cleaned):
        raise ValueError(f"invalid run setting key: {key!r}")
    return cleaned


def _validated_ref_ids(ref_ids: list[str]) -> list[str]:
    if type(ref_ids) is not list:
        raise ValueError("reference ids must be a list")
    if any(type(ref_id) is not str for ref_id in ref_ids):
        raise ValueError("reference ids must be strings")
    normalized = [_validate_identifier("ref_id", ref_id) for ref_id in ref_ids]
    if len(set(normalized)) != len(normalized):
        raise ValueError("reference ids must be unique")
    return normalized


def _identifier_batches(values: list[str], *, size: int = 500):
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _heartbeat_age(timestamp: str) -> float:
    """Seconds by this computer's clock; negative when the other clock is ahead."""
    heartbeat = datetime.fromisoformat(timestamp)
    return (datetime.now(timezone.utc) - heartbeat).total_seconds()


def _is_stale(timestamp: str, stale_after_seconds: int) -> bool:
    return _heartbeat_age(timestamp) > stale_after_seconds


def _tier_rank_sql(column: str) -> str:
    return (
        f"CASE {column} "
        "WHEN 'fulltext' THEN 3 "
        "WHEN 'abstract' THEN 2 "
        "WHEN 'web' THEN 1 "
        "ELSE 0 END"
    )
