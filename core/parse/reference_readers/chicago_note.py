# core/parse/reference_readers/chicago_note.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Full Chicago notes of books and chapters.

'Given Family, Title (Place: Publisher, YEAR), 45.' and 'Given Family, “Title,” in
Book, ed. Given Family (Place: Publisher, YEAR), 45.'. The publication facts in
parentheses close the entry and persons open it, so the title is what stands
between them, without the translator, editor or edition printed after it. A head
that could be cut in two places is not read.
"""

from __future__ import annotations

import re

from ._bylines import given_first_surname, read_byline
from ._field_utils import author_fields, field
from ._style_entries import MAX_ENTRY, YEAR, byline_fields

NAME = "chicago-note"
VERSION = "1"
ORDER = 39
STRUCTURAL = True

_NOTE = re.compile(
    r"^(?P<head>[^()\[\]]{3,900}?)\s"
    rf"\([A-Z][^():;\d]{{1,80}}:\s[^():;]{{2,120}},\s(?P<year>{YEAR})\)"
    # The pages or the volume and page the note points to, then at most an address.
    r"(?:,\s(?:(?:pp?|chap)\.\s?)?(?:\d{1,3}:)?(?:\d{1,5}|[ivxl]{1,7}\b)(?:\s?[-–—,]\s?\d{1,5})*n?)?"
    r"(?:,\s(?:https?://|doi:)\S+?)?\.?$"
)
_CHAPTER = re.compile(
    r"^(?P<byline>[^\"“”]{3,300}?),\s[\"“](?P<title>[^\"“”]{2,500}?)(?:,(?=[\"”]))?[\"”],?"
    r"\sin\s[^\"“”]{2,400}$"
)
# "Gabriel" or "Ursula K.", and the start of a title that lists: "Fast and Slow".
_GIVEN_NAME = re.compile(r"^[^\W\d_][\w'’-]*(?:\s[^\W\d_]\.)*$|^(?:[^\W\d_]\.\s?)+$")
_LISTED = re.compile(r"^(?:[^\W\d_][\w'’-]*,\s)*(?:[^\W\d_][\w'’-]*\s)?(?:and|&)\s")
_ET_AL = re.compile(r"\set\sal\.$")
_EDITORS = re.compile(r"eds?\.,\s")
# What a note prints between a book's title and its publication facts.
_CREDIT = re.compile(
    r",\s(?:(?:(?:ed|trans)\.\sand\s)?(?:eds?|trans)\.\s(?=[A-ZÀ-Þ])|(?:edited|translated)\sby\s"
    r"|\d+\svols\.|(?:(?:\d+(?:st|nd|rd|th|d)|rev\.|[Rr]evised)\s)(?:rev\.\s)?ed\.|vol\.\s\d+$)"
)
# Marks of a head cut in the wrong place: a name suffix, the rest of a list, an
# edition, a volume's own title, a numbered series, a container or a second sentence.
_NOT_A_TITLE = re.compile(
    r"^(?:(?:Jr|Sr|II|III|IV|PhD|MD)\b|and\s|et\sal\b|[Ee]ds?\.|\d+(?:st|nd|rd|th|d)\s(?:rev\.\s)?ed\b"
    r"|(?:Rev\.|Revised)\sed\b|[Vv]ols?\.|Volume\s\d)"
    r"|,\s(?:[Vv]ols?\.|[Ii]n(?::|\s(?:the\s)?[A-Z]))|[^\W\d_]{3}\.\s"
    r"|,\s[^,]*[^\W\d_][^,]*\s(?!(?:1[5-9]|20)\d\d$)\d+$"
)


def _is_person(name: str) -> bool:
    return given_first_surname(name)[0]


def _name_list_end(head: str) -> int | None:
    """Where "A", "A and B", "A, B, and C" or "A et al." ends at the start of ``head``."""
    parts = head.split(", ")
    first = _ET_AL.sub("", parts[0])
    if not all(_is_person(name) for name in first.split(" and ")):
        return None
    if first == parts[0] and " and " not in first:
        following = 1
        while following < len(parts) and _is_person(parts[following]):
            following += 1
        last = parts[following] if following < len(parts) else ""
        if last.startswith("and ") and _is_person(last[4:]):
            return len(", ".join(parts[:following + 1]))
    return len(parts[0])


def _may_be_given_name(author: str, opening: str, rest: str) -> bool:
    """Whether "García Márquez, Gabriel, ..." may print one person's names the other way round."""
    if "." in author or ", " in author or " and " in author:
        return False  # initials or a list of persons: the order is the printed one
    return bool(_GIVEN_NAME.match(opening)) and not _LISTED.match(rest)


def _people(entry: str, end: int) -> dict:
    """The authors of ``entry[:end]``, or nothing when a name may be an organisation."""
    byline = read_byline(entry, end)
    return byline_fields(entry, byline, NAME) if byline is not None else {}


def _chapter(entry: str, head: str) -> tuple[dict, tuple[int, int]] | None:
    match = _CHAPTER.match(head)
    if match is None or _name_list_end(match.group("byline")) != len(match.group("byline")):
        return None
    return _people(entry, match.end("byline")), match.span("title")


def _book(entry: str, head: str) -> tuple[dict, tuple[int, int]] | None:
    end = _name_list_end(head)
    if end is None or not head.startswith(", ", end):
        return None
    start = end + 2
    editors = _EDITORS.match(head, start)
    if editors:
        start = editors.end()
    credit = _CREDIT.search(head, start)
    title = head[start:credit.start() if credit else len(head)]
    if not title or not (title[0].isupper() or title[0].isdigit()) or _NOT_A_TITLE.search(title):
        return None
    # "John Smith, Mary Jones, The Book": a second author, not the title's first words.
    opening, comma, rest = title.partition(", ")
    if comma and (_is_person(opening) or _may_be_given_name(head[:end], opening, rest)):
        return None
    people = _people(entry, end)
    if editors and people:
        # Editors of the book are not its authors.
        byline = read_byline(entry, end)
        people = {} if byline.truncated else {"editors": author_fields(entry, byline.names, NAME)}
    return people, (start, start + len(title))


def parse_fields(entry: str) -> dict | None:
    if len(entry) > MAX_ENTRY:
        return None
    note = _NOTE.match(entry)
    if note is None:
        return None
    head = note.group("head")
    read = _chapter(entry, head) if any(mark in head for mark in "\"“”") else _book(entry, head)
    if read is None:
        return None
    fields, title = read
    fields["title"] = field(entry[slice(*title)], entry, *title, NAME)
    fields["year"] = field(int(note.group("year")), entry, *note.span("year"), NAME)
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
