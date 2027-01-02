# core/parse/_coordinate_container_tails.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed-shape predicates for abbreviated container tails."""

from __future__ import annotations

import re

try:
    from core.parse.name_chars import LETTER, LOWER, UPPER
except ImportError:  # direct execution fallback
    from name_chars import LETTER, LOWER, UPPER

try:
    from core.parse._coordinate_patterns import (
        _ABBREVIATED_CONTAINER_TAIL,
    )
except ImportError:  # direct execution fallback
    from _coordinate_patterns import (
        _ABBREVIATED_CONTAINER_TAIL,
    )


def _lowercase_prefix_abbreviated_container_tail(suffix: str) -> bool:
    """Recognize a short lowercase prefix and multiple dotted word atoms.

    The final period may already have been stripped from a coordinate span.
    Single-letter chains and ordinary undotted names do not prove this shape.
    """
    return re.fullmatch(
        r"[a-z]{2,5}\s+(?:[A-Z][a-z]{1,4}\.\s+){1,5}[A-Z][a-z]{1,4}\.?",
        suffix,
    ) is not None


# Words before a volume and page name a journal only on positive proof: a journal word,
# two abbreviations in a row ("Phys. Rev.") or an issue number ("512(3), 18"). A name
# and a number alone ("Agenda 2030, 17", "Nature 512, 18") may as well be a title.
_JOURNAL_PROOF_RE = re.compile(
    r"\b(?:Journal|Transactions|Proceedings|Annals|Bulletin|Review Letters)\b"
    r"|\b(?:Rev|Proc|Trans|Lett)\."
    r"|\b[A-Z][a-z]*\.\s?[A-Z][a-z]+\."
    r"|(?<![\d(])\d{1,4}\s?\(\s?\d{1,3}(?:\s?[-–]\s?\d{1,3})?\s?\),\s?[A-Za-z]?\d"
)


def _names_a_journal(text: str) -> bool:
    return _JOURNAL_PROOF_RE.search(text) is not None


def _container_suffix_is_closed(suffix: str) -> bool:
    """Require a titleless author head to lead directly to a venue-shaped tail."""
    if not suffix:
        return False
    if not re.search(r"[.!?]", suffix):
        return True
    return (
        _ABBREVIATED_CONTAINER_TAIL.fullmatch(suffix) is not None
        or _lowercase_prefix_abbreviated_container_tail(suffix)
    )


def _strict_abbreviated_container_tail(suffix: str) -> bool:
    """Require a compact abbreviation chain with at least one word token."""
    value = suffix.strip(" \t\r\n,;")
    if re.fullmatch(
        rf"[{UPPER}][{LETTER}0-9&'’/-]*\.?"
        rf"(?:\s+[{UPPER}][{LETTER}0-9&'’/-]*\.?){{1,9}}",
        value,
    ) is None:
        return False
    tokens = re.findall(rf"[{UPPER}][{LETTER}0-9&'’/-]*\.?", value)
    word_tokens = [token.rstrip(".") for token in tokens if len(token.rstrip(".")) > 1]
    return (
        len(word_tokens) >= 2
        and any(
            len(token.rstrip(".")) > 1 and token.endswith(".")
            for token in tokens[:-1]
        )
    )
