# core/parse/reference_readers/quoted_chapter.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Quoted-title entries: MLA "Last, First. "Title." Container, ..., Year, pp. X-Y." and
Chicago author-date "Last, First, First Last, and First Last. Year. "Title." In Container, X-Y.
Place: Publisher.".

The contribution's title is the quoted text, never the container's. The reader claims an entry
only when the byline, the quoted title and the dated tail each have exactly one reading
(``None`` otherwise). Quantifiers are separated by literal delimiters (no possessive
quantifiers or atomic groups, Python 3.9); an entry longer than ``_MAX_ENTRY`` characters
is no single citation and abstains, which bounds the lazy container scan.
"""

from __future__ import annotations

import re

from ._field_utils import author_fields, field

NAME = "quoted-chapter"
VERSION = "2"
ORDER = 36
STRUCTURAL = True

_TOKEN = r"(?:[A-ZÀ-Þ][\w'’-]+|[A-ZÀ-Þ]\.)"
_NAME = rf"{_TOKEN}(?:\s{_TOKEN}){{0,3}}"
_YEAR = r"(?:18|19|20|21)\d{2}"
_YEAR_TOKEN = re.compile(rf"(?<!\d){_YEAR}(?!\d)")
_URL = r"(?:https?://\S+|(?:doi\s*:\s*)?10\.\d{4,9}/\S+)"
_PAGES = r"(?:e?\d+|[A-Z]\d+)(?:\s*[–—−‐‑-]\s*(?:e?\d+|[A-Z]\d+))?"
# "Last, First" then further authors in given-name-first order, "et al" last.
_BYLINE = (
    rf"(?P<byline>{_TOKEN}(?:\s{_TOKEN}){{0,1}},\s{_NAME}"
    rf"(?:,\s(?:and\s)?{_NAME})*(?:,\s(?:and\s)?et\sal)?)"
)
_QUOTED = r"(?P<q>[\"“])(?P<title>[^\"“”\r\n]+?)(?:[.,](?=[\"”])|(?<=[?!]))(?:[\"”])"
_MLA = re.compile(
    rf"^\s*{_BYLINE}(?:\.|(?<=\.))\s+{_QUOTED}\s+"
    r"(?P<container>[A-Z][^\"“”\r\n]*?),\s*"
    rf"(?P<year>{_YEAR})(?:,\s*pp?\.\s*(?P<pages>{_PAGES}))?\.?"
    rf"(?:\s+{_URL})?\s*$"
)
_CHICAGO = re.compile(
    rf"^\s*{_BYLINE}(?:\.|(?<=\.))\s+(?P<year>{_YEAR})[a-z]?\.\s+{_QUOTED}\s+"
    r"In\s+(?P<container>[A-Z][^\"“”\r\n]*?),\s*"
    rf"(?P<pages>{_PAGES})\.\s+(?P<imprint>[A-Z][^:\r\n]*?:\s*[^\r\n]*?)"
    rf"(?:\.|(?<=\.))?(?:\s+{_URL})?\s*$"
)
_FIRST = re.compile(rf"(?P<surname>{_TOKEN}(?:\s{_TOKEN})?),\s(?P<given>{_NAME})")
_NEXT = re.compile(rf",\s(?:and\s)?(?P<name>{_NAME})")
_ET_AL = re.compile(r",\s(?:and\s)?et\sal$")
_MAX_ENTRY = 2000
_INITIAL = re.compile(r"^[A-ZÀ-Þ]\.?$")
_SUFFIX = re.compile(r"^(?:Jr|Sr|II|III|IV)\.?$")
# Chicago: a "N. Capital" after the container is the page/imprint boundary.
_CHICAGO_PAGE_BREAK = re.compile(rf",\s*{_PAGES}\.\s+[A-Z]")


def _byline_fields(entry: str, match: re.Match) -> dict | None:
    """Authors and first author from a closed byline.

    ``None`` when the byline does not close; ``{}`` when it closes but has two
    readings: the entry's title, year and pages are still read, its authors are not.
    """
    byline = match.group("byline")
    offset = match.start("byline")
    et_al = _ET_AL.search(byline)
    text = byline[:et_al.start()] if et_al else byline
    first = _FIRST.match(text)
    if first is None:
        return None
    names = [(first.group(0), first.start(), first.end())]
    position = first.end()
    while True:
        following = _NEXT.match(text, position)
        if following is None:
            break
        names.append((following.group("name"), following.start("name"), following.end("name")))
        position = following.end()
    if position != len(text):
        return None
    surname = first.group("surname")
    # A byline with two readings is no byline: "John Smith, Jane Doe" (given-first
    # names), "J. Smith, J. Doe", "Smith, J., Doe, A." (a one-token later name is
    # a surname or an initial cut from its author), "King, Martin Luther, Jr.".
    if any(_INITIAL.match(token) for token in surname.split()):
        return {}
    if len(surname.split()) > 1 and len(first.group("given").split()) > 1:
        return {}
    for name, _, _ in names[1:]:
        if len(name.split()) < 2 or _SUFFIX.match(name.split()[-1]):
            return {}
    fields = {"first_author": field(
        surname, entry, offset + first.start("surname"), offset + first.end("surname"),
        NAME + ":surname-before-comma")}
    # An "et al" byline is an incomplete list.
    fields["leading_authors" if et_al else "authors"] = author_fields(
        entry, [(name, offset + start, offset + end) for name, start, end in names], NAME)
    return fields


def parse_fields(entry: str) -> dict | None:
    if len(entry) > _MAX_ENTRY:
        return None
    match = _MLA.match(entry)
    expected_years = 1
    if match is None:
        match = _CHICAGO.match(entry)
        expected_years = 0
        if match is None:
            return None
        if len(_CHICAGO_PAGE_BREAK.findall(entry, match.start("container"))) != 1:
            return None  # more than one place where the pages could end the container
    # The dated tail has one reading: MLA's year sits after the container, Chicago's before
    # the quote, so a further year token after the quote is a competing reading.
    after_title = re.sub(_URL, " ", entry[match.end("title"):])
    if len(_YEAR_TOKEN.findall(after_title)) != expected_years:
        return None
    byline = _byline_fields(entry, match)
    title = match.group("title")
    if byline is None or not title.strip():
        return None
    title_start = match.start("title") + len(title) - len(title.lstrip())
    title = title.strip()
    fields = dict(byline)
    fields["title"] = field(title, entry, title_start, title_start + len(title), NAME)
    fields["year"] = field(int(match.group("year")), entry, *match.span("year"), NAME)
    if match.group("pages"):
        fields["pages"] = field(match.group("pages"), entry, *match.span("pages"), NAME)
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
