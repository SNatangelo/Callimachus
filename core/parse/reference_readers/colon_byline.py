# core/parse/reference_readers/colon_byline.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Springer LNCS entries: "Family, I., Family, I.: Title. ... (YEAR)".

The colon closes the author list. The container may be a journal, a preprint
or a publisher; chapters with "In:" belong to ``lncs_chapter``.
"""

from __future__ import annotations

import re

from ._bylines import read_byline
from ._cut_journal import journal_follows
from ._style_entries import MAX_ENTRY, byline_fields, container_year, sentence_title, style_record

NAME = "colon-byline"
VERSION = "1"
ORDER = 930
STRUCTURAL = True
BYLINE_ONLY = True

_COLON = re.compile(r":\s+(?=\S)")


def _authors_colon(entry: str) -> re.Match | None:
    """The colon after the last author's initial."""
    if len(entry) > MAX_ENTRY or entry != entry.strip() or "\n" in entry:
        return None
    colon = _COLON.search(entry)
    # Without the initial's stop "Name, Name: ..." may open a title.
    return colon if colon is not None and entry[:colon.start()].endswith(".") else None


def titleless_byline(entry: str) -> dict | None:
    """The authors of "Smith, J., Jones, K.: J. Am. Chem. Soc. 141, 1234 (2019)"."""
    colon = _authors_colon(entry)
    if colon is None or not journal_follows(entry, 0, colon.end()):
        return None
    byline = read_byline(entry, colon.start())
    return byline_fields(entry, byline, NAME) if byline is not None else None


def parse_fields(entry: str) -> dict | None:
    colon = _authors_colon(entry)
    if colon is None:
        return None
    byline = read_byline(entry, colon.start())
    title = sentence_title(entry, colon.end()) if byline is not None else None
    year = container_year(entry, title[1]) if title is not None else None
    if year is None:
        return None
    return style_record(entry, NAME, VERSION, byline, title, year)
