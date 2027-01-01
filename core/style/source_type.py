# core/style/source_type.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The kind of source whose style rules apply to a reference.

Parse calls every entry with a DOI or a PMID an article, which is what Resolve
needs to look it up.  A book or a chapter with a DOI must still be checked
against the book rules, so the style axis reads the printed entry again.  Only
a closed book shape changes the kind: an edition, an ISBN, an imprint alone
after the title, or a chapter in an edited book.
"""
from __future__ import annotations

import re

_LINK = re.compile(r"(?:\bdoi:\s*)?(?:https?://\S+|\b10\.\d{4,9}/\S+)", re.IGNORECASE)
_JOURNAL_UNIT = re.compile(
    r"\b\d+\s*\(\s*\d+\s*\)|\b\d{4}\s*;\s*\d+|\b\d+\s*:\s*\d+|\b(?:vol|no)\.\s*\d+", re.IGNORECASE)
_EDITION = re.compile(r"\b\d+(?:st|nd|rd|th)\s+ed(?:\.|n\b|ition\b)", re.IGNORECASE)
_DATE = re.compile(r"\(?\b(?:1[5-9]\d{2}|20\d{2})[a-z]?\b\)?")
_PUBLISHER = (
    r"(?:Press|Publish(?:er|ers|ing)|Editore|Edizioni|Verlag|Wiley|Springer|Elsevier|"
    r"Routledge|Norton|Sage|SAGE|McGraw[- ]Hill|Books)"
)
# "Harvard University Press", "New York: Springer", "John Wiley & Sons".
_IMPRINT = re.compile(
    r"(?:[^\W\d_][^:.]{1,40}:\s*)?(?:[^\W\d_][\w'’-]*\s+(?:&\s+|and\s+)?){0,5}"
    + _PUBLISHER + r"(?:\s+(?:&|and)\s+Sons|\s+(?:Nature|Verlag|International|Publishing|Education))?"
)
# Journals whose name ends like a publisher's: "Learned Publishing". A press
# named after its journal is not one: "Monthly Review Press".
_JOURNAL_NAME = re.compile(
    r"\b(?:(?:journal|review|quarterly|annals|bulletin|magazine)\b(?!\s+(?:Press|Books|Publish))"
    r"|(?:learned|scholarly|electronic|desktop) publishing\b)", re.IGNORECASE)
_EDITED = re.compile(r"\bIn\b:?\s.*(?:\bed(?:s)?\b\.?|\beditors?\b|\bedited by\b)", re.IGNORECASE | re.DOTALL)
_PROCEEDINGS = re.compile(
    r"\b(?:proceedings|proc|conference|symposium|workshop|lecture notes|lncs)\b", re.IGNORECASE)


def style_source_type(ref: dict) -> str:
    """The source type whose style rules apply to *ref*."""
    source_type = ref.get("source_type") or "unknown"
    entry, title = ref.get("raw_entry") or "", ref.get("title") or ""
    if source_type != "article" or not (ref.get("doi") or ref.get("pmid")):
        return source_type
    start = entry.find(title) if title else -1
    if start < 0:
        return source_type
    rest = _LINK.sub(" ", entry[start + len(title):])
    if _JOURNAL_UNIT.search(rest) or _PROCEEDINGS.search(rest):
        return source_type
    if ref.get("isbn") or _EDITION.search(rest):
        return "book"
    if _EDITED.search(rest) and re.search(rf"\b{_PUBLISHER}\b", rest):
        return "book"
    imprint = re.sub(r"\s+", " ", _DATE.sub(" ", rest)).strip(" .,;:()")
    if _JOURNAL_NAME.search(imprint):
        return source_type
    return "book" if _IMPRINT.fullmatch(imprint) else source_type


def without_trailing_link(entry: str) -> str:
    """The entry without the DOI or URL printed after its last element."""
    return re.sub(rf"{_LINK.pattern}\s*$", "", entry, flags=re.IGNORECASE)
