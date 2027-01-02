# core/parse/reference_readers/astro_short.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Titleless astronomy/physics entries: ``Authors YYYY, Journal, volume, page``.

A&A, ApJ, MNRAS, AJ and PhRvD style lists omit the article title. The entry is
read only when the whole line is that tuple (an optional DOI may close it), so
the year, container, volume and page/article id each have a source span.
"""

from __future__ import annotations

import re

from ._field_utils import author_fields, field
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

NAME = "astro-short"
VERSION = "1"
ORDER = 25
STRUCTURAL = True
_PARTICLE = rf"(?:(?:{any_of(word_list('name_particles', 'astronomy_entries'))})\s+)?"
_INITIALS = r"(?:[A-Z]\.(?:(?:\s?-\s?|\s{0,2})[A-Z]\.)*)"
_PERSON = rf"{_PARTICLE}[A-Z][A-Za-zÀ-ÿ'’-]+,?\s+{_INITIALS}"
_COLLECTIVE = (r"[A-Z][A-Za-z0-9&-]*(?:\s+[A-Z][A-Za-z0-9&-]*){0,4}"
               rf"\s+(?:{any_of(word_list('author_words', 'last_word_of_a_group_in_astronomy'))})")
_SEPARATOR = re.compile(r"\s*(?:,\s*(?:(?:&|and)\s+)?|(?:&|and)\s+)")
_JOURNAL = r"[A-Z][A-Za-z&]*\.?(?:\s+[A-Z][A-Za-z&]*\.?){0,3}"
_LOCATOR = r"[A-Z]?\d{1,6}"
_DOI = r"(?:\s+(?:https?://\S+|(?:(?i:doi)\s*:\s*)?10\.\d{4,9}/\S+))"
_ENTRY = re.compile(
    rf"^\s*(?P<authors>{_COLLECTIVE}|{_PERSON}"
    rf"(?:(?:\s*,\s*(?:(?:&|and)\s+)?|\s+(?:&|and)\s+){_PERSON}){{0,49}})"
    r"(?:,?\s+et\s+al\.?)?,?\s+"
    r"(?P<year>(?:18|19|20|21)\d{2})[a-z]?,\s+"
    rf"(?P<journal>{_JOURNAL}),\s+"
    r"(?P<volume>\d{1,4}),\s+"
    rf"(?P<pages>{_LOCATOR}(?:\s*[–—−‐‑-]\s*{_LOCATOR})?)\.?"
    rf"(?:{_DOI}\.?)?\s*$"
)


def _author_spans(entry: str, start: int, end: int) -> list[tuple[str, int, int]] | None:
    """Split the byline into its names; any unread text between them abstains."""
    block = entry[start:end]
    if re.fullmatch(_COLLECTIVE, block):
        return [(block, start, end)]
    names = list(re.finditer(_PERSON, block))
    if not names or names[0].start() or names[-1].end() != len(block):
        return None
    for left, right in zip(names, names[1:]):
        if not _SEPARATOR.fullmatch(block[left.end():right.start()]):
            return None
    return [(m.group(0), start + m.start(), start + m.end()) for m in names]


def parse_fields(entry: str) -> dict | None:
    match = _ENTRY.match(entry)
    if not match:
        return None
    authors = _author_spans(entry, *match.span("authors"))
    if not authors:
        return None
    first, first_start, _first_end = authors[0]
    surname = first if len(authors) == 1 and re.fullmatch(_COLLECTIVE, first) else (
        re.match(rf"{_PARTICLE}[A-Z][A-Za-zÀ-ÿ'’-]+", first).group(0))
    fields = {
        "authors": author_fields(entry, authors, NAME),
        "first_author": field(surname, entry, first_start, first_start + len(surname),
                              NAME + ":byline-first-name"),
        "year": field(int(match.group("year")), entry, *match.span("year"), NAME),
        "journal": field(match.group("journal"), entry, *match.span("journal"), NAME),
        "volume": field(match.group("volume"), entry, *match.span("volume"), NAME),
        "pages": field(match.group("pages"), entry, *match.span("pages"), NAME),
    }
    return {"reader": NAME, "version": VERSION, "status": "parsed",
            "fields": fields, "conflicts": []}


def cited_coordinates(raw: str, fields: dict, make_coordinate) -> list[dict]:
    """Coordinate facts for the container, volume and locator this reader read.

    ``make_coordinate(kind, raw, start, end, rule)`` builds one coordinate. A
    field whose span no longer matches ``raw`` is withheld, never guessed.
    """
    out = []
    for name in ("journal", "volume", "pages"):
        item = fields.get(name)
        spans = (item or {}).get("spans") or ()
        if len(spans) != 1:
            return []
        start, end = spans[0]["start"], spans[0]["end"]
        value = raw[start:end]
        if value != spans[0]["raw_value"]:
            return []
        if name == "journal":
            kind = "container"
        elif name == "volume":
            kind = "volume"
        elif re.search(r"[–—−‐‑-]", value):
            kind = "article_page_range"
        elif value[:1].isalpha():
            kind = "elocator"
        else:
            kind = "article_locator"
        out.append(make_coordinate(kind, raw, start, end, NAME + ":" + name))
    return out
