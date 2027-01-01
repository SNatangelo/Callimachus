# core/gui/ai_summary/reason.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Show the program's own AI-summary failure reasons in the window's language.

The reasons stay English in logs and stored data; only the display is translated.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

_PREFIXES = (
    ("provider output failed summary validation: ", "ai_summary_reason_validation"),
    ("AI summary contradicts the report: ", "ai_summary_reason_contradiction"),
)
_CALL_FAILED = "the selected summary provider call failed ("
_REFUSAL_UNRECORDED = " (refusal record not written)"
_CONTRADICTION = "ai_summary_contradiction:"
# What a contradiction sentence can carry. {verb} and {noun} may be words quoted
# from the summary itself; only the report's own words have a translation.
_SLOTS = {
    "other": "green|yellow|red", "colour": "green|yellow|red", "state": "green|yellow|red",
    "sources": r"named|\[[0-9]+\](?:, \[[0-9]+\])*",
    "verb": r"[^,]+?", "noun": r"[^,]+?", "part": "[0-9]+", "total": "[0-9]+",
}


def _contradiction(reason: str, text: Mapping[str, str]) -> str | None:
    """Translate one sentence of the consistency check, keeping its variable parts."""
    for key, translation in text.items():
        if not key.startswith(_CONTRADICTION):
            continue
        parts = re.split(r"\{(\w+)\}", key[len(_CONTRADICTION):])
        pattern = "".join(
            f"(?P<{part}>{_SLOTS[part]})" if index % 2 else re.escape(part)
            for index, part in enumerate(parts))
        match = re.fullmatch(pattern, reason)
        if match:
            return translation.format(**{
                name: text.get(f"ai_summary_word:{value}", value)
                for name, value in match.groupdict().items()})
    return None


def localized_summary_reason(reason: str, text: Mapping[str, str]) -> str:
    """Translate a recognised reason; anything else is returned unchanged."""
    exact = text.get(f"ai_summary_reason:{reason}")
    if exact is not None:
        return exact
    contradiction = _contradiction(reason, text)
    if contradiction is not None:
        return contradiction
    if reason.endswith(_REFUSAL_UNRECORDED):
        return text["ai_summary_reason_refusal_unrecorded"].format(
            detail=localized_summary_reason(reason[:-len(_REFUSAL_UNRECORDED)], text))
    if reason.startswith(_CALL_FAILED) and reason.endswith(")"):
        return text["ai_summary_reason_call_failed"].format(detail=reason[len(_CALL_FAILED):-1])
    for prefix, key in _PREFIXES:
        if reason.startswith(prefix):
            return text[key].format(
                detail=localized_summary_reason(reason[len(prefix):], text))
    return reason
