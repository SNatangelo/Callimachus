# core/parse/reference_readers/undotted_year.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author-date entries with no full stop between the year and the title.

"Family, Given 2019 “Title.” Journal ..." and "Family, Given, and Given Family
2019 Title. Place: Publisher.", also with editors ("..., eds. 2010 Title") or an
organisation ("Name (ABC) 2024 “Title.”") in front of the year. The title is the
quoted text, or the text that the place and publisher close. Editors are never
authors, and an organisation or a list that is not proven gives no authors.
"""

from __future__ import annotations

import re

from core.parse.name_chars import UPPER
from core.parse.word_lists import any_of, word_list

from . import dated_book
from ._bylines import _PARTICLES, read_byline
from ._field_utils import author_fields, field
from ._style_entries import MAX_ENTRY, YEAR, book_title_end, byline_fields, quoted_title

NAME = "undotted-year"
VERSION = "1"
ORDER = 33
STRUCTURAL = True

_PEOPLE = re.compile(
    rf"(?P<head>[{UPPER}][\w'’-]+(?:\s[\w'’-]+){{0,2}},\s[^\d“”\"‘()\[\]:;?!]{{1,150}}?)"
    rf"\s(?P<year>{YEAR})[a-z]?\s(?=\S)")
_ORGANISATION = re.compile(
    rf"(?P<head>(?:[{UPPER}][^\d“”\"‘()\[\]:;?!.]{{2,120}}\s\([{UPPER}]{{2,10}}\))|[{UPPER}]{{3,8}})"
    rf"\s(?P<year>{YEAR})[a-z]?\s(?=\S)")
# "Chapter, edited by X, 1-20." lacks its "In": where the chapter's own title ends
# is then certain only for "Introduction to <book>".
_EDITED_PART = re.compile(r",\sedited\sby\s[^\r\n]*?,\s\d+\s?[–—−‐‑-]\s?\d+")
_EDITORS = re.compile(r",\seds?\.$")
# One inverted name, alone or before ", and ...": what a list opens with even
# when the rest of it is not read ("..., and Family, Given").
_OPENS_AS_PERSON = re.compile(
    rf"[{UPPER}][\w'’-]+(?:\s[{UPPER}][\w'’-]+)?,\s[{UPPER}][\w'’-]*\.?(?:\s[{UPPER}]\.)*"
    rf"(?:\s[{UPPER}][\w'’-]+)?(?:$|,\sand\s)")
_PLACE_OPENERS = any_of(word_list("reference_words", "shortened_words_that_open_a_place"))
_NAME_MARKS = frozenset(word_list("reference_words", "marks_in_a_list_of_names"))
_IMPRINT = re.compile(
    rf"[.?!]\s(?:(?:{_PLACE_OPENERS})\.\s)?[{UPPER}][^:.?!\d]{{1,40}}"
    r"(?:(?:,?\s(?:[A-Z]\.){1,3})|,\s[A-Z][a-z]{1,5}\.)?:\s"
    r"(?:[A-Z]\.\s){0,3}[^.:\r\n]{2,90}\.?(?:\s(?:https?://\S+|(?:doi:\s?)?10\.\d{4,9}/\S+))?$")


def _is_list_of_names(head: str) -> bool:
    """Whether every word can stand in a list of names; a sentence cannot."""
    for token in head.split():
        word = token.rstrip(",")
        if word.endswith(".") and len(word.rstrip(".")) > 1 and word not in _NAME_MARKS:
            if not re.fullmatch(r"(?:[^\W\d_]\.-?)+", word):
                return False
        if not (word[:1].isupper() or word in _PARTICLES or word == "and" or word in _NAME_MARKS):
            return False
    return True


def _head(entry: str) -> tuple[re.Match, dict] | None:
    """The match up to the year and the author or editor fields it proves."""
    organisation = _ORGANISATION.match(entry)
    if organisation:
        return organisation, {}
    match = _PEOPLE.match(entry)
    if match is None or not _is_list_of_names(match.group("head")):
        return None
    head = match.group("head")
    marker = _EDITORS.search(head)
    end = marker.start() if marker else len(head)
    # The stop may belong to a trailing initial.
    byline = read_byline(entry, end)
    if byline is None:
        return (match, {}) if _OPENS_AS_PERSON.match(head[:end]) else None
    if marker:
        if byline.truncated:
            return match, {}
        return match, {"editors": author_fields(entry, byline.names, NAME)}
    return match, byline_fields(entry, byline, NAME)


def _title(entry: str, start: int) -> tuple[int, int] | None:
    if entry[start] in "“\"":
        quoted = quoted_title(entry)
        if quoted is None or quoted[0] != start:
            return None
        _mark, (title_start, title_end), after = quoted
        # "“Smart” Cities. ..." opens a title with a quoted word, not a quoted title.
        closed = entry[after - 2] in ".,?!" or entry[after:after + 1] == "."
        return (title_start, title_end) if closed else None
    if entry[start] in "‘'[":
        return None
    imprint = _IMPRINT.search(entry, start)
    if imprint is None:
        return None
    end = imprint.start() + (entry[imprint.start()] != ".")
    stop, end = end, book_title_end(entry, start, end)
    if (_EDITED_PART.match(entry, end, stop)
            and not entry.startswith("Introduction to ", start)):
        return None
    if ". In " in entry[start:end]:
        return None  # a second sentence or a container: not proven either way
    title = entry[start:end]
    if not any(char.isalpha() for char in title) or title != title.strip():
        return None
    return start, end


def parse_fields(entry: str) -> dict | None:
    if len(entry) > MAX_ENTRY or entry != entry.strip():
        return None
    if dated_book.parse_fields(entry) is not None:
        return None  # that reader proves the publisher and the place too, and may refuse the title
    found = _head(entry)
    if found is None:
        return None
    match, names = found
    title = _title(entry, match.end())
    if title is None:
        return None
    fields = dict(names)
    fields["title"] = field(entry[slice(*title)], entry, *title, NAME)
    fields["year"] = field(int(match.group("year")), entry, *match.span("year"), NAME)
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
