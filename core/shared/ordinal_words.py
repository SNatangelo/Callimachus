# core/shared/ordinal_words.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Rewrite English ordinals spelled in words as digits ("thirty second" -> "32nd")."""

from __future__ import annotations

from collections.abc import Iterable

_UNITS = {word: value for value, word in enumerate((
    "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth",
), 1)}
_WHOLE = _UNITS | {word: value for value, word in enumerate((
    "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth",
    "seventeenth", "eighteenth", "nineteenth",
), 10)} | {word: value for value, word in zip(range(20, 100, 10), (
    "twentieth", "thirtieth", "fortieth", "fiftieth", "sixtieth", "seventieth", "eightieth", "ninetieth",
))}
_TENS = {word: value for value, word in zip(range(20, 100, 10), (
    "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
))}


def _digits(value: int) -> str:
    suffix = "th" if value in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"{value}{suffix}"


def ordinal_words_to_digits(words: Iterable[str]) -> list[str]:
    """Return lower-case ``words`` with every ordinal from first to ninety-ninth in digits."""
    result: list[str] = []
    for word in words:
        if word in _UNITS and result and result[-1] in _TENS:
            result[-1] = _digits(_TENS[result[-1]] + _UNITS[word])
        else:
            result.append(_digits(_WHOLE[word]) if word in _WHOLE else word)
    return result
