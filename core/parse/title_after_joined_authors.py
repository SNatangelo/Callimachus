# core/parse/title_after_joined_authors.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Title after an author head whose end the other rules misread.

Two heads are read here: "Rossi, A. and Neri, B. The colour of rivers.", where the bare
"and" follows an initial, and "Neri, B. U.S. policy on carbon.", where the title opens
with initials of its own. Neither is certain by itself, so a title counts only when a
closed journal tail bounds it: journal, volume and pages or article number, with nothing
after them but the year and identifiers.
"""

from __future__ import annotations

import re

if __package__:
    from .journal_abbreviations import is_a_journal_name, opens_a_journal_name, without_journal_start
    from .parsing_common_lookup import parsing_common as _parsing_common
    from .reference_year_terminal import _coordinate_span_matches
    from .title_extraction_base import (
        _bare_and_as_ampersand, _COMMA_INITIAL_SURNAME, _COMMA_INITIAL_UPPER,
        _initialized_author_head_end, _is_title_fragment, _JOINED_LETTER_RE, _LEFTOVER_NAME_RE,
        _opens_inside_author_list,
    )
    from .title_extraction_comma_initial import (
        _closed_journal_title_extent, _compact_terminal_venue_prefix_start,
        _container_suffix_is_closed, _CUT_TITLE_RE,
    )
    from .title_extraction_shapes import _without_identifier_tail
else:  # Existing direct-module execution path.
    from journal_abbreviations import is_a_journal_name, opens_a_journal_name, without_journal_start
    from parsing_common_lookup import parsing_common as _parsing_common
    from reference_year_terminal import _coordinate_span_matches
    from title_extraction_base import (
        _bare_and_as_ampersand, _COMMA_INITIAL_SURNAME, _COMMA_INITIAL_UPPER,
        _initialized_author_head_end, _is_title_fragment, _JOINED_LETTER_RE, _LEFTOVER_NAME_RE,
        _opens_inside_author_list,
    )
    from title_extraction_comma_initial import (
        _closed_journal_title_extent, _compact_terminal_venue_prefix_start,
        _container_suffix_is_closed, _CUT_TITLE_RE,
    )
    from title_extraction_shapes import _without_identifier_tail

_STOP = "\u0237"  # A letter no bibliography prints.
# "Neri, B., Jr. The colour" and "Neri, B. U.S.S.R. agriculture": the head was cut too early.
_HEAD_WENT_ON_RE = re.compile(rf"(?:Jr|Sr|II|III|IV)\b\.?|[{_COMMA_INITIAL_UPPER}]\.\s")
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_YEAR_AT_END_RE = re.compile(r"\(((?:19|20)\d{2})\)\.?\s*$")
_LOCATORS = frozenset({"article_page_range", "article_locator", "article_number", "elocator"})
# All a closed tail prints between and after its numbers, once they and the year are gone.
_TAIL_LABELS_RE = re.compile(r"(?:[\s.,;:()]|(?i:\b(?:volume|vol|number|no|issue|pages|pp?|article|art)\b))*")
# "Neri, B. J. S. Bach in Leipzig": the last initials may be the author's or the title's.
_MANY_INITIALS_RE = re.compile(rf"(?:\s[{_COMMA_INITIAL_UPPER}]\.){{3}}$")
_NAME_RE = re.compile(rf"{_COMMA_INITIAL_SURNAME},\s*[{_COMMA_INITIAL_UPPER}]\.")
_INITIAL_AT_END_RE = re.compile(rf"(?:[{_COMMA_INITIAL_UPPER}]|\bal)\.$")
_GLUED_INITIALS_RE = re.compile(rf"\s+(?:[{_COMMA_INITIAL_UPPER}]\.){{2,}}\s")


def _joined_authors_journal_title(raw: str) -> str | None:
    """The title after "Rossi, A. and Neri, B." or before "U.S. policy", or ``None``."""
    title = _title_in_closed_entry(raw)
    if title and (
        _HEAD_WENT_ON_RE.match(title)
        or is_a_journal_name(title) and _YEAR_AT_END_RE.search(raw) is None
    ):
        return None  # "The Lancet. Infectious Diseases 2010, 412, 45-67." prints no title.
    return title


def _title_in_closed_entry(raw: str) -> str | None:
    if not isinstance(raw, str) or not raw:
        return None
    entry = _without_identifier_tail(raw)
    joined = _bare_and_as_ampersand(entry)
    head_end = _initialized_author_head_end(entry)
    if head_end is None or _INITIAL_AT_END_RE.search(entry[:head_end]) is None:
        return None
    initials = _GLUED_INITIALS_RE.match(entry, head_end)
    if initials is None and (joined is None or entry[:head_end] == joined[:head_end]):
        return None  # The "and" is not inside the author head, and no "U.S." follows it.
    doubtful = _MANY_INITIALS_RE.search(entry[:head_end]) is not None
    # Read as if the entry printed "&" and a title without stops: every offset stays the same.
    joined = joined or entry
    if initials is not None:
        joined = joined[:head_end] + initials.group().replace(".", _STOP) + joined[initials.end():]
    pc = _parsing_common()
    coordinates = pc.extract_cited_coordinates(joined, pc._extract_title_heuristic(joined))
    year = _YEAR_AT_END_RE.search(entry)
    if year is not None and not (doubtful and entry != raw):
        extent = _closed_journal_title_extent(entry, int(year.group(1)), coordinates)
        if extent is not None:
            return extent[0]
    return None if doubtful else _title_before_closed_tail(entry, head_end, coordinates)


def _title_before_closed_tail(entry: str, head_end: int, coordinates: list[dict]) -> str | None:
    """The text from the authors to a journal whose numbers and year end the entry."""
    spans = {}
    for row in coordinates:
        kind = "locator" if row.get("kind") in _LOCATORS else row.get("kind")
        span = _coordinate_span_matches(entry, row)
        if span is None or kind in spans:
            return None
        spans[kind] = span
    if not {"container", "volume", "locator"} <= spans.keys() <= {"container", "volume", "issue", "locator"}:
        return None
    journal_start, journal_end = spans["container"]
    if not head_end < journal_start < journal_end <= spans["volume"][0] < spans["locator"][0]:
        return None
    tail = entry[journal_end:]
    for kind in ("locator", "issue", "volume"):
        if kind in spans:
            start, end = (at - journal_end for at in spans[kind])
            tail = tail[:start] + " " * (end - start) + tail[end:]
    years = _YEAR_RE.findall(tail)
    if len(years) > 1 or _TAIL_LABELS_RE.fullmatch(_YEAR_RE.sub(" ", tail)) is None:
        return None
    journal, before = entry[journal_start:journal_end], entry[head_end:journal_start]
    title = before.strip()
    place = _GLUED_INITIALS_RE.match(before)  # The stops of "U.S. Foreign Policy" name no journal.
    if (
        title[-1:] not in (".", "?", "!") or re.search(r"[,;]", journal)
        or not _container_suffix_is_closed(journal)
        or _compact_terminal_venue_prefix_start(before[place.end() if place else 0:], journal) is not None
    ):
        return None
    title = title[:-1].rstrip() if title.endswith(".") else title
    title = without_journal_start(title, entry[entry.find(title) + len(title):])
    if not years and _YEAR_RE.search(title):
        return None  # "Neri, B. 2010. The colour": the date stands before the title.
    if _NAME_RE.search(title):
        return None  # "Neri, B. Li, A.B. The colour": the author list went on.
    letter = _JOINED_LETTER_RE.match(title)
    if letter and _LEFTOVER_NAME_RE.match(title, letter.end()):
        return None  # "Neri, B. C and Li X. The colour": more names, or "C and Cathepsin B".
    if (
        len(title.split()) < 2 or not title[0].isalnum() or not _is_title_fragment(title)
        or _CUT_TITLE_RE.search(title) or _opens_inside_author_list(entry, title)
        or opens_a_journal_name(title, entry[entry.find(title) + len(title):])
    ):
        return None
    return title
