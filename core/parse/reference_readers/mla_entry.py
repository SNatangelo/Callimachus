# core/parse/reference_readers/mla_entry.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""MLA entries: a dated periodical article and a book.

'Family, Given. “Title.” Journal, vol. 5, no. 2, Spring 2017, pp. 81-99. JSTOR, URL'
and 'Family, Given. Title. Publisher, 1999.'. The article is claimed only when the
volume or number is labelled, or a month or season and pages surround the year: the
journal, volume and issue are read only from labels. A year in parentheses (Chicago,
Harvard) is never this shape. A byline that is not certain gives no authors.
"""

from __future__ import annotations

import re

from core.parse.word_lists import any_of, word_list

from ._bylines import read_byline
from ._field_utils import author_fields, field
from ._style_entries import MAX_ENTRY, YEAR, byline_fields

NAME = "mla-entry"
VERSION = "1"
ORDER = 38
STRUCTURAL = True

_WHEN = any_of(word_list("reference_words", "months_and_seasons_before_a_year"))
_PAGES = r"\d{1,5}(?:\s?[-–—]\s?\d{1,5})?"
_HEAD = (
    r"^(?:(?P<byline>[^\"“”\d]{2,400}?)(?<=\.)\s+)?"
    r"[\"“](?P<title>[^\"“”]{2,500}?)(?:[.,](?=[\"”])|(?<=[?!]))[\"”]\s+"
    r"(?P<journal>[A-Z][^\"“”]{1,200}?),\s+"
)
# After the date: nothing, or a database name and an address, however the page broke it.
_END = (rf"(?:,\s?pp?\.\s?(?P<pages>{_PAGES}))?"
        r"(?:\.\s+(?:[A-Z][\w-]{1,30}(?: [A-Z][\w-]{1,30}){0,3},\s)?(?:https?://|www\.|doi:)[^\"“”]*)?"
        r"\.?[\s\\]*$")
_DATE = rf"(?:(?:\d{{1,2}}\s)?(?P<when>(?:{_WHEN})\b\.?(?:\s?[-–/]\s?(?:{_WHEN})\b\.?)?)(?:\s\d{{1,2}})?,?\s)?"
_NUMBER = r"\d{1,4}(?:[-–/]\d{1,4})?"
_LABELLED = re.compile(
    _HEAD +
    rf"(?:[Vv]ol\.\s?(?P<volume>\d{{1,4}})(?:,\s?[Nn]o\.\s?(?P<issue>{_NUMBER}))?"
    rf"|[Nn]o\.\s?(?P<number>{_NUMBER})),\s+{_DATE}(?P<year>{YEAR}){_END}")
_UNLABELLED = re.compile(_HEAD + rf"{_DATE}(?P<year>{YEAR}){_END}")
# A chapter or a translation: the words after the title are no journal.
_NOT_A_JOURNAL = re.compile(r"^In\s|[a-z]{4}[.?!]\s|\b(?:[Ee]dited|[Tt]ranslated)\s+by\b|[()\[\]]")
_HONORIFIC = re.compile(rf"(?<=,\s)(?:(?:{any_of(word_list('author_words', 'honorifics_and_signals'))})\.\s+)+")
_WORD = r"[A-ZÀ-Þ][^\W\d_]*(?:['’-][^\W\d_]+)*"
# One person with full given names: "Family, Given Middle." and, cut short, "et al.".
# The period after a last initial belongs to the name: "Family, Given M.".
_ONE = re.compile(
    rf"(?P<surname>{_WORD}),\s(?P<given>{_WORD}(?:\s(?:{_WORD}|[A-ZÀ-Þ]\.)){{0,2}}?)"
    r"(?:(?P<etal>,\set\sal)\.|(?<!\s[A-ZÀ-Þ])\.|(?<=\s[A-ZÀ-Þ]\.))$")
# "Alfred A. Knopf" and "Harcourt, Brace" hold the marks that otherwise end a field.
_NAMED_PUBLISHER = any_of(word_list('reference_words', 'publishers_in_mla_books')
                          + word_list('reference_words', 'publishers_in_quoted_entries'), blank=' ')
_BOOK = re.compile(
    rf"^(?P<byline>{_WORD},\s{_WORD}(?:\s[A-ZÀ-Þ]\.)?)(?:(?<=\.)|\.)\s+"
    r"(?P<title>[A-Z0-9][^.?!\"“”()\[\]]{1,300}?)\.\s+"
    rf"(?P<publisher>(?:{_NAMED_PUBLISHER})(?=,\s+{YEAR}\.$)|[A-Z][^,.:;\"“”()\d]{{1,80}}),\s+"
    rf"(?P<year>{YEAR})\.$")
_PUBLISHER = re.compile(
    rf"(?:{any_of(word_list('reference_words', 'publishers_in_quoted_entries'), blank=' ')})\b.*"
    rf"|.*\s(?:{any_of(word_list('reference_words', 'words_that_end_a_publisher'))})"
    rf"|(?:{_NAMED_PUBLISHER})")


def _authors(entry: str, start: int, end: int) -> dict:
    """The authors of ``entry[start:end]``, or nothing when the list is not certain."""
    text = entry[start:end]
    title = _HONORIFIC.search(text)
    plain = text[:title.start()] + text[title.end():] if title else text
    one = _ONE.match(plain)
    if one:
        # The honorific is no part of the name; the span keeps the printed text.
        cut = len(title.group(0)) if title else 0
        name_end = one.end("given") + cut
        key = "leading_authors" if one.group("etal") else "authors"
        return {
            key: author_fields(entry, [(plain[:one.end("given")], start, start + name_end)], NAME),
            "first_author": field(one.group("surname"), entry, start, start + one.end("surname"),
                                  NAME + ":first-author-surname"),
        }
    if title:
        return {}
    byline = read_byline(entry[:end], end) or read_byline(entry[:end], end - 1)
    if byline is None or byline.names[0][1] != start or "," not in byline.names[0][0]:
        return {}
    return byline_fields(entry, byline, NAME)


def _article(entry: str) -> dict | None:
    head = tail = _LABELLED.match(entry)
    if tail is None:
        head = tail = _UNLABELLED.match(entry)
        if tail is None or not (tail.group("when") and tail.group("pages")):
            return None
    if _NOT_A_JOURNAL.search(head.group("journal")):
        return None
    fields = _authors(entry, *head.span("byline")) if head.group("byline") else {}
    parts = [("title", head, "title"), ("pages", tail, "pages")]
    if tail.re is _LABELLED:
        parts += [("journal", head, "journal"), ("volume", tail, "volume"),
                  ("issue", tail, "issue"), ("issue", tail, "number")]
    for name, match, group in parts:
        if match.group(group):
            fields[name] = field(match.group(group), entry, *match.span(group), NAME)
    fields["year"] = field(int(tail.group("year")), entry, *tail.span("year"), NAME)
    return fields


def _book(entry: str) -> dict | None:
    match = _BOOK.match(entry)
    if match is None or not _PUBLISHER.fullmatch(match.group("publisher")):
        return None
    start, end = match.span("byline")
    # The period of "John A." is the initial's; after a full name it closes the list.
    end -= entry[end - 1] == "." and entry[end - 3] != " "
    surname = match.group("byline").partition(",")[0]
    fields = {
        "authors": author_fields(entry, [(entry[start:end], start, end)], NAME),
        "first_author": field(surname, entry, start, start + len(surname), NAME + ":first-author-surname"),
    }
    for name in ("title", "publisher"):
        fields[name] = field(match.group(name), entry, *match.span(name), NAME)
    fields["year"] = field(int(match.group("year")), entry, *match.span("year"), NAME)
    return fields


def parse_fields(entry: str) -> dict | None:
    if len(entry) > MAX_ENTRY:
        return None
    fields = _article(entry) or _book(entry)
    if fields is None:
        return None
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
