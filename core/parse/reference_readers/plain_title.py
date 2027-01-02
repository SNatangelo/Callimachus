# core/parse/reference_readers/plain_title.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Entries whose authors are followed by a full stop and an unquoted title.

NeurIPS and ICML "Given Family and Given Family. Title. In Venue, pages X-Y,
YEAR.", MLA and Chicago books "Family, Given. Title. Publisher, YEAR.", Nature
"Family, I. & Family, I. Title. Journal 1, 2-3 (YEAR)." and Vancouver or AMA
"Family AB, Family C. Title. ...; YEAR.". IEEE books close the authors with a
comma. A full stop also ends initials, so only one boundary may give a list of
persons, and the year must stand in a printed date position.
"""

from __future__ import annotations

import re

from ._bylines import Byline, read_byline
from ._cut_journal import journal_follows
from ._style_entries import MAX_ENTRY, byline_fields, container_year, sentence_title, style_record

NAME = "plain-title"
VERSION = "1"
ORDER = 940
STRUCTURAL = True
BYLINE_ONLY = True

_STOP = re.compile(r"\.\s+(?=\S)")
_COMMA = re.compile(r",\s+(?=\S)")
_INITIAL_LED = re.compile(r"[^\W\d_]\.")
_LOWER_WORD = re.compile(r"\s[^\W\d_A-Z][^\W\d_]{3,}")
_OPEN_LIST = re.compile(r"(?:et\sal|and\sothers)\b")
_COMPACT_NAME = re.compile(r"\s[^\W\d_]{1,3}(?:-[^\W\d_])?$")
# ", YEAR", "(YEAR", "; YEAR", "online YEAR" or ". YEAR:" and ". YEAR;".
_DATE_POSITION = re.compile(
    r"(?:[,(;]\s?|\b(?:Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec)[a-z]{0,6}\.?\s|\bonline\s)$"
)


def _is_compact(byline: Byline) -> bool:
    return all(_COMPACT_NAME.search(name) and "," not in name for name, _start, _end in byline.names)


def _boundary(entry: str) -> tuple[Byline, int] | None:
    """The longest author list closed by a full stop, and the title's start.

    "Family, I. & Family, I. Title" holds a list at each initial; a longer one
    only exists when every word before its end is a person.
    """
    found: list[tuple[Byline, int]] = []
    for stop in _STOP.finditer(entry):
        if _OPEN_LIST.match(entry, stop.end()):
            continue  # "Smith J. et al.: Title": the list goes on
        for end in (stop.start(), stop.start() + 1):  # "Smith, J." owns its stop
            byline = read_byline(entry, end)
            if byline is None or not (byline.conjoined or _is_compact(byline)):
                continue
            # "and Andrew Y. Ng.Title": after given-first names the stop of an
            # initial is inside a name, never the end of the list.
            if end == stop.start() or byline.truncated or "," in byline.names[-1][0]:
                found.append((byline, stop.end()))
                break
    if found:
        # "Smith, J. A. thaliana genomes": the last initial opens the title.
        return None if len(found) > 1 and entry[found[-1][1]].islower() else found[-1]
    # "I. Family and I. Family, Title": the final "and" closes the list; a
    # single author needs a next clause that cannot be another name.
    for comma in _COMMA.finditer(entry):
        byline = read_byline(entry, comma.start())
        if (byline is not None and byline.conjoined
                and all(_INITIAL_LED.match(name) for name, _start, _end in byline.names)
                and (len(byline.names) > 1
                     or _LOWER_WORD.search(re.split(r"[.,]", entry[comma.end():], maxsplit=1)[0]))):
            return byline, comma.end()
    return None


def _authors_and_rest(entry: str) -> tuple[Byline, int] | None:
    if (len(entry) > MAX_ENTRY or entry != entry.strip() or "\n" in entry
            or any(mark in entry for mark in "“”\"")):
        return None
    return _boundary(entry)


def titleless_byline(entry: str) -> dict | None:
    """The authors of "Smith J, Jones K. Energy Environ. Sci. 412, 45-67 (2010)"."""
    boundary = _authors_and_rest(entry)
    if boundary is None or not journal_follows(entry, boundary[0].names[-1][2], boundary[1]):
        return None
    return byline_fields(entry, boundary[0], NAME)


def parse_fields(entry: str) -> dict | None:
    boundary = _authors_and_rest(entry)
    if boundary is None:
        return None
    byline, title_start = boundary
    title = sentence_title(entry, title_start)
    year = container_year(entry, title[1]) if title is not None else None
    if year is None:
        return None
    before, after = entry[title[1]:year[0]], entry[year[1]:]
    if not _DATE_POSITION.search(before):
        # "Title. Venue. YEAR." is also how a BibTeX record is rendered, with
        # evidence of its own; only the compact styles date an entry that way,
        # or right after the journal ("JAMA 2026;335:717").
        if not (_is_compact(byline) and (before.endswith(". ") or re.search(r"\w\)?\s$", before)
                                         and re.match(r";|\.(?:\s|$)", after))):
            return None
    if not after or after[0] not in ".,;:) ":
        return None
    return style_record(entry, NAME, VERSION, byline, title, year)
