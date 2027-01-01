# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Jury 1 diagnostics rendering for the source summary."""
from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import NamedTuple


_JURY1_DIAGNOSTIC_ROLES = (
    "finding", "position", "premise", "method_or_object", "example",
)
_JURY1_DIAGNOSTIC_GAPS = (
    "unsupported_component", "scope", "causality", "certainty",
    "magnitude", "comparison",
)


class _Jury1Diagnostics(NamedTuple):
    """Inline fragments placed where the report places them."""

    role_badge: str
    gap_badges: str
    note: str


def _jury1_badge_html(label: str, color: str, background: str) -> str:
    return (
        f"<span style='color:{color}; background-color:{background};'>"
        f"&nbsp;{escape(label)}&nbsp;</span>"
    )


def _jury1_diagnostics_html(
    record: Mapping, text: Mapping[str, str], *, dark: bool = False,
) -> _Jury1Diagnostics:
    """Render Jury1's descriptive role and gap labels as report-style badges."""
    empty = _Jury1Diagnostics("", "", "")
    if record.get("outcome") not in {"supports", "partial", "contradicts"}:
        return empty
    if record.get("diagnostics_status") == "invalid":
        return empty
    role = record.get("citation_role")
    role_label = (
        text[f"claim_role_{role}"]
        if isinstance(role, str) and role in _JURY1_DIAGNOSTIC_ROLES else ""
    )
    raw_gaps = record.get("discrepancies")
    gap_labels = (
        [
            text[f"claim_gap_{gap}"]
            for gap in raw_gaps
            if isinstance(gap, str) and gap in _JURY1_DIAGNOSTIC_GAPS
            # An overclaim rules out an unsupported component.
            and not (gap == "unsupported_component" and record.get("overclaim") is True)
        ]
        if record.get("outcome") == "partial" and isinstance(raw_gaps, (list, tuple))
        else []
    )
    if not role_label and not gap_labels:
        return empty
    neutral = ("#9faec4", "#26313f") if dark else ("#5d6b78", "#eef1f4")
    warning = ("#e3a51c", "#3a2f17") if dark else ("#a66a00", "#fbf3e2")
    role_badge = (
        _jury1_badge_html(f"{text['claim_cited_for']}: {role_label}", *neutral)
        if role_label else ""
    )
    gap_badges = " ".join(_jury1_badge_html(label, *warning) for label in gap_labels)
    note = f"<p><small>{escape(text['claim_diagnostics_note'])}</small></p>"
    return _Jury1Diagnostics(role_badge, gap_badges, note)
