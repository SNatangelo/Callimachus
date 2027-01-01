# core/parse/reference_readers/collective_author.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Chicago author-date books and reports signed by an organisation.

"World Health Organization. 2022. Global Tuberculosis Report 2022. Geneva: WHO."
A first segment may also be the title of a work with no author, so the entry is
read only when that segment is an acronym or names an institution, and one whole
title stands between the year and "Place: Publisher" or a link. A year inside
the title belongs to it.
"""

from __future__ import annotations

import re

from core.parse.name_chars import LETTER, UPPER
from core.parse.word_lists import any_of, word_list

from ._field_utils import field
from ._style_entries import MAX_ENTRY, YEAR, sentence_title

NAME = "collective-author"
VERSION = "1"
ORDER = 915
STRUCTURAL = True

_LINKS = any_of(word_list("author_words", "collective_author_links"))
_HEADS = frozenset(word_list("author_words", "institution_words")
                   + word_list("author_words", "collective_author_heads"))
_NOT_A_TITLE = any_of(word_list("author_words", "not_the_start_of_a_title"))
_WORD = rf"(?:U\.S\.|[{UPPER}][{LETTER}'’-]*)"
_ENTRY = re.compile(
    rf"(?P<author>{_WORD}(?:\s(?:{_LINKS}|{_WORD})){{0,11}}(?:\s\([{UPPER}]{{2,10}}\))?)"
    rf"\.\s(?P<year>{YEAR})[a-z]?\.\s(?=\S)")
_ACRONYM = re.compile(rf"[{UPPER}]{{2,10}}")
# "Washington, DC: World Bank." and what may follow it: one link.
_LINK = r"(?:https?://\S+|(?:doi:\s?)?10\.\d{4,9}/\S+)"
_CLOSE = re.compile(
    rf"(?<=[.?!])\s(?:[{UPPER}][^.:?!\d]{{1,40}}(?:,\s(?:[A-Z]\.){{1,3}})?:\s[^:\r\n]{{2,90}}?\.?(?:\s{_LINK})?"
    rf"|{_LINK})$")


def _is_collective(name: str) -> bool:
    if _ACRONYM.fullmatch(name):
        return True
    words = name.split(" (")[0].split(" ")
    # "The Affluent Society" is as likely a title.
    if len(words) < 2 or words[0] in {"A", "An", "The"}:
        return False
    return words[-1] in _HEADS or any(
        word in _HEADS and after in {"of", "on", "for"} for word, after in zip(words, words[1:]))


def parse_fields(entry: str) -> dict | None:
    if len(entry) > MAX_ENTRY or entry != entry.strip() or "\n" in entry:
        return None
    head = _ENTRY.match(entry)
    if head is None or not _is_collective(head.group("author")):
        return None
    start = head.end()
    close = _CLOSE.search(entry, start)
    if close is None or re.match(rf"(?:\d+(?:st|nd|rd|th)\s|(?:{_NOT_A_TITLE})\b)", entry[start:]):
        return None
    # The title must be the whole text before the imprint: a second sentence
    # there (an edition, a series, a container) leaves the boundary unproven.
    end = close.start() - (entry[close.start() - 1] == ".")
    title = sentence_title(entry, start, close.start())
    if title is None or title[1] != end:
        return None
    fields = {
        "authors": {"value": [head.group("author")], "rule": NAME, "spans": [{
            "start": head.start("author"), "end": head.end("author"),
            "raw_value": head.group("author")}]},
        "title": field(entry[slice(*title)], entry, *title, NAME),
        "year": field(int(head.group("year")), entry, *head.span("year"), NAME),
    }
    return {"reader": NAME, "version": VERSION, "status": "parsed", "fields": fields, "conflicts": []}
