# core/parse/reference_readers/_byline_before_title.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The authors printed before a title that is already read.

A citation style has to find by itself where the author list ends. Once the
title is known, the text before it is the list and at most a year, whatever
follows the title: "(in press)", a page number of the citing paper, a journal
that no style recognises. The same strict grammar reads the names, so a text
that is not a list of persons from its first to its last character adds nothing.
"""

from __future__ import annotations

import re

from ._bylines import Byline, read_byline
from ._style_entries import MAX_ENTRY, YEAR, byline_fields

NAME = "byline-before-title"

_OPENING_MARK = re.compile(r"[\s“\"‘']*$")
# "(2004).", "2004.", "[1951] 1973", "(1996, June)", "(in press)", "(n.d.)".
_DATE = re.compile(
    rf"[.,]?\s(?:\((?:{YEAR}[a-z]?(?:,\s[A-Z][a-z]{{2,8}}\.?(?:\s\d{{1,2}})?)?|in\spress|forthcoming|n\.\s?d\.)\)"
    rf"|(?:\[{YEAR}\]\s)?{YEAR}[a-z]?)[.,:]?$"
)
# "Padrik P, Hovda T, et al; BRIGHT Research Consortium.": the group follows the cut list.
_GROUP_AFTER_CUT = re.compile(r"(?<=\set\sal);\s[^;.]+\.$")


def _is_closed_by_itself(byline: Byline) -> bool:
    """Whether the names alone show that the list is one of persons.

    "Deep Learning, Neural Networks." is no list without a final "and"; one
    where each name has its initials is.
    """
    return byline.conjoined or all(
        re.search(r"[^\W\d_]\.$|\s[^\W\d_a-z]{1,4}(?:-[^\W\d_a-z])?$", name) for name, _s, _e in byline.names)


def _names_before(entry: str, end: int) -> Byline | None:
    dated = _DATE.search(entry, 0, end)
    block_end = dated.start() if dated else end
    # The stop may belong to a trailing initial or to "al.".
    if entry[block_end:block_end + 1] == "." and dated:
        block_end += 1
    group = _GROUP_AFTER_CUT.search(entry, 0, block_end)
    if group:
        block_end = group.start()
    byline = read_byline(entry, block_end)
    if byline is None and entry[block_end - 1] in ".,:":
        byline = read_byline(entry, block_end - 1)
    if byline is None or not (dated or _is_closed_by_itself(byline)):
        return None
    return byline


def date_before_title(entry: str, title_start: int) -> int | None:
    """Where the date printed right before the title starts, or ``None``."""
    end = _OPENING_MARK.search(entry, 0, title_start).start()
    dated = _DATE.search(entry, 0, end)
    return dated.start() if dated else None


def byline_before_title(entry: str, title_start: int, title_end: int) -> dict | None:
    """The author fields of ``entry[:title_start]``, or ``None``."""
    if len(entry) > MAX_ENTRY or entry != entry.strip():
        return None
    end = _OPENING_MARK.search(entry, 0, title_start).start()
    if end == 0:
        return None
    byline = _names_before(entry, end)
    # "Ada M. Sol and Bora Iman." is all names: the title was read too early.
    if byline is None or read_byline(entry, title_end) is not None:
        return None
    fields = byline_fields(entry, byline, NAME)
    names = ("leading_authors", "first_author") if byline.truncated else ("authors",)
    if any(name not in fields for name in names):
        return None
    return {name: fields[name] for name in names}
