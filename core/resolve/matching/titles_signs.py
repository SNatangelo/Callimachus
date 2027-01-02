# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""One spelling for the signs of two titles whose signs look different.

"HER2-positive" and "HER2+", "2 x 2" and "2 × 2", "√s" and its TeX or MathML
source are the same sign written in another way. The spellings are in
``providers/config/title_words.json``; a sign that is not there stays as it is.
"""

from __future__ import annotations

import html
import re
import unicodedata

try:
    from ..word_lists import any_of, record_list, word_list
except ImportError:  # direct execution
    from resolve.word_lists import any_of, record_list, word_list

from .titles_markup import (
    _comparison_text_with_mathml,
    _comparison_text_with_valid_inline_markup,
    _comparison_text_with_valid_inline_styles,
    _scientific_comparison_tokens,
    _scientific_operator_signature,
)
from .titles_tex import _SYMBOLS, detex_inline_math

_TEX_ANNOTATION = re.compile(r"<(\w+:)?annotation\b[^>]*>.*?</\1?annotation>", re.S)
_ROOT_TAG = re.compile(r"<(\w+:)?msqrt\b[^>]*>")
_MATH_EDGES = re.compile(r"\$\$\s*([^$\s][^$]*?)\s*\$\$|(?<!\$)\$\s*(?=[^$]*\\)([^$\s][^$]*?)\s*\$(?!\$)")
_TEX_WITHOUT_SIGN = re.compile(
    rf"\\(?:{any_of(word_list('title_words', 'tex_commands_without_a_sign'))})(?![A-Za-z])")


def _spelling(written: str) -> str:
    """The pattern of one spelling: a word stands alone and takes the hyphen before it."""
    return rf"[-‐‑–]?\b{written}\b" if written.isalpha() and written.isascii() else re.escape(written)


_SIGNS = tuple(
    (re.compile("|".join(map(_spelling, record["written"])), re.I), f" {record['sign']} ")
    for record in record_list("title_words", "sign_spellings", ("sign", "written")))
_TEX_SIGNS = tuple(
    (re.compile(rf"\\(?:{any_of(record['commands'])})(?![A-Za-z])"), record["sign"])
    for record in record_list("title_words", "tex_signs", ("sign", "commands")))
_MARKS = re.compile(any_of(word_list("title_words", "marks_outside_the_title")), re.I)
_TIMES = re.compile(r"(?<=\d)[\s-]*(?:x|by)[\s-]*(?=\d)|(?<=\s)x(?=\s)", re.I)
_CLOSING_MINUS = re.compile(r"(?<=\w)[-–](?=[\s),/+]|$)")
_ROOT = re.compile(r"(?:√|\bsqrt\b)\s*[({]?\s*(\w+)")
# The energy of a collision: many records lose the root sign of "√s = 13 TeV".
_COLLISION_ENERGY = re.compile(r"(?:√|\b)s\s*(NN)?(?=[\s)}]*=)")
_CHARGE_BEFORE_FLAVOUR = re.compile(r"\b([A-Z])([0+])([sS])\b")  # B0s and Bs0
_FLAVOUR = re.compile(r"\b([A-Z])s[0+]")
_GREEK_NAMES = {letter: name.lower() for name, letter in _SYMBOLS.items()
                if "GREEK" in unicodedata.name(letter[0], "")}


def _with_usual_signs(title: str) -> str:
    text = _ROOT_TAG.sub(r"\g<0><\g<1>mo>√</\g<1>mo>", _TEX_ANNOTATION.sub("", title))
    if "$" in text:
        for pattern, sign in _TEX_SIGNS:
            text = pattern.sub(sign, text)
        text = _TEX_WITHOUT_SIGN.sub(" ", text)
        text = detex_inline_math(_MATH_EDGES.sub(lambda m: f"${m[1] or m[2]}$", text))
    text, _ = _comparison_text_with_mathml(text)
    text, _ = _comparison_text_with_valid_inline_markup(text)
    text, _ = _comparison_text_with_valid_inline_styles(text)
    text = _MARKS.sub(" ", text)
    for pattern, sign in _SIGNS:
        text = pattern.sub(sign, text)
    text = _CLOSING_MINUS.sub(" −", _TIMES.sub(" × ", text))
    text = _COLLISION_ENERGY.sub(r"s \1", _ROOT.sub(r"√\1", text))
    text = _CHARGE_BEFORE_FLAVOUR.sub(r"\1\3\2", text)
    return "".join(
        f" {_GREEK_NAMES[letter]} " if (letter := unicodedata.normalize("NFKC", char)) in _GREEK_NAMES else char
        for char in text)


def _told_apart(left: str, right: str) -> bool:
    """Each title has a number or a Greek letter the other lacks: COX-1 and COX-2, TNF-α and TNF-β.

    One meson with a flavour the other lacks is enough: Bs0 and B0.
    """
    for one, other in ((left, right), (right, left)):
        if any(not re.search(rf"\b{meson}\s*s", other) for meson in _FLAVOUR.findall(one)):
            return True
    names = set(_GREEK_NAMES.values())
    first, second = (
        {token for token in _scientific_comparison_tokens(text, drop_stopwords=True)
         if token.isdigit() or token in names}
        for text in (left, right))
    return bool(first - second and second - first)


def same_signs_spelled_alike(left: str, right: str) -> tuple[str, str] | None:
    """Both titles with their signs in one spelling, or None when the signs are really different."""
    if any(html.unescape(text := html.unescape(title)) != text for title in (left, right)):
        return None  # encoded twice: what it says is not known
    first, second = _with_usual_signs(left), _with_usual_signs(right)
    if (first, second) == (left, right) or _told_apart(first, second):
        return None
    if _scientific_operator_signature(first, second) != _scientific_operator_signature(second, first):
        return None
    return first, second
