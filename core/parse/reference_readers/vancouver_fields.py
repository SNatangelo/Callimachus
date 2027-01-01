# core/parse/reference_readers/vancouver_fields.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Conservative Vancouver author-year journal entry reader."""

from __future__ import annotations

import re

from core.parse.citation_coordinates import extract_cited_coordinates
from core.parse.name_chars import LETTER

from ._field_utils import author_fields, field, title_journal_boundaries

NAME = "vancouver-fields"
VERSION = "1"
ORDER = 20
STRUCTURAL = True
_ENTRY = re.compile(
    rf"^\s*(?P<authors>[A-Z][{LETTER}'’-]+\s+[A-Z]{{1,4}}(?:-[A-Z]{{1,2}})?"
    rf"(?:,\s*[A-Z][{LETTER}'’-]+\s+[A-Z]{{1,4}}(?:-[A-Z]{{1,2}})?){{0,12}})"
    r"\s*\((?P<year>(?:18|19|20|21)\d{2})\)\s*"
    # Prefer the last sentence boundary that leaves a closed journal/volume/
    # page tuple. This preserves compound titles whose early sentence ends in
    # a word that could otherwise begin a permissive multiword journal match.
    r"(?P<title>[^\r\n]+)\.\s+"
    r"(?P<journal>[A-Z][A-Za-z0-9'’&-]*\.?(?:\s+[A-Za-z][A-Za-z0-9'’&-]*\.?){0,6})"
    r"\s+(?P<volume>\d{1,4})"
    r"(?:\((?P<issue>[^)]+)\))?\s*:\s*"
    r"(?P<pages>(?:e?\d+|[A-Za-z]\d+)(?:\s*[–—−‐‑-]\s*(?:e?\d+|[A-Za-z]\d+))?)\.?"
    r"(?:\s+(?:https?://\S+|(?:doi\s*:\s*)?10\.\d{4,9}/\S+))?\s*$"
)
_AUTHOR = re.compile(rf"[A-Z][{LETTER}'’-]+\s+[A-Z]{{1,4}}(?:-[A-Z]{{1,2}})?")
_START = re.compile(
    rf"^\s*[A-Z][{LETTER}'’-]+\s+[A-Z]{{1,4}}(?:-[A-Z]{{1,2}})?"
    rf"(?:,\s*[A-Z][{LETTER}'’-]+\s+[A-Z]{{1,4}}(?:-[A-Z]{{1,2}})?){{0,12}}"
    r"\s*\((?:18|19|20|21)\d{2}\)\s+"
)


def starts_entry(line: str) -> bool:
    """Whether a physical line starts a Vancouver author-year entry."""
    return bool(_START.match(line))


def parse_fields(entry: str) -> dict | None:
    match = _ENTRY.match(entry)
    if not match:
        return None
    # A syntactic split is not enough: an abbreviation period can be mistaken
    # for the title/journal boundary ("J. Clin. Oncol." -> journal "Oncol.").
    # Require the journal, volume, and locator spans to match one independently
    # recognized closed coordinate tuple in the raw entry.
    coordinates = extract_cited_coordinates(entry)
    by_kind = {}
    for item in coordinates:
        by_kind.setdefault(item.get("kind"), []).append(item)
    locator_kinds = ("article_page_range", "article_locator", "article_number", "elocator")
    containers = by_kind.get("container", [])
    volumes = by_kind.get("volume", [])
    locators = [item for kind in locator_kinds for item in by_kind.get(kind, [])]
    if len(containers) != 1 or len(volumes) != 1 or len(locators) != 1:
        return {"reader": NAME, "version": VERSION, "status": "ambiguous",
                "fields": {}, "conflicts": [{"field": "journal", "reason": "no_unique_closed_coordinate_tuple"}]}
    container, volume, locator = containers[0], volumes[0], locators[0]
    if not (container.get("rule_id") == volume.get("rule_id") == locator.get("rule_id")):
        return {"reader": NAME, "version": VERSION, "status": "ambiguous",
                "fields": {}, "conflicts": [{"field": "journal", "reason": "competing_coordinate_rules"}]}
    def coordinate_span(item):
        spans = item.get("spans") or []
        if len(spans) != 1:
            return None
        return spans[0].get("raw_start"), spans[0].get("raw_end")
    title_start, title_stop = match.span("title")
    journal_start, journal_end = match.span("journal")
    if coordinate_span(volume) != match.span("volume") or coordinate_span(locator) != match.span("pages"):
        return {"reader": NAME, "version": VERSION, "status": "ambiguous",
                "fields": {}, "conflicts": [{"field": "journal", "reason": "coordinate_span_mismatch"}]}
    if coordinate_span(container) != (journal_start, journal_end):
        # The regex took the last period as the title/journal cut, which can be
        # inside a dotted journal ("... adenocarcinoma. N. Engl. J. Med."), and
        # the coordinate extractor names only the tail of such a journal
        # ("J. Med").  Accept when the closed tuple still ends at the journal
        # and the one title/journal cut that survives both readings starts the
        # journal at or before the tuple's own start.
        cuts = title_journal_boundaries(entry, title_start, journal_end)
        container_start, container_end = coordinate_span(container)
        if (container_end not in (journal_end, journal_end - 1) or len(cuts) != 1
                or not cuts[0][1] <= container_start):
            return {"reader": NAME, "version": VERSION, "status": "ambiguous",
                    "fields": {}, "conflicts": [{"field": "journal", "reason": "coordinate_span_mismatch"}]}
        title_stop, journal_start = cuts[0]
    authors_text = match.group("authors")
    author_matches = list(_AUTHOR.finditer(authors_text))
    if not author_matches or ",".join(m.group(0) for m in author_matches).casefold() != re.sub(r"\s*,\s*", ",", authors_text).casefold():
        return None
    fields = {
        "authors": author_fields(entry, [(m.group(0), match.start("authors") + m.start(),
                                           match.start("authors") + m.end()) for m in author_matches], NAME),
        "title": field(entry[title_start:title_stop], entry, title_start, title_stop, NAME),
        "journal": field(entry[journal_start:journal_end], entry, journal_start, journal_end, NAME),
        "year": field(int(match.group("year")), entry, *match.span("year"), NAME),
        "volume": field(match.group("volume"), entry, *match.span("volume"), NAME),
        "pages": field(match.group("pages"), entry, *match.span("pages"), NAME),
    }
    first = author_matches[0]
    surname = first.group(0).split()[0]
    fields["first_author"] = field(surname, entry, match.start("authors") + first.start(),
                                    match.start("authors") + first.start() + len(surname),
                                    NAME + ":surname-before-initials")
    if match.group("issue"):
        fields["issue"] = field(match.group("issue"), entry, *match.span("issue"), NAME)
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
