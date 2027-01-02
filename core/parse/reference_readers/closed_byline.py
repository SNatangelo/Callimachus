# core/parse/reference_readers/closed_byline.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed ML/ACL-style "Given Family, ..., and Given Family. Title. In Venue, YEAR."

The reader claims an entry only when the whole entry has exactly one reading:
a given-name-first byline, one title sentence, a venue, and a single terminal
year, optionally followed by one URL or DOI token. The venue may be missing
("Title. YEAR."), and is then not reported. Any competing boundary,
unrecognized name shape, extra year, or loose venue tail abstains (``None``).
"""

from __future__ import annotations

import re

from ._bylines import given_first_byline, given_first_surname
from ._field_utils import author_fields, field

NAME = "closed-byline"
VERSION = "2"
ORDER = 900
STRUCTURAL = True

_TAIL = re.compile(
    r"(?P<stop>[,.])\s(?P<year>(?:18|19|20|21)\d{2})\."
    r"(?:\s(?:https?://\S+|(?i:doi):\s?10\.\d{4,9}/\S+|10\.\d{4,9}/\S+))?$"
)
_YEAR_TOKEN = re.compile(r"(?<!\d)(?:1[5-9]|20)\d{2}(?!\d)")
_TERMINATOR = re.compile(r"(?P<stop>[?!]\.?|\.)\s(?=\S)")
_VENUE_ABBREVIATION = re.compile(r"(?:^|\s)[A-Z][a-z]{0,5}$")
_LOOSE_VENUE = re.compile(r"[,;]|\bpp?\.|\bvol\.|\d+\s*[–—−-]\s*\d+")
# "Title. YEAR." is ambiguous when the text before the year ends in a label
# ("(2nd ed.)", "[Computer software]"), names a preprint, holds a volume and
# page, or reads as a container on its own.
_NOT_ONLY_A_TITLE = re.compile(
    r"[)\]]$|(?i:\barxiv\b|\bpreprint\b)|\d\s*[,:(]\s*\d"
    r"|^(?:In:|(?:In\s)?(?:Proceedings|Proc\.)|Journal|Transactions|Annals)\s"
)
# A year-only tail without "In " is a journal only when it reads as neither a
# publisher ("Place: Publisher", "... Press") nor a document genre (thesis,
# report, manual). Capitalized "Report" needs a genre qualifier so journal
# titles such as "... Weekly Report" stay journals.
_NON_JOURNAL_VENUE = re.compile(
    r":\s|\b(?:Press|Publishing|Publishers?|Publications|Books|Classics|Verlag"
    r"|Editions|(?i:thesis|dissertation|manual|handbook|monograph|white\s+paper)"
    r"|report|(?:Technical|Tech\.|Research|Annual|Internal|Working|Final)\s+Report)\b"
)


def _title_and_venue(entry: str, start: int, end: int):
    """Return (title_end, venue_start, venue_kind) for the unique title boundary."""
    rest = entry[start:end]
    stops = list(_TERMINATOR.finditer(rest))
    anchored = [stop for stop in stops if rest.startswith("In ", stop.end())]
    if len(anchored) > 1:
        return None
    if anchored:
        stop = anchored[0]
        position = stops.index(stop)
        # A question or exclamation mark before the anchor belongs to the title.
        if any("." in inner.group("stop") for inner in stops[:position]):
            return None
        venue_start, kind = stop.end() + 3, "booktitle"
        for inner in stops[position + 1:]:
            if inner.group("stop") != "." or not _VENUE_ABBREVIATION.search(rest[:inner.start()]):
                return None
    elif len(stops) == 1:
        stop = stops[0]
        venue_start, kind = stop.end(), "journal"
    else:
        return None
    title_end = stop.start() + (1 if stop.group("stop")[0] in "?!" else 0)
    return start + title_end, start + venue_start, kind


def parse_fields(entry: str) -> dict | None:
    tail = _TAIL.search(entry)
    if not tail or entry != entry.strip() or "\n" in entry:
        return None
    body_end = tail.start()
    if _YEAR_TOKEN.search(entry, 0, body_end):
        return None
    bylines = [(end, reading) for end in range(1, body_end)
               if entry.startswith(". ", end)
               for reading in [given_first_byline(entry, end)] if reading is not None]
    if len(bylines) != 1:
        return None
    byline_end, (names, truncated) = bylines[0]
    title_start = byline_end + 2
    fields = {"year": field(int(tail.group("year")), entry, *tail.span("year"), NAME)}
    if tail.group("stop") == ".":  # "Title. YEAR." prints no venue
        title_end = body_end
        only = entry[title_start:title_end]
        # One or two words may as well be a venue or another author.
        if _TERMINATOR.search(only) or len(only.split()) < 3 or _NOT_ONLY_A_TITLE.search(only):
            return None
    else:
        boundary = _title_and_venue(entry, title_start, body_end)
        if boundary is None:
            return None
        title_end, venue_start, venue_kind = boundary
        venue = entry[venue_start:body_end]
        if not venue.strip() or venue != venue.strip() or _LOOSE_VENUE.search(venue):
            return None
        if venue_kind == "journal" and (
                _NON_JOURNAL_VENUE.search(venue)
                or venue.casefold() in {name.casefold() for name, _s, _e in names}):
            return None
        fields[venue_kind] = field(venue, entry, venue_start, body_end, NAME)
    title = entry[title_start:title_end]
    if not title.strip() or title != title.strip():
        return None
    fields["title"] = field(title, entry, title_start, title_end, NAME)
    fields["leading_authors" if truncated else "authors"] = author_fields(entry, names, NAME)
    first, first_start, _first_end = names[0]
    surname = given_first_surname(first)[1]
    if surname is not None:
        surname_start = first_start + len(first) - len(surname)
        fields["first_author"] = field(surname, entry, surname_start,
                                       surname_start + len(surname),
                                       NAME + ":surname-after-given-names")
    return {"reader": NAME, "version": VERSION, "status": "parsed",
            "fields": fields, "conflicts": []}
