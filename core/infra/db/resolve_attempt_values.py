#!/usr/bin/env python3
# core/infra/db/resolve_attempt_values.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared scalar and collection normalisers for Resolve attempt validation."""

from __future__ import annotations

import math
from typing import Any
from .resolve_attempt_fields import (
    JsonDict,
)


def _text(value: Any, label: str, *, nullable: bool = False, nonempty: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if type(value) is not str or "\0" in value or (nonempty and not value.strip()):
        suffix = " or null" if nullable else ""
        raise ValueError(f"resolve attempt {label} must be text{suffix}")
    return value


def _finite_number(value: Any, label: str, *, nullable: bool) -> int | float | None:
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"resolve attempt {label} must be a finite number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"resolve attempt {label} must be a finite number")
    return value


def _text_list(value: Any, label: str) -> list[str]:
    if type(value) is not list:
        raise ValueError(f"resolve attempt {label} must be a list")
    for item in value:
        _text(item, f"{label} item", nonempty=True)
    return list(value)


def _provider_title_aliases(value: Any) -> list[JsonDict]:
    if type(value) is not list:
        raise ValueError("resolve attempt matched_title_aliases must be a list")
    from core.resolve.evidence.title_records import normalize_title_aliases

    aliases = normalize_title_aliases(value)
    if aliases != value:
        raise ValueError("resolve attempt matched_title_aliases are not canonical")
    return aliases


def _identifier_map(value: Any, label: str) -> JsonDict:
    if type(value) is not dict:
        raise ValueError(f"resolve attempt {label} must be an object")
    out: JsonDict = {}
    for key, item in value.items():
        _text(key, f"{label} key", nonempty=True)
        _text(item, f"{label} value", nonempty=True)
        out[key] = item
    return out


def _fraction(value: Any, label: str, *, nullable: bool = True) -> float | None:
    if value is None and nullable:
        return None
    if type(value) is not float or not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError(f"resolve attempt {label} must be a finite float in [0,1]")
    return value
