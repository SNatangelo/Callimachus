# core/parse/reference_readers/semicolon_journal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Semicolon-separated author list with year-volume-pages journal tail."""

from __future__ import annotations

import re

from ._field_utils import author_fields, field, title_journal_boundaries

NAME = "semicolon-journal"
VERSION = "1"
ORDER = 20
STRUCTURAL = True
_AUTHOR = re.compile(r"[^;]+")
_INITIALS = r"(?:[A-Z]\.[-‐‑]?\s*)+"  # "C.-L." too
_AUTHOR_SHAPE = re.compile(
    r"\s*(?:[A-Z][\w'’-]+|[a-z][\w'’-]+(?:\s+[A-Z]?[a-z][\w'’-]+)*),"
    rf"\s*{_INITIALS}"
)
_TAIL_SOURCE = (
    r"(?P<year>(?:18|19|20|21)\d{2}),\s*"
    r"(?P<volume>\d{1,4}),\s*"
    r"(?P<locator_marker>No\.\s*)?"
    r"(?P<pages>(?:e?\d+|[A-Z]\d+)(?:\s*[–—−‐‑-]\s*(?:e?\d+|[A-Z]\d+))?)\.?"
    r"(?:\s+(?:https?://\S+|(?:doi\s*:\s*)?10\.\d{4,9}/\S+))?\s*$"
)
# The period-tolerant title below would make a failed match quadratic, so an entry
# without the year-volume-pages tail is refused by this linear scan first.
_TAIL = re.compile(r"\s" + _TAIL_SOURCE)
_ENTRY = re.compile(
    rf"^\s*(?P<authors>[A-Z][\w'’-]+,\s*{_INITIALS}"
    rf"(?:;\s*[A-Za-z][\w'’ -]+,\s*{_INITIALS})+)\s+"
    # A period inside the title ("U.S. data", "vs.") is not a cut by itself: the boundary
    # check below reads the title only when exactly one title/journal cut is proven, and
    # reports any other count as an ambiguity. A semicolon never belongs to the title:
    # it would be an unread author.
    r"(?P<title>[A-Z][^\r\n;]*?)\.\s+"
    r"(?P<journal>[A-Z][^\r\n]*?)\s+" + _TAIL_SOURCE
)
# A number right after a report-number label is a report number, not a year. A
# bare "Report" is a journal word ("Morbidity and Mortality Weekly Report 2020"),
# and a bare "No"/"Number" ends journal names ("Annu. Rep. Prog. Chem. No 2019").
# "Research Report 2105, 12, 45-67" has exactly that MMWR shape, so it stays read
# as a year; a 21xx year is flagged downstream as an impossible year.
_REPORT_NUMBER_LABEL = re.compile(
    r"(?i:\b(?:technical\s+report|tech\.?\s*rep\.?|report\s*(?:no\.?|number)))$"
)
_AUTHOR_LIKE_START = re.compile(r"[A-Z][\w'’-]+,\s*[A-Z]\.")
_START = re.compile(
    rf"^\s*[A-Z][\w'’-]+,\s*{_INITIALS}(?:;\s*"
    rf"[A-Za-z][\w'’ -]+,\s*{_INITIALS})+"
)


def starts_entry(line: str) -> bool:
    """Whether a physical line starts a semicolon-author journal entry."""
    return bool(_START.match(line))


def parse_fields(entry: str) -> dict | None:
    if _TAIL.search(entry) is None:
        return None
    match = _ENTRY.match(entry)
    if not match:
        return None
    if "." in match.group("title") and _AUTHOR_LIKE_START.match(match.group("title")):
        # "Amann, M.-C. A title": an author whose initials the list grammar could
        # not read, not a title.
        return None
    label = _REPORT_NUMBER_LABEL.search(match.group("journal").rstrip())
    report_number = label is not None
    if match.group("locator_marker") and not re.fullmatch(r"e\d+|\d{4,}", match.group("pages")):
        return None  # "No. 097401" is an article number, "No. 3" an issue
    authors_text = match.group("authors").strip()
    authors = list(_AUTHOR.finditer(authors_text))
    if len(authors) < 2 or any(not _AUTHOR_SHAPE.fullmatch(item.group(0)) for item in authors):
        return None
    author_offset = match.start("authors") + (len(match.group("authors")) - len(match.group("authors").lstrip()))
    fields = {
        "authors": author_fields(entry, [(item.group(0).strip(), author_offset + item.start() + len(item.group(0)) - len(item.group(0).lstrip()),
                                           author_offset + item.end() - (len(item.group(0)) - len(item.group(0).rstrip()))) for item in authors], NAME),
    }
    if not report_number:
        # The numbers after a report label are the report's, not a year/volume/pages.
        fields["year"] = field(int(match.group("year")), entry, *match.span("year"), NAME)
        fields["volume"] = field(match.group("volume"), entry, *match.span("volume"), NAME)
        fields["pages"] = field(match.group("pages"), entry, *match.span("pages"), NAME)
    first_name = authors[0].group(0).strip()
    surname = first_name.split(",", 1)[0]
    fields["first_author"] = field(surname, entry, author_offset + authors[0].start(),
                                    author_offset + authors[0].start() + len(surname),
                                    NAME + ":surname-before-comma")
    title_start = match.start("title")
    journal_end = match.end("journal")
    # A report label's own periods ("Tech. Rep.") are not title/series cuts.
    boundary_end = match.start("journal") + label.start() + 1 if label else journal_end
    boundaries = title_journal_boundaries(entry, title_start, boundary_end)
    if len(boundaries) != 1:
        if boundaries or title_journal_boundaries(entry, title_start, journal_end, valid_only=False):
            return {"reader": NAME, "version": VERSION, "status": "parsed",
                    "fields": fields,
                    "conflicts": [
                        {"field": "title", "reason": "ambiguous_title_journal_boundary"},
                        {"field": "journal", "reason": "ambiguous_title_journal_boundary"},
                    ]}
        return {"reader": NAME, "version": VERSION, "status": "ambiguous",
                "fields": {},
                "conflicts": [{"field": "title",
                               "reason": "unproven_title_journal_boundary"}]}
    title_end, journal_start = boundaries[0]
    if report_number:
        title_text = entry[title_start:title_end].rstrip()
        fields["title"] = field(title_text, entry, title_start, title_start + len(title_text), NAME)
        return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
    title_text = entry[title_start:title_end].rstrip()
    title_end = title_start + len(title_text)
    journal_raw = entry[journal_start:journal_end]
    journal_left_space = len(journal_raw) - len(journal_raw.lstrip())
    journal_text = journal_raw.strip()
    journal_start += journal_left_space
    journal_end = journal_start + len(journal_text)
    fields["title"] = field(title_text, entry, title_start, title_end, NAME)
    fields["journal"] = field(journal_text, entry, journal_start, journal_end, NAME)
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
