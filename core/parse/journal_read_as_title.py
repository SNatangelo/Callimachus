# core/parse/journal_read_as_title.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Tell the journal of an entry printed without a title from a title.

"Heckman J, Vytlacil E. Journal of Econometrics. 1999;12:30-41" goes from the authors to
the journal. The only name before the year, the volume and the pages is the journal's.
"""

from __future__ import annotations

import re

try:
    from core.parse._coordinate_container_tails import _names_a_journal
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from _coordinate_container_tails import _names_a_journal
    from word_lists import word_list

_SMALL_WORDS = frozenset(word_list("reference_words", "small_words_in_journal_names")) | {"&"}
_MAX_WORDS = 10
_MAX_LENGTH = 300
_YEAR = r"(?:1[6-9]|20)\d{2}[a-z]?\b"
_DATE = rf"{_YEAR}(?:\s+[A-Z][a-z]{{2,8}}\.?(?:\s+\d{{1,2}})?)?"
_VOLUME = r"(?:[Vv]ol(?:ume|\.)?\s*)?\d{1,4}(?:\s*[-\u2013]\s*\d{1,4})?(?:\s*\([^()]{1,20}\))?"
_PAGE = r"[A-Za-z]{0,2}\d+"
# "Population of Rome, 100, 1889-1894" ends with years, not with pages.
_PAGES = rf"(?:pp?\.?\s*)?(?!{_YEAR}\s*[-\u2013\u2014]\s*{_YEAR}){_PAGE}(?:\s*[-\u2013\u2014]\s*{_PAGE})?"
# The numbers a reader left at the end of the name: "Energy Policy 48", "Sleep, 33, 5-9".
_NUMBERS_AT_END_RE = re.compile(r"[\s,.:;(]+(?:[Vv]ol\.?\s*)?\d[\d\s,.:;()\u2013\u2014-]*(?:\b[A-Za-z]{1,2}\d+)?$")
_CLOSE = r"(?=\s*(?:[.,;]|$))"
_DATE_FIRST_RE = re.compile(rf"[.,]?\s*{_DATE}\s*[;,:]\s*{_VOLUME}\s*[:,]\s*{_PAGES}{_CLOSE}")
_DATE_LAST_RE = re.compile(
    rf"[.,]?\s*{_VOLUME}\s*[:,]\s*{_PAGES}(?:\s*\(\s*{_DATE}\s*\)|\s*[,.;]\s*{_DATE}){_CLOSE}")
_WITHOUT_DATE_RE = re.compile(rf"[.,]?\s*{_VOLUME}\s*[:,]\s*{_PAGES}{_CLOSE}")
# "Applied Economics, 5, 1-27"; not "Catch 22, 15" nor "Capital, Vol. 1, 45-60".
_COMMA_AND_NUMBER_RE = re.compile(r",\s*\d")
_DATE_BEFORE_RE = re.compile(rf"\(\s*{_DATE}\s*\)[.,:]?\s*$")
# "A. Egbue, ", "Egbue A, ", "Egbue, A., "; not "Daniel Defoe, ", "Henry D. Thoreau, ", "Plato, ".
_FIRST_AUTHOR_WITH_INITIALS_RE = re.compile(
    r"[\W\d_]*(?:(?:[^\W\d_]\.[\s-]*)+[^\W\d_]{2}|(?:[^\W\d_][\w'\u2019-]+\s+){0,2}"
    r"[^\W\d_][\w'\u2019-]+,?\s+(?:[A-Z]{1,3}\b(?!\.?\s*[A-Z][a-z])|(?:[A-Z]\.[\s-]*)+(?![\sA-Za-z])))")


def _is_printed_like_a_journal(name: str) -> bool:
    """Every word but the small ones opens with a capital: "Energy Policy", not "Energy policy"."""
    words = name.split()
    if not 1 <= len(words) <= _MAX_WORDS or re.search(r"[?!\d\"\u201c\u201d]|\.\s", name):
        return False
    # "Science, Technology, & Human Values", but not "Energy Justice in Italy, Energy Policy".
    if any(len(piece.split()) != 1 for piece in name.split(",")[:-1]):
        return False
    return words[0][0].isupper() and all(word[0].isupper() or word in _SMALL_WORDS for word in words)


def is_the_journal(raw: str, title: str) -> bool:
    """Whether *title* is the journal of an entry that goes from its authors to its journal."""
    at = raw.find(title)
    if at <= 0 or len(title) > _MAX_LENGTH:
        return False
    name = _NUMBERS_AT_END_RE.sub("", title).rstrip(" .,")
    after = raw[at + len(name):]
    return _is_printed_like_a_journal(name) and (
        _DATE_FIRST_RE.match(after) is not None
        # A book cited at two pages reads the same: "Daniel Defoe, A Journal of the Plague Year 48, 71 (1722)".
        or _DATE_LAST_RE.match(after) is not None and _names_a_journal(name)
        and _FIRST_AUTHOR_WITH_INITIALS_RE.match(raw[:at]) is not None
        or _DATE_BEFORE_RE.search(raw[:at]) is not None and _WITHOUT_DATE_RE.match(after) is not None
        and (_COMMA_AND_NUMBER_RE.match(after) is not None or _names_a_journal(name))
    )


def without_journal_as_title(raw: str, title: str | None) -> str | None:
    """*title*, or None when the entry prints its journal there and no title."""
    return None if title and is_the_journal(raw, title) else title
