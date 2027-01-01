# core/parse/reference_readers/_title_in_quotes.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The title printed between quotation marks right after the authors.

"K. Takase and A. Furusawa, “Quantum waveform generator,” Sci. Adv. 8, ...": the
marks say where the title starts and ends, whatever venue follows. They count
only when the text before them is a list of persons, or names of any kind with
their year ("North Carolina Department of Public Instruction (2024), “...”,"), and
when a comma or a full stop closes the title: “Howl” and Other Poems is a title that opens with a
quotation, and so is “Dr. Google,” patients and doctors. A title that the general
reading already found stays as it was read, marks included, unless it kept the
punctuation around them (", “Quantum waveform generator,”").
"""

from __future__ import annotations

import re

from ._byline_before_title import byline_before_title, date_before_title
from ._field_utils import _FUNCTION_WORDS, field
from ._style_entries import MAX_ENTRY, quoted_title

try:
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from word_lists import word_list

RULE = "title-in-quotes"
_MARKS = " ,.“”\""
_AFTER_TITLE = frozenset(word_list("reference_words", "small_words_after_a_quoted_title"))
# What stands after the marks: "(re)defining", "self-diagnosis", "20 years", "& others".
_NEXT_WORD = re.compile(r"[\s,.;]*(?P<bracket>[(\[]?)(?P<word>[^\s.,;:()\[\]/]+)")
_NUMBER_AFTER_TITLE = re.compile(r"[\s,.;]*[(\[]?\d[\w–-]*(?:[^\w\s]|$|\s+[^a-z\s])")
_MAX_NAMES = 60  # words
_WORD = re.compile(r"[^\W\d_][^\s,;:()&]*")


def _are_names_with_a_year(entry: str, end: int) -> bool:
    """Whether ``entry[:end]`` is made of capitalised names and closes with a year."""
    dated = date_before_title(entry, end)
    if dated is None:
        return False
    names = entry[:dated].split()
    words = _WORD.findall(entry[:dated])
    return bool(words) and len(names) <= _MAX_NAMES and entry[0].isupper() and not any(
        char.isdigit() for char in entry[:dated]
    ) and all(word[0].isupper() or word in _FUNCTION_WORDS for word in words)


def _goes_on(entry: str, after: int) -> bool:
    """Whether the text after the closing mark is still the title, not a venue or a date."""
    following = _NEXT_WORD.match(entry, after)
    if following is None:
        return False
    word = following.group("word")
    if word[0].isdigit():
        return not _NUMBER_AFTER_TITLE.match(entry, after)
    # "eLife", "arXiv" and "mBio" are names; a lowercase word is not.
    return word == "&" or (word.islower() and word.rstrip("’'") not in _AFTER_TITLE)


def with_title_in_quotes(entry: str, record: dict) -> dict:
    """``record`` with the title that the quotation marks of ``entry`` enclose."""
    if record["status"] == "ambiguous" or len(entry) > MAX_ENTRY or entry != entry.strip():
        return record
    quoted = quoted_title(entry)
    if quoted is None:
        return record
    opening, (start, end), after = quoted
    title = entry[start:end]
    read = (record["fields"].get("title") or {}).get("value")
    if read == title or len(title.split()) < 2:
        return record
    same_words = read is not None and read.strip(_MARKS) == title.strip(_MARKS)
    if same_words and read[0] in "“\"" and read[-1] in "”\"" and read[-2] != ",":
        return record
    if entry[after - 2] not in ".,?!" and entry[after:after + 1] not in (".", ","):
        return record
    if _goes_on(entry, after):
        return record
    byline = byline_before_title(entry, start, end)
    if byline is None and not same_words and not _are_names_with_a_year(entry, start):
        return record
    known = "authors" in record["fields"] or "leading_authors" in record["fields"]
    fields = {**record["fields"], **({} if known else byline or {}),
              "title": field(title, entry, start, end, RULE)}
    if record["status"] == "parsed":
        return {**record, "fields": fields}
    # Generic: the marks decide the title and the authors, and nothing else.
    return {**record, "reader": "generic-text", "version": "1", "status": "parsed",
            "fields": fields, "conflicts": []}
