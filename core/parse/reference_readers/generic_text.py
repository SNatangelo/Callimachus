# core/parse/reference_readers/generic_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit last-resort field reader backed by current deterministic heuristics."""

from __future__ import annotations

import re

try:
    from core.parse.biblio.doi_wraps import decode_doi_escapes
except ImportError:  # direct execution fallback
    from biblio.doi_wraps import decode_doi_escapes

NAME = "generic-text"
VERSION = "1"
ORDER = 1000
GENERIC = True
STRUCTURAL = False

# APA 7 prints ". . ." or "..." before the last of 21 or more authors; only there,
# closed by "Family, I. (year)", is it read as the one character "\u2026".
_AUTHOR_GAP = re.compile(
    r"(?<=\.,\s)(?:\.\s\.\s\.|\.\.\.)"
    r"(?=\s(?:&\s)?[^(),;:\d]{1,60},\s(?:[^\W\d_]\.[\s-]?){1,5}"
    r"(?:,\s(?:Jr|Sr|II|III|IV)\.?)?\s?\((?:(?:18|19|20|21)\d{2}|n\.d\.|in\spress)[^()]{0,30}\))")


def _field(value, entry, start, end, rule):
    return {"value": value, "spans": [{"start": start, "end": end,
                                       "raw_value": entry[start:end]}], "rule": rule}


def parse_fields(entry: str, *, chicago_hanging: bool = False) -> dict | None:
    try:
        from core.parse import parsing_common as pc
    except ImportError:
        import parsing_common as pc
    fields = {}
    # Call the heuristic directly: the public title extractor first consults
    # structural readers, and routing back through it would recurse here.
    title = pc._extract_title_heuristic(
        _AUTHOR_GAP.sub("\u2026", entry), chicago_hanging=chicago_hanging)
    if title:
        start = entry.find(title)
        if start >= 0 and entry.find(title, start + 1) < 0:
            fields["title"] = _field(title, entry, start, start + len(title),
                                     "generic-title-heuristic")
    # A closed numbered institutional report separates the report's embedded
    # year/number from its terminal publication year. Keep all fields grounded
    # in that same literal shape rather than inferring a year from the title.
    report = pc._CORPORATE_NUMBERED_REPORT_RE.fullmatch(entry)
    if report:
        fields["authors"] = _field(
            [report.group("authors")], entry, *report.span("authors"),
            "corporate-numbered-report",
        )
        fields["year"] = _field(
            int(report.group("year")), entry, *report.span("year"),
            "corporate-numbered-report",
        )
    doi_match = re.search(r"10\.\d{4,9}/\S+", entry)
    if doi_match:
        doi = pc._trim_citation_doi_wrappers(doi_match.group(0))
        end = doi_match.start() + len(doi)
        if end > doi_match.start():
            fields["doi"] = _field(decode_doi_escapes(doi), entry, doi_match.start(), end,
                                   "generic-doi-token")
    url_match = re.search(r"https?://[^\s)]+", entry, re.I)
    wrapped_url = pc._bounded_wrapped_citation_url(entry)
    if wrapped_url and (url_match is None or wrapped_url[1] <= url_match.start()):
        url, start, end, rule = wrapped_url
        fields["url"] = _field(url, entry, start, end, rule)
    elif url_match:
        url = url_match.group(0).rstrip(".,;]>»")
        end = url_match.start() + len(url)
        if end > url_match.start():
            fields["url"] = _field(url, entry, url_match.start(), end,
                                   "generic-url-token")
    if not fields:
        return None
    return {"reader": NAME, "version": VERSION, "status": "parsed",
            "fields": fields, "conflicts": []}
