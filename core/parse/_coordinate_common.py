# core/parse/_coordinate_common.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Span, normalization and row-construction helpers for coordinate extraction."""

from __future__ import annotations

import re

try:
    from core.parse._coordinate_patterns import (
        _ELOCATOR_TOKEN,
    )
except ImportError:  # direct execution fallback
    from _coordinate_patterns import (
        _ELOCATOR_TOKEN,
    )


EXTRACTOR_VERSION = "cited-coordinates/v2"



def _normal(value: str) -> str:
    return " ".join(
        value.replace("‐", "-").replace("‑", "-").replace("‒", "-")
        .replace("–", "-").replace("—", "-").replace("−", "-").split()
    )


def _prefixed_locator_token_parts(value: str) -> tuple[str, str] | None:
    """Split a complete alphanumeric locator into its prefix and numeric tail."""
    match = re.fullmatch(
        r"(?P<prefix>[A-Za-z][A-Za-z0-9]*?)(?P<endpoint>\d+)",
        _normal(value), re.I,
    )
    if match is None:
        return None
    return match.group("prefix").casefold(), match.group("endpoint")


def _uniform_prefixed_locator_range_parts(
    value: str,
) -> tuple[str, str, str] | None:
    """Return prefix and endpoints only for a complete, distinct uniform range."""
    match = re.fullmatch(
        rf"(?P<start>{_ELOCATOR_TOKEN})\s*-\s*(?P<end>{_ELOCATOR_TOKEN})",
        _normal(value), re.I,
    )
    if match is None:
        return None
    start = _prefixed_locator_token_parts(match.group("start"))
    end = _prefixed_locator_token_parts(match.group("end"))
    if (
        start is None or end is None
        or start[0] != end[0]
        or start[1] == end[1]
    ):
        return None
    return start[0], start[1], end[1]


def _literal_coordinate_span(raw: str, row: dict) -> tuple[int, int] | None:
    """Return one exact source span for a coordinate row."""
    spans = row.get("spans")
    if not isinstance(spans, list) or len(spans) != 1 or not isinstance(spans[0], dict):
        return None
    start, end = spans[0].get("raw_start"), spans[0].get("raw_end")
    if (
        not isinstance(start, int) or isinstance(start, bool)
        or not isinstance(end, int) or isinstance(end, bool)
        or not 0 <= start < end <= len(raw)
        or raw[start:end] != row.get("raw_value")
        or not isinstance(row.get("normalized_value"), str)
        or _normal(raw[start:end]) != row.get("normalized_value")
    ):
        return None
    return start, end


def _field(
    kind: str,
    raw: str,
    start: int,
    end: int,
    rule: str,
    *,
    spans: list[tuple[int, int]] | None = None,
) -> dict:
    source_spans = spans or [(start, end)]
    raw_value = "".join(raw[left:right] for left, right in source_spans)
    return {
        "kind": kind,
        "raw_value": raw_value,
        "normalized_value": _normal(raw_value),
        "rule_id": rule,
        "extractor_version": EXTRACTOR_VERSION,
        "spans": [
            {"raw_start": left, "raw_end": right} for left, right in source_spans
        ],
    }


def _append_unique(out: list[dict], item: dict | None) -> None:
    if item is not None and item["kind"] not in {row["kind"] for row in out}:
        out.append(item)
