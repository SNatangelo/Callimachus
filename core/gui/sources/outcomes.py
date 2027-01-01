# core/gui/sources/outcomes.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Presentation of recorded Jury outcomes shared by the source table and panel.

Only the six outcomes allowed by the verification schema are recognised, plus
``uncertain``: a Supports that does not credit the claim because Jury 2
contested it, or any verdict Jury 2 failed to check or was not sure enough
about. The report marks them as unconfirmed too.
The severity order decides which outcome represents a source with several
claims; it is presentation only and never alters a recorded verdict.
"""
from __future__ import annotations

from typing import Iterable, Mapping

# Most critical first.
OUTCOME_SEVERITY: tuple[str, ...] = (
    "contradicts", "partial", "non_decidable", "off_topic", "related", "uncertain",
    "supports",
)

OUTCOME_ICONS: dict[str, str] = {
    "supports": "outcome-supports",
    "partial": "outcome-partial",
    "contradicts": "outcome-contradicts",
    "related": "outcome-related",
    "off_topic": "outcome-off-topic",
    "non_decidable": "outcome-non-decidable",
    "uncertain": "outcome-uncertain",
    None: "outcome-none",
}

# (light, dark)
OUTCOME_COLORS: dict[str | None, tuple[str, str]] = {
    "supports": ("#218447", "#5cc08a"),
    "partial": ("#9a6500", "#e3a51c"),
    "contradicts": ("#b42318", "#f0857a"),
    "related": ("#4f5f8f", "#a3b0d6"),
    "off_topic": ("#6e5fa0", "#b3a8dc"),
    "non_decidable": ("#66769c", "#9faec4"),
    "uncertain": ("#5f7a1f", "#a6c45a"),
    None: ("#66769c", "#9faec4"),
}


def outcome_color(outcome: str | None, *, dark: bool) -> str:
    light, dark_color = OUTCOME_COLORS.get(outcome, OUTCOME_COLORS[None])
    return dark_color if dark else light


def is_overclaim(outcome: object, record: object) -> bool:
    """Whether a recorded ``partial`` is named Overclaim; only the name differs."""
    return (outcome == "partial" and isinstance(record, Mapping)
            and record.get("overclaim") is True)


def worst_outcome(outcomes: Iterable[str]) -> str | None:
    """Return the most critical known outcome, or None when there is none."""
    present = set(outcomes)
    return next((outcome for outcome in OUTCOME_SEVERITY if outcome in present), None)


def parse_result_outcomes(value: object) -> tuple[list[str], list[str]]:
    """Split a source row ``result`` into known outcomes and unknown parts.

    The row joins accepted Jury 1 outcomes as ``"Jury1: <outcome>"`` and the
    other bare terminal outcomes with ", ". Unknown parts are returned separately so the
    caller can show them verbatim instead of hiding them.
    """
    known: list[str] = []
    unknown: list[str] = []
    if not isinstance(value, str):
        return known, unknown
    for part in value.split(","):
        token = part.strip()
        if not token:
            continue
        bare = token[len("Jury1:"):].strip() if token.startswith("Jury1:") else token
        if bare in OUTCOME_SEVERITY:
            if bare not in known:
                known.append(bare)
        else:
            unknown.append(token)
    return known, unknown


def live_result(row, text):
    """One source's recorded results during a run, an overclaim under its own name."""
    result = row.get("result") or row.get("verdict") or ""
    names = row.get("partial_names") or ()
    if "overclaim" not in names:
        return result
    shown = []
    for part in result.split(", "):
        if part not in {"partial", "Jury1: partial"}:
            shown.append(part)
            continue
        prefix = part.removesuffix("partial")
        shown.extend(
            prefix + (text["claim_outcome_overclaim"] if name == "overclaim" else name)
            for name in names
        )
    return ", ".join(shown)
