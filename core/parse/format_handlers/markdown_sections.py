#!/usr/bin/env python3
# core/parse/format_handlers/markdown_sections.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Where a Markdown section below the reference list begins, when the list ends at its heading.

The heading is the structural fact; what stands below only forbids the cut. A list can be split
by headings ("Primary sources"), so anything below that could be an entry keeps the list whole.
Under a heading that closes a list by its name ("Data availability") only a numbered entry does,
or a dated one where the list has no numbers.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right

try:
    import core.parse.parser_text as parser_text
    from core.parse.biblio.boundary import _authoryear_refs_resume
    from core.parse.biblio.headings import _cut_at_last_biblio_heading
    from core.parse.biblio.list_heading import is_list_heading, is_other_list_heading
    from core.parse.reference_list_notices import (
        _AUTHOR_RE, _IDENTIFIER_RE, _NAME, _PERSON_RE, _PLACE_IN_SOURCE_RE, _YEAR_RE)
except ImportError:  # direct execution fallback
    import parser_text
    from biblio.boundary import _authoryear_refs_resume
    from biblio.headings import _cut_at_last_biblio_heading
    from biblio.list_heading import is_list_heading, is_other_list_heading
    from reference_list_notices import (
        _AUTHOR_RE, _IDENTIFIER_RE, _NAME, _PERSON_RE, _PLACE_IN_SOURCE_RE, _YEAR_RE)

_NUMBER_LABEL_RE = re.compile(r"[ \t]*(?:\[\d{1,3}\]|\(\d{1,3}\)|\d{1,3}[.)]|\d{1,3}(?=[ \t]+[^\W\d_a-z]))[ \t]")
_BULLET_RE = re.compile(r"[ \t]{0,3}[-*+][ \t]+")
# "(2020)", a quoted title, "Smith, John", "NICE. Guideline".
_SIGN_RE = re.compile(
    rf"""\((?:1[5-9]|20)\d\d[a-z]?\)|["“][^"”]{{8,}}["”]|\A\W{{0,4}}{_NAME},\s+{_NAME}(?:[.,]|\s[A-Z])"""
    rf"|\A\W{{0,4}}{_NAME}\.\s+[A-Z]")


_ENTRY = 2000  # as far as a wrapped entry is read


def _plain(line: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", line).split()).strip("*_ ")


def _may_be_a_reference(entry: str) -> bool:
    """Weak signs are enough: a section kept in the list is read as before."""
    return bool(
        _IDENTIFIER_RE.search(entry) or _PLACE_IN_SOURCE_RE.search(entry) or _SIGN_RE.search(entry)
        or _PERSON_RE.match(entry) or (_YEAR_RE.search(entry) and _AUTHOR_RE.match(entry)))


def _entries_below(lines: list[str], headings: dict[int, int]) -> tuple[list[bool], list[bool], list[bool]]:
    """From each line down: a numbered entry, a bulleted line, and a reference-like line or
    paragraph.  One pass from the bottom, however many headings ask."""
    numbered, bulleted, referred = ([False] * (len(lines) + 1) for _ in range(3))
    paragraph: list[str] = []  # the run of lines from here to the next blank one, bottom up
    for at in range(len(lines) - 1, -1, -1):
        line = lines[at]
        bullet = _BULLET_RE.match(line)
        numbered[at] = numbered[at + 1] or bool(_NUMBER_LABEL_RE.match(line))
        bulleted[at] = bulleted[at + 1] or bool(bullet)
        referred[at] = referred[at + 1]
        if not line.strip():
            paragraph = []
            continue
        entry = line[bullet.end():] if bullet else line.strip()
        paragraph.append(entry)
        if not referred[at]:
            referred[at] = _may_be_a_reference(entry)
        # The paragraph that begins here, asked at a heading or after a blank line.
        if not referred[at] and (at in headings or at == 0 or not lines[at - 1].strip()):
            joined: list[str] = []
            size = 0
            for part in reversed(paragraph):
                joined.append(part)
                size += len(part)
                if size > _ENTRY:
                    break
            referred[at] = _may_be_a_reference(" ".join(joined))
    return numbered, bulleted, referred


def _heading_lines(lines: list[str], headings: list[tuple[int, str]]) -> dict[int, int]:
    """The level of each line that is a heading.  Matched from the end: the same words in a
    table of contents are not the heading."""
    places: dict[str, list[int]] = {}
    for at, line in enumerate(lines):
        places.setdefault(_plain(line), []).append(at)
    levels: dict[int, int] = {}
    index = len(lines) - 1
    for level, title in reversed(headings):
        plain = _plain(title)
        found = places.get(plain) if plain else None
        before = bisect_right(found, index) if found else 0
        if before:
            levels[found[before - 1]], index = level, found[before - 1] - 1
    return levels


def _last_dated_entry(lines: list[str]) -> int:
    """The last line that opens an author-year entry, else -1."""
    entries = [_BULLET_RE.sub("", line) for line in lines]
    return max((at for at in range(len(lines)) if _authoryear_refs_resume(entries[at:at + 2], 0)), default=-1)


def _closes_a_list(line: str) -> bool:
    return _plain(line).casefold().rstrip(":.") in parser_text._POST_BIBLIO_HEADINGS


def section_below_list(text: str, headings: list[tuple[int, str]]) -> int | None:
    """The line of the first heading that ends the reference list of ``text``, else None.

    ``headings`` holds (level, words) as the extractor met them, in document order."""
    try:
        cut = _cut_at_last_biblio_heading(text)[3]
    except ValueError:  # two lists: the split itself says so, or reads one per chapter
        return None
    if cut is None:
        return None
    lines = text.split("\n")
    levels = _heading_lines(lines, headings)
    bibliography = levels.get(cut, 2)
    numbered, bulleted, referred = _entries_below(lines, levels)
    closing = {at for at in levels if at > cut and _closes_a_list(lines[at])}
    dated = _last_dated_entry(lines) if closing else -1
    bullets = labels = False
    begun = False
    for at in range(cut + 1, len(lines)):
        level = levels.get(at)
        if (level is not None and begun and (level <= bibliography or at in closing)
                and not is_list_heading(lines[at].strip()) and not is_other_list_heading(lines[at].strip())
                and not numbered[at]
                and not (not labels and dated > at if at in closing
                         else referred[at] or (bullets and bulleted[at]))):
            return at
        if level is None and lines[at].strip():
            begun = True
            bullets |= bool(_BULLET_RE.match(lines[at]))
            labels |= bool(_NUMBER_LABEL_RE.match(lines[at]))
    return None
