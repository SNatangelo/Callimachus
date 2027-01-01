#!/usr/bin/env python3
# core/parse/manuscript_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Manuscript text normalisation: apostrophe and spacing-accent folding (moved verbatim from parse_manuscript)."""

import re
import unicodedata


# Fold every apostrophe variant a PDF/DOCX may carry to a single ASCII "'", so a
# surname like O'Malley keys and matches identically however it was typeset.
_APOSTROPHE_FOLD = str.maketrans({
    "’": "'",  # ’ right single quotation mark (most common)
    "‘": "'",  # ‘ left single quotation mark
    "ʼ": "'",  # ʼ modifier letter apostrophe
    "ʹ": "'",  # ʹ modifier letter prime
    "′": "'",  # ′ prime
    "＇": "'",  # ＇ fullwidth apostrophe
    "՚": "'",  # ՚ armenian apostrophe
    "‵": "'",  # ‵ reversed prime
})


# A LaTeX-built PDF often typesets an accented letter as two glyphs: a spacing
# accent plus the bare letter ("H´enaff", "A¨aron", "Erd˝os"), or, for the marks
# written under the letter, the letter plus the accent ("Franc¸ois").  Neither
# shape is a name to any pattern here — a surname regex stops at the accent — so
# the citation is not detected and the bibliography entry does not start where it
# should.  Fold the pair back into the precomposed character.
_ACCENT_ABOVE = {
    "´": "́",  # ´ acute
    "`": "̀",  # ` grave
    "ˆ": "̂",  # ˆ circumflex
    "˜": "̃",  # ˜ tilde
    "¨": "̈",  # ¨ diaeresis
    "ˇ": "̌",  # ˇ caron
    "˚": "̊",  # ˚ ring
    "¯": "̄",  # ¯ macron
    "˘": "̆",  # ˘ breve
    "˙": "̇",  # ˙ dot above
    "˝": "̋",  # ˝ double acute
}
_ACCENT_BELOW = {
    "¸": "̧",  # ¸ cedilla
    "˛": "̨",  # ˛ ogonek
}
# Both accent and letter must sit inside a word, so an accent glyph used as
# punctuation is left alone: "don´t" keeps its apostrophe, LaTeX quotes ``all''
# keep theirs.
_ACCENT_ABOVE_RE = re.compile(
    r"(?<=[A-Za-z])([" + "".join(_ACCENT_ABOVE) + r"])([A-Za-z])")
_ACCENT_BELOW_RE = re.compile(
    r"([A-Za-z])([" + "".join(_ACCENT_BELOW) + r"])(?=[A-Za-z])")


def _compose(letter: str, combining: str, whole: str) -> str:
    """The letter with the mark, when Unicode has that character; else untouched.

    The composition test is the guard: no precomposed character means the pair was
    never an accented letter (there is no "t with acute"), so "don´t" survives."""
    composed = unicodedata.normalize("NFC", letter + combining)
    return composed if len(composed) == 1 else whole


def _fold_spacing_accents(s: str) -> str:
    s = _ACCENT_ABOVE_RE.sub(
        lambda m: _compose(m.group(2), _ACCENT_ABOVE[m.group(1)], m.group(0)), s)
    return _ACCENT_BELOW_RE.sub(
        lambda m: _compose(m.group(1), _ACCENT_BELOW[m.group(2)], m.group(0)), s)


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFC", s.replace("\x00", "\uFFFD")).translate(
        _APOSTROPHE_FOLD
    )
    return _fold_spacing_accents(s)
