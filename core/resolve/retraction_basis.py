#!/usr/bin/env python3
# core/resolve/retraction_basis.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Which signal flagged a record retracted, and how bases combine across records."""

from __future__ import annotations

try:
    from .retraction_signals import (
        RETRACTION_BASIS,
        RETRACTION_BASIS_RETRACTION_WATCH,
        RETRACTION_BASIS_STRUCTURED,
        RETRACTION_BASIS_TITLE_MARKER,
    )
except ImportError:  # direct execution fallback
    from resolve.retraction_signals import (
        RETRACTION_BASIS,
        RETRACTION_BASIS_RETRACTION_WATCH,
        RETRACTION_BASIS_STRUCTURED,
        RETRACTION_BASIS_TITLE_MARKER,
    )

# Provider metadata (update records, MEDLINE types, publisher title marker)
# outranks the Retraction Watch registry when records are merged.
AUTHORITY_BASES = frozenset({RETRACTION_BASIS_STRUCTURED, RETRACTION_BASIS_TITLE_MARKER})


def known_basis(value: object) -> str | None:
    """The basis when it is one of the recognised values, else None."""
    return value if isinstance(value, str) and value in RETRACTION_BASIS else None


def merge_basis(current: object, incoming: object) -> str | None:
    """Combine two bases of the same retraction: an authority basis wins, and an
    existing authority basis is never replaced."""
    current, incoming = known_basis(current), known_basis(incoming)
    if current in AUTHORITY_BASES:
        return current
    if incoming in AUTHORITY_BASES:
        return incoming
    return current or incoming


def flagged_basis(record: object) -> str | None:
    """The basis of a record that is flagged retracted, else None."""
    if isinstance(record, dict) and record.get("retracted") is True:
        return known_basis(record.get("retraction_basis"))
    return None


def merged_flag_basis(*records: object) -> str | None:
    """The merged basis of the records that are flagged retracted."""
    merged = None
    for record in records:
        merged = merge_basis(merged, flagged_basis(record))
    return merged


def registry_flag(flagged: bool) -> dict:
    """``retracted``/``retraction_basis`` fields for a Retraction Watch lookup."""
    return {
        "retracted": bool(flagged),
        "retraction_basis": RETRACTION_BASIS_RETRACTION_WATCH if flagged else None,
    }
