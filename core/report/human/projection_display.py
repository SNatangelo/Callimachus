# core/report/human/projection_display.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Display title, claim focus and source helpers for the human report projection."""

from __future__ import annotations

import re
from typing import Any, Mapping


_NAME_LINE = re.compile(
    r"^[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+"
    r"(?:\s+(?:[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+|[A-Z]\.?)){1,6}$"
)

_AFFILIATION_LINE = re.compile(
    r"\b(?:university|institute|laborator(?:y|ies)|department|college|school|"
    r"google|microsoft|openai)\b",
    re.IGNORECASE,
)


def _display_title(
    manuscript: Mapping[str, Any],
    manuscript_text: Any,
    *,
    allow_legacy_inference: bool = False,
) -> str | None:
    """Return persisted title evidence; retain the old heuristic only for legacy input."""
    stored = manuscript.get("title")
    if isinstance(stored, str) and stored.strip():
        return stored.strip()
    if not allow_legacy_inference:
        return None
    if not isinstance(manuscript_text, str) or not manuscript_text.strip():
        return None
    lines = [line.strip() for line in manuscript_text.splitlines() if line.strip()][:16]
    if not lines:
        return None
    if lines[0].startswith("#"):
        return lines[0].lstrip("# ").strip() or None
    title_lines: list[str] = []
    for index, line in enumerate(lines):
        if line.casefold() == "abstract":
            break
        following = lines[index + 1] if index + 1 < len(lines) else ""
        previous_requires_continuation = bool(
            title_lines
            and re.search(
                r"(?:\b(?:and|for|from|in|of|on|to|with)|[:–—-])$",
                title_lines[-1],
                re.IGNORECASE,
            )
        )
        looks_like_author_block = bool(
            title_lines
            and not previous_requires_continuation
            and _NAME_LINE.fullmatch(line)
            and (
                _NAME_LINE.fullmatch(following)
                or _AFFILIATION_LINE.search(following)
                or "@" in following
            )
        )
        if looks_like_author_block:
            break
        title_lines.append(line)
    title = " ".join(title_lines).strip()
    return title if title and len(title) <= 500 else lines[0]


def _claim_focus(claim: Mapping[str, Any]) -> str:
    """Return the claim text with its citation marker removed when identifiable."""
    sentence = str(claim.get("sentence") or "").strip()
    marker = str(claim.get("marker_raw") or "").strip()
    start = claim.get("marker_start")
    end = claim.get("marker_end")
    if (
        marker
        and isinstance(start, int)
        and isinstance(end, int)
        and 0 <= start < end <= len(sentence)
        and marker in sentence[start:end]
    ):
        sentence = sentence[:start] + sentence[end:]
    elif marker and marker in sentence:
        sentence = sentence.replace(marker, "", 1)
    sentence = re.sub(r"\s+", " ", sentence)
    sentence = re.sub(r"\s+([,.;:!?])", r"\1", sentence)
    return sentence.strip(" \t\r\n,;")


def _display_source(reference: Mapping[str, Any], fallback_number: int) -> dict[str, Any]:
    number = reference.get("ref_number")
    if not isinstance(number, int) or number <= 0:
        number = fallback_number
    surname = str(reference.get("ay_surname") or "").strip()
    author = surname[:1].upper() + surname[1:] if surname else None
    year = reference.get("year") or reference.get("ay_year")
    citation = None
    if author and year:
        citation = f"{author} et al., {year}"
    elif author:
        citation = f"{author} et al."
    else:
        citation = reference.get("title") or reference.get("raw_entry")
    return {
        "display_id": f"[{number}]",
        "display_author": author,
        "display_year": year,
        "display_citation": citation,
    }
