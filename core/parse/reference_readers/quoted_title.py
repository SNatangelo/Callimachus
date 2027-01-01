# core/parse/reference_readers/quoted_title.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Entries that print the title between quotation marks right after the authors.

IEEE "I. Family and I. Family, “Title,” ...", Chicago notes and bibliography and
MLA "Family, Given, and Given Family. “Title.” ..." and biblatex "Given Family
and Given Family. “Title”. In: ...". The year is the only one printed after the
title.
"""

from __future__ import annotations

import re

from ._bylines import read_byline
from ._style_entries import MAX_ENTRY, container_year, quoted_title, style_record

NAME = "quoted-title"
VERSION = "1"
ORDER = 920
STRUCTURAL = True
BYLINE_ONLY = True

_BYLINE_END = re.compile(r"[.,:]?\s+$")


def parse_fields(entry: str) -> dict | None:
    if len(entry) > MAX_ENTRY or entry != entry.strip() or "\n" in entry:
        return None
    quoted = quoted_title(entry)
    if quoted is None:
        return None
    opening, title, after = quoted
    byline_end = _BYLINE_END.search(entry[:opening])
    if byline_end is None or byline_end.start() == 0:
        return None
    end = byline_end.start()
    # The stop before the title may belong to a trailing initial or "al.".
    byline = (read_byline(entry, end + 1) if entry[end] == "." else None) or read_byline(entry, end)
    year = container_year(entry, after)
    if byline is None or year is None:
        return None
    return style_record(entry, NAME, VERSION, byline, title, year)
