# core/infra/db/dispatch/primitives.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Scalar validators shared by the dispatch-ledger modules."""

from __future__ import annotations

import re


_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def require_input_generation(value: object) -> None:
    if not isinstance(value, str) or (value and _HASH_RE.fullmatch(value) is None):
        raise ValueError("input generation must be empty or a SHA-256 digest")


def require_hash(name: str, value: object) -> None:
    if not isinstance(value, str) or _HASH_RE.fullmatch(value) is None:
        raise ValueError(f"{name} must be a SHA-256 hex digest")


def require_positive_int(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")


def require_nonnegative_int(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")


def require_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be non-empty trimmed text")


def require_document_text(name: str, value: object) -> None:
    """Validate exact source content without normalizing its frozen bytes."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must contain non-whitespace text")
