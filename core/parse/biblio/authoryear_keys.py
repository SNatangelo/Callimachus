#!/usr/bin/env python3
# core/parse/biblio/authoryear_keys.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author-year list order: first-surname keys, and whether a later region continues the alphabet."""

import re
import unicodedata

from .lines import _AY_YEAR, _clean_biblio_line, _looks_authoryear_ref_start
from .entries import _numbered_bibliography_entries
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list


_SURNAME_PARTICLE_RE = re.compile(
    rf"(?:(?:{any_of(word_list('name_particles', 'sorting'))})\s+)*([^\s,]+)",
    re.IGNORECASE)


# A bibliography files "Østergaard" under O and "Šimić" under S, not after Z where
# their code points fall, which would read as a second list restarting the alphabet.
_SORT_LETTERS = str.maketrans("øłđ", "old")


def _sort_key(surname: str) -> str:
    letters = unicodedata.normalize("NFD", surname.lower())
    return "".join(c for c in letters if not unicodedata.combining(c)).translate(_SORT_LETTERS)


def _authoryear_entry_lines(lines: list[str]) -> list[str]:
    """The cleaned lines that open an author-year entry (a year within reach)."""
    starts = []
    for index, line in enumerate(lines):
        clean = _clean_biblio_line(line)
        next_line = (
            _clean_biblio_line(lines[index + 1])
            if index + 1 < len(lines) else ""
        )
        if (_looks_authoryear_ref_start(clean, next_line)
                and re.search(rf"\b{_AY_YEAR}\b", f"{clean} {next_line}")):
            starts.append(clean)
    return starts


def _authoryear_surname_keys(lines: list[str]) -> list[str]:
    """Sort keys (lower case, unaccented) of the entries' first surnames in *lines*."""
    keys = []
    for clean in _authoryear_entry_lines(lines):
        match = _SURNAME_PARTICLE_RE.match(clean)
        if match:
            keys.append(_sort_key(match.group(1)))
    return keys


_IN_TEXT_CITATION_RE = re.compile(r"\([A-Z][^()]{1,80}?,? (?:19|20)\d{2}[a-z]?\)")


def _is_prose_line(line: str) -> bool:
    """A line of running text: an in-text citation, or a full sentence with no figures."""
    words = line.split()
    if _IN_TEXT_CITATION_RE.search(line):
        return True
    return len(words) >= 8 and line.rstrip().endswith((".", "!", "?")) and not re.search(r"\d", line)


def _region_holds_only_entries(region: list[str]) -> bool:
    """Whether everything from the first entry of *region* on is entry lines: each blank-separated
    block opens with an author-year entry and no line of a block is body prose or a heading."""
    cleaned = [_clean_biblio_line(ln) for ln in region]
    first = next(
        (i for i, ln in enumerate(cleaned)
         if ln and _looks_authoryear_ref_start(ln, cleaned[i + 1] if i + 1 < len(cleaned) else "")),
        None)
    if first is None:
        return False
    opens_block = True
    for index in range(first, len(cleaned)):
        line = cleaned[index]
        if not line:
            opens_block = True
            continue
        following = cleaned[index + 1] if index + 1 < len(cleaned) else ""
        if opens_block:
            if not _looks_authoryear_ref_start(line, following):
                return False
            opens_block = False
        elif _is_prose_line(line) or _is_standalone_heading(cleaned[index - 1], line):
            return False
    return True


def _is_standalone_heading(previous: str, line: str) -> bool:
    """A short unpunctuated line after a sentence end: a heading, not an entry's wrapped tail."""
    return (
        bool(previous) and previous.rstrip().endswith((".", "!", "?")) and len(line.split()) <= 5
        and not line.rstrip().endswith((".", ",", ";", ":")) and line[:1].isupper()
        and not _looks_authoryear_ref_start(line, "")
    )


def _authoryear_list_continues(prior: list[str], following: list[str]) -> bool:
    """True when *following* goes on alphabetically from *prior*: a repeated
    heading (a running head, a page break) inside one author-year list.  The prior
    region needs at least one entry, neither region is numbered, and the first
    surname below sorts at or after the last one above; a restart is a second list.
    Nothing but entry lines may lie between the first entry above and the repeated
    heading: body text in between makes it a second list."""
    if _numbered_bibliography_entries(prior) or _numbered_bibliography_entries(following):
        return False
    keys1 = _authoryear_surname_keys(prior)
    keys2 = _authoryear_surname_keys(following)
    if not (keys1 and keys2 and keys2[0] >= keys1[-1]):
        return False
    return _region_holds_only_entries(prior)
