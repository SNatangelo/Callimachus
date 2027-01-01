# core/parse/reference_readers/dated_book.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Personal author-year book entries with an explicit place-publisher tail."""

from __future__ import annotations

import re

from core.parse.name_chars import UPPER

from ._field_utils import author_fields, field
from ._style_entries import book_title_end

NAME = "dated-book"
VERSION = "1"
ORDER = 30
STRUCTURAL = True
_ENTRY = re.compile(
    rf"^\s*(?P<authors>[{UPPER}][\w'’-]+,\s*[{UPPER}][\w'’.-]+(?:"
    rf"(?:\s+[{UPPER}][\w'’.-]+)?(?:;\s*[{UPPER}][\w'’-]+,\s*[{UPPER}][\w'’.-]+)*)?)"
    r"\s+(?P<year>(?:18|19|20|21)\d{2})\s+(?P<title>[A-Z][^\r\n]*?)\.\s+"
    r"(?P<place>[A-Z][^:\r\n]+):\s*(?P<publisher>[^.\r\n]+)\.?"
    r"(?:\s+(?:https?://\S+|(?:doi\s*:\s*)?10\.\d{4,9}/\S+))?\s*$"
)
_AUTHOR = re.compile(rf"[{UPPER}][\w'’-]+,\s*[{UPPER}][\w'’.-]+(?:\s+[{UPPER}][\w'’.-]+)?")


# A "Journal volume(issue):pages" tail is a journal citation, not an imprint:
# "Cultural Anthropology 20(3):362-387" has no place and no publisher.
_LOCATOR_ONLY_RE = re.compile(r"[A-Za-z]?\d+(?:\s*[–—−‐‑-]\s*[A-Za-z]?\d+)?")
_JOURNAL_VOLUME_RE = re.compile(
    r"(?P<journal>[A-Z][^\d:]*?)\s+(?P<volume>\d{1,4})(?:\((?P<issue>[^)\s]+)\))?")
_PLACE_ABBREVIATION_RE = re.compile(r"\b(?:St|Mt|Ft|Ste)$")


def _journal_fields(entry: str, match: re.Match) -> dict | None:
    """Journal, volume, issue and pages when the "imprint" is a journal tail."""
    place_start = match.start("place")
    tail = _JOURNAL_VOLUME_RE.fullmatch(match.group("place"))
    if tail is None or not _LOCATOR_ONLY_RE.fullmatch(match.group("publisher").strip()):
        return None
    fields = {
        "journal": field(tail.group("journal"), entry, place_start + tail.start("journal"),
                         place_start + tail.end("journal"), NAME + ":journal-tail"),
        "volume": field(tail.group("volume"), entry, place_start + tail.start("volume"),
                        place_start + tail.end("volume"), NAME + ":journal-tail"),
        "pages": field(match.group("publisher").strip(), entry, *match.span("publisher"),
                       NAME + ":journal-tail"),
    }
    if tail.group("issue"):
        fields["issue"] = field(tail.group("issue"), entry, place_start + tail.start("issue"),
                                place_start + tail.end("issue"), NAME + ":journal-tail")
    return fields


def _imprint_spans(entry: str, match: re.Match) -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]] | None:
    """Title, place and publisher spans, or None when the imprint is not proven.

    The lazy title stops at the first period, so a title with its own sentence
    ("Humanitarian Reason. A Moral History of the Present. Berkeley: ...") puts
    the rest of the title into the place.  A place holding a sentence stop is
    split at the last one when the word before it is not an abbreviation of a
    place name ("St. Louis"); otherwise the entry is left unread.
    """
    place_start, place_end = match.span("place")
    place = match.group("place")
    title_start, title_end = match.span("title")
    sentence = list(re.finditer(r"\.\s+(?=[A-Z])", place))
    if sentence:
        stop = sentence[-1]
        if _PLACE_ABBREVIATION_RE.search(entry[title_start:place_start + stop.start()]):
            return None
        # "Title. In Collected Essays, edited by ...: Place": the container
        # sentence is not part of the title, which ends at its first stop.
        if not place.startswith("In "):
            title_end = place_start + stop.start()
        place_start = place_start + stop.end()
    return (title_start, title_end), (place_start, place_end), match.span("publisher")


def parse_fields(entry: str) -> dict | None:
    match = _ENTRY.match(entry)
    if not match:
        return None
    journal_tail = _journal_fields(entry, match)
    spans = _imprint_spans(entry, match) if journal_tail is None else None
    if spans is None and journal_tail is None:
        return None
    title_span = match.span("title") if spans is None else spans[0]
    short_end = book_title_end(entry, *title_span)
    authors_text = match.group("authors").strip()
    authors = list(_AUTHOR.finditer(authors_text))
    if not authors or "; ".join(m.group(0) for m in authors).casefold() != authors_text.casefold():
        return None
    offset = match.start("authors") + len(match.group("authors")) - len(match.group("authors").lstrip())
    fields = {
        "authors": author_fields(entry, [(m.group(0), offset + m.start(), offset + m.end()) for m in authors], NAME),
        "title": field(entry[title_span[0]:short_end], entry, title_span[0], short_end, NAME),
        "year": field(int(match.group("year")), entry, *match.span("year"), NAME),
    }
    if journal_tail is not None:
        fields.update(journal_tail)
    else:
        place_span, publisher_span = spans[1], spans[2]
        fields["place"] = field(entry[slice(*place_span)], entry, *place_span, NAME)
        fields["publisher"] = field(entry[slice(*publisher_span)], entry, *publisher_span, NAME)
    # A chapter/contribution citation can carry an author-adjacent year and a
    # terminal imprint, while the intervening text includes its containing
    # volume, editor credit, and page range. The book reader cannot separate
    # those titles safely, but the author, year, and imprint anchors remain
    # independently source-spanned.
    title_text = entry[slice(*title_span)]
    if (re.search(r"\bedited by\b", title_text, re.I)
            and re.search(r"\b\d+\s*[–—−‐‑-]\s*\d+\s*$", title_text)):
        fields.pop("title", None)
    # The comma before the given name makes the surname boundary explicit.
    first = authors[0]
    surname = first.group(0).split(",", 1)[0]
    fields["first_author"] = field(surname, entry, offset + first.start(),
                                    offset + first.start() + len(surname), NAME + ":surname-before-comma")
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
