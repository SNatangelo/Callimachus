# core/parse/reference_readers/lncs_chapter.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""LNCS/Springer "Surname, I., Surname, I.: Title. In: Container ... (Year)".

The reader claims an entry only when it has exactly one reading: a comma-joined
"Surname, Initials" author list closed by a colon, one title sentence, one
" In: " container tail, and a terminal parenthesized year (optionally followed
by one URL or DOI token). The container is the book or proceedings; the title
is always the contribution's, never the container's. Anything else abstains
(``None``). Every quantifier is bounded by a literal delimiter (no possessive
quantifiers or atomic groups, Python 3.9); an entry longer than ``_MAX_ENTRY``
characters is no single citation and abstains, which bounds the lazy title scan.

A preprint, "Authors: Title. arXiv preprint arXiv:ID (Year)", is read too: the
arXiv identifier closes the title as "In:" does. "et al." may end either list.
"""

from __future__ import annotations

import re

from ._bylines import read_byline
from ._field_utils import author_fields, field
from ._style_entries import byline_fields, sentence_title, style_record

NAME = "lncs-chapter"
VERSION = "1"
ORDER = 35
STRUCTURAL = True

_PARTICLE = r"(?:(?:[Vv]an|[Vv]on|[Dd]e|[Dd]er|[Dd]en|[Dd]a|[Dd]i|[Dd]el|[Dd]la|[Ll]e|[Dd]u|[Tt]er)\s+)"
_SURNAME = rf"{_PARTICLE}*[A-ZÀ-Þ][\w'’]*(?:-[A-ZÀ-Þ][\w'’]*)?"
_INITIALS = r"[A-ZÀ-Þ]\.(?:\s?-?[A-ZÀ-Þ]\.)*"
_AUTHOR = rf"{_SURNAME},\s+{_INITIALS}"
_HEAD = re.compile(
    rf"^\s*(?P<authors>{_AUTHOR}(?:,\s+{_AUTHOR})*)(?P<etal>,?\s+et\s+al\.)?:\s+"
    r"(?P<title>[A-Z0-9][^\r\n]*?)(?:\.|(?<=[?!]))\s+In:\s+(?P<rest>[^\r\n]+)$"
)
_AUTHOR_ITEM = re.compile(_AUTHOR)
_MAX_ENTRY = 2000
_ARXIV_ID = r"(?:\d{4}\.\d{4,5}|[a-z]+(?:-[a-z]+)?(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"
_PREPRINT_TAIL = re.compile(
    rf"\.?\s+(?:(?:arXiv\s+preprint\s+)?arXiv:\s?{_ARXIV_ID}(?:\s+\[[\w.-]+\])?|CoRR\s+abs/{_ARXIV_ID})"
    r"\s+\((?P<year>(?:18|19|20|21)\d{2})\)[.,]?"
    r"(?:\s+(?:https?://\S+|(?:doi\s*:\s*)?10\.\d{4,9}/\S+))?\s*$"
)
_COLON = re.compile(r":\s+(?=\S)")
_SECOND_IN = re.compile(r"[.?!]\s+In:\s")
_TERMINAL = re.compile(
    r"\s*\((?P<year>(?:18|19|20|21)\d{2})\)\.?"
    r"(?:\s+(?:https?://\S+|(?:doi\s*:\s*)?10\.\d{4,9}/\S+))?\s*$"
)
_PAGES = re.compile(
    r",\s+pp?\.\s*(?P<pages>(?:e?\d+|[A-Z]\d+)(?:\s*[–—−‐‑-]\s*(?:e?\d+|[A-Z]\d+))?)(?=[.,\s]|$)"
)


def _parse_preprint(entry: str) -> dict | None:
    colon = _COLON.search(entry)
    if colon is None or not entry[:colon.start()].endswith(".") or "\n" in entry:
        return None
    title = sentence_title(entry, colon.end())
    tail = _PREPRINT_TAIL.match(entry, title[1]) if title is not None else None
    byline = read_byline(entry, colon.start()) if tail is not None else None
    # "Family, Initials" only: other name orders are not this style.
    if byline is None or any("," not in name for name, _start, _end in byline.names):
        return None
    return style_record(entry, NAME, VERSION, byline, title, tail.span("year"))


def parse_fields(entry: str) -> dict | None:
    if len(entry) > _MAX_ENTRY:
        return None
    match = _HEAD.match(entry)
    if not match:
        return _parse_preprint(entry)
    rest = match.group("rest")
    rest_start = match.start("rest")
    terminal = _TERMINAL.search(rest)
    if terminal is None or terminal.start() == 0 or _SECOND_IN.search(rest):
        return None
    authors_text = match.group("authors")
    authors = list(_AUTHOR_ITEM.finditer(authors_text))
    if not authors or ", ".join(item.group(0) for item in authors) != re.sub(r",\s+", ", ", authors_text):
        return None
    offset = match.start("authors")
    fields = {
        # A list cut by "et al." is never a full one.
        "leading_authors" if match.group("etal") else "authors": author_fields(
            entry, [(item.group(0), offset + item.start(), offset + item.end()) for item in authors], NAME),
        "title": field(match.group("title"), entry, *match.span("title"), NAME),
        "year": field(int(terminal.group("year")), entry,
                      rest_start + terminal.start("year"), rest_start + terminal.end("year"), NAME),
    }
    pages = list(_PAGES.finditer(rest[:terminal.start()]))
    if len(pages) == 1:
        fields["pages"] = field(pages[0].group("pages"), entry,
                                rest_start + pages[0].start("pages"), rest_start + pages[0].end("pages"), NAME)
    first = authors[0].group(0)
    surname = first.split(",", 1)[0]
    fields["first_author"] = field(surname, entry, offset + authors[0].start(),
                                   offset + authors[0].start() + len(surname),
                                   NAME + ":surname-before-comma")
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
