#!/usr/bin/env python3
# core/infra/db/value_contracts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Scalar and JSON value contracts shared by DB storage boundaries."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,255}$")

def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = unicodedata.normalize("NFC", str(value))
    if "\x00" in text:
        text = text.replace("\x00", "\uFFFD")
    return text

def _nullable_nonnegative_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer or null")
    return value

def _nullable_positive_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be a positive integer or null")
    return value

def _sanitize_json_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, list):
        return [_sanitize_json_value(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_json_value(item) for item in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            out[_clean_text(key) or ""] = _sanitize_json_value(item)
        return out
    return _clean_text(value)

def _validate_identifier(kind: str, value: str) -> str:
    cleaned = _clean_text(value) or ""
    if not _IDENT_RE.fullmatch(cleaned):
        raise ValueError(f"invalid {kind}: {value!r}")
    return cleaned


def _require_dense_ordinals(rows: list[Any], key: str, label: str) -> None:
    if [int(row[key]) for row in rows] != list(range(len(rows))):
        raise RuntimeError(f"{label} ordinals are not contiguous")


def _validate_library_checked_at(value: Any, name: str) -> str:
    """Return a Library reuse instant that is a timezone-aware ISO-8601 timestamp.

    The report prints its UTC date, so a missing, unparseable or naive instant
    is a defect at the reuse boundary and is refused rather than invented.
    """
    from datetime import datetime

    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be an ISO-8601 timestamp for a Library-reused record")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{name} is not an ISO-8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{name} must carry a timezone offset: {value!r}")
    return value.strip()
