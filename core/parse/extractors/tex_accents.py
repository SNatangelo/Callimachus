#!/usr/bin/env python3
# core/parse/extractors/tex_accents.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""TeX accent and letter macros in bibliography text, decoded to Unicode.

BibTeX and thebibliography entries spell M\\"uller, Garc\\'{\\i}a, \\v{S}imek,
{\\O}stergaard.  Left as typed, the backslashes broke the author list and the
title boundary of the entry; here they become the letters they print.
"""

from __future__ import annotations

import re
import unicodedata

# Symbol accents need no separator: \"u, \'e, \~n.
_SYMBOL_ACCENTS = {
    "`": "\u0300", "'": "\u0301", "^": "\u0302", "~": "\u0303",
    "=": "\u0304", ".": "\u0307", '"': "\u0308",
}
# Letter accents are control words: \c{c}, \c c, \v{S}.
_LETTER_ACCENTS = {
    "u": "\u0306", "r": "\u030a", "H": "\u030b", "v": "\u030c",
    "c": "\u0327", "k": "\u0328",
}
_SPECIAL_LETTERS = {
    "AA": "\u00c5", "aa": "\u00e5", "AE": "\u00c6", "ae": "\u00e6",
    "OE": "\u0152", "oe": "\u0153", "O": "\u00d8", "o": "\u00f8",
    "L": "\u0141", "l": "\u0142", "ss": "\u00df",
}

_BASE = r"(\\[ij](?![A-Za-z])[ \t]*|[A-Za-z])"
_SYMBOL_ACCENT_RE = re.compile(
    r"(?<!\\)\\([" + re.escape("".join(_SYMBOL_ACCENTS)) + r"])"
    r"(?:\s*\{\s*" + _BASE + r"\s*\}|\s*" + _BASE + r")"
)
# \c{c}, \v{S}, \c c; and \vS, which no document can mean as a control word and
# which the entries of a bibliography do write.  Only \v takes a capital that
# way, so \vspace, \url, \verb and \cite stay what they are.
_LETTER_ACCENT_RE = re.compile(
    r"(?<!\\)\\([" + "".join(_LETTER_ACCENTS) + r"])(?![A-Za-z])"
    r"(?:\s*\{\s*" + _BASE + r"\s*\}|\s+" + _BASE + r")"
)
_CAPITAL_V_RE = re.compile(r"(?<!\\)\\v([A-Z])(?![A-Z])")
_SPECIAL_RE = re.compile(
    r"(?<!\\)\\(" + "|".join(sorted(_SPECIAL_LETTERS, key=len, reverse=True))
    + r")(?![A-Za-z])(?:\{\})?[ \t]*"
)


def _compose(base: str, mark: str) -> str:
    base = base.strip()
    letter = base[1] if base.startswith("\\") else base  # \i and \j print i and j
    return unicodedata.normalize("NFC", letter + mark)


def decode_tex_accents(text: str) -> str:
    """Replace TeX accent macros and special letters in ``text`` by Unicode."""
    if "\\" not in text:
        return text

    def accent(table: dict):
        return lambda m: _compose(m.group(2) or m.group(3), table[m.group(1)])

    text = _SYMBOL_ACCENT_RE.sub(accent(_SYMBOL_ACCENTS), text)
    text = _LETTER_ACCENT_RE.sub(accent(_LETTER_ACCENTS), text)
    text = _CAPITAL_V_RE.sub(lambda m: _compose(m.group(1), _LETTER_ACCENTS["v"]), text)
    return _SPECIAL_RE.sub(lambda m: _SPECIAL_LETTERS[m.group(1)], text)
