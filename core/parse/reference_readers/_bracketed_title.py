# core/parse/reference_readers/_bracketed_title.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A title printed whole in square brackets, as PubMed prints a translated one.

``Petrov I. [Treatment of sepsis]. Klin Med. 2012;90(5):31-36.`` is the plain NLM
entry with two more characters. It is read without them, and every span is then
placed back on the entry as printed.
"""

from __future__ import annotations

import re
from typing import Callable

from ._pubmed_words import PUBMED_WORDS

# "[Article in Russian]", "[in Russian]", "[Russian]" after the title.
_LANGUAGE_NOTE = rf"\[(?:(?i:{PUBMED_WORDS['text_kinds']})\s+)?(?:[Ii]n\s+)?[A-Z][a-z]+\]"
# The bracket opens a sentence of its own, right after the authors or the year, and
# closes it, with the full stop inside or outside. "Title [Internet]." and "Title
# [Doctoral thesis]." do not open a sentence.
_BRACKETED_RE = re.compile(
    r"(?<=[.)]\s)\[(?P<title>[^\W_][^\[\]\r\n]{9,}?)"
    rf"(?:\.\]\.?|(?<=[?!])\]|\]\.|\](?=\s{_LANGUAGE_NOTE}))(?:\s{_LANGUAGE_NOTE}\.?)?(?=\s)")
# A note on the language or a description of an untitled work, never its title.
_DESCRIPTION_RE = re.compile(
    rf"(?:(?i:{PUBMED_WORDS['text_kinds']})\s+)?[Ii]n\s+[A-Z][a-z]+"
    r"(?:\s*(?:[,;]|and|with)\s.*(?:[A-Z][a-z]+|[Aa]bstract|[Ss]ummary)|\s*[;,]\s*[Aa]bstract\s.*)?$"
    rf"|(?i:(?:{PUBMED_WORDS['descriptions']}|[\w’']+\s+{PUBMED_WORDS['academic_works']})\b)")
_INNER_STOP_RE = re.compile(r"[.?!](?=\s)")


def without_title_brackets(entry: str) -> tuple[str, int, int] | None:
    """``entry`` without the brackets around its title, and where the title lies in it.

    The bracket says where the title ends, so a stop inside it is no end: it is
    written as a comma, which leaves every position where it was.
    """
    found = [match for match in _BRACKETED_RE.finditer(entry)
             if not _DESCRIPTION_RE.match(match.group("title"))]
    if len(found) != 1:
        return None
    match = found[0]
    title = _INNER_STOP_RE.sub(",", match.group("title"))
    return (f"{entry[:match.start()]}{title}.{entry[match.end():]}",
            match.start(), match.start() + len(title))


def read_bracketed_title(entry: str, read: Callable[[str], dict]) -> dict | None:
    """``read`` of ``entry`` without the title brackets, or None when that is not proven.

    The reading counts only when its title is exactly what the bracket holds.
    """
    plain = without_title_brackets(entry)
    if plain is None:
        return None
    text, start, end = plain
    record = read(text)
    title = record["fields"].get("title")
    if record["status"] != "parsed" or title is None:
        return None
    if [(span["start"], span["end"]) for span in title["spans"]] not in (
            [(start, end)], [(start, end + 1)]):
        return None
    title = {**title, "value": entry[start + 1:end + 1],
             "spans": [{"start": start, "end": end}]}
    # Past the title the entry as printed holds more characters than ``text``.
    longer = len(entry) - len(text)

    def placed(item: dict) -> dict:
        spans = []
        for one in item["spans"]:
            shift = 0 if one["end"] <= start else 1 if one["start"] < end else longer
            begin, finish = one["start"] + shift, one["end"] + shift
            spans.append({**one, "start": begin, "end": finish,
                          "raw_value": entry[begin:finish]})
        return {**item, "spans": spans}

    return {**record, "fields": {name: placed(item) for name, item in
                                 {**record["fields"], "title": title}.items()}}
