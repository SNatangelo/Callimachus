# core/parse/_coordinate_authors.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author-list and author-head boundary helpers for coordinate extraction."""

from __future__ import annotations

import re

try:
    from core.parse._coordinate_container_tails import (
        _container_suffix_is_closed,
        _strict_abbreviated_container_tail,
    )
except ImportError:  # direct execution fallback
    from _coordinate_container_tails import (
        _container_suffix_is_closed,
        _strict_abbreviated_container_tail,
    )
try:
    from core.parse._coordinate_patterns import (
        _AUTHOR_ET_AL,
        _AUTHOR_LIST_SEPARATOR,
        _SURNAME_FIRST_AUTHOR,
    )
except ImportError:  # direct execution fallback
    from _coordinate_patterns import (
        _AUTHOR_ET_AL,
        _AUTHOR_LIST_SEPARATOR,
        _SURNAME_FIRST_AUTHOR,
    )


def _surname_first_author_list_end(prefix: str) -> int | None:
    """Return the end of a closed surname-first initialized author list.

    This is deliberately a source-text grammar, not an author-name lookup.
    Callers can require the returned boundary to align with a later source
    span before treating a title as structurally absent.
    """
    first = _SURNAME_FIRST_AUTHOR.match(prefix)
    if first is None:
        return None
    cursor = first.end()
    author_count = 1
    final_separator = ""
    while True:
        et_al = _AUTHOR_ET_AL.match(prefix, cursor)
        if et_al is not None:
            return et_al.end()
        separator = _AUTHOR_LIST_SEPARATOR.match(prefix, cursor)
        if separator is None:
            if cursor == len(prefix):
                return cursor
            if not prefix[cursor:].strip(" \t\r\n,.;:!?\"'“”‘’()"):
                return cursor
            if author_count > 1 and re.search(r"&|(?i:and)", final_separator):
                return cursor
            return None
        next_author = _SURNAME_FIRST_AUTHOR.match(prefix, separator.end())
        if next_author is None:
            # A comma after the final author closes the list before the
            # container. A dangling conjunction is ambiguous and fails closed.
            if (
                re.fullmatch(r"\s*,\s*", separator.group(0))
                and not re.match(r"\s*(?:&|(?i:and)\b)", prefix[separator.end():])
            ):
                return separator.end()
            return None
        cursor = next_author.end()
        author_count += 1
        final_separator = separator.group(0)


def _surname_first_author_container_boundary(prefix: str) -> int | None:
    """Find a closed initialized author head before a compact venue tail."""
    complete_end = _surname_first_author_list_end(prefix)
    if complete_end is not None:
        suffix = prefix[complete_end:].strip(" \t\r\n,.;:!?\"'“”‘’()")
        if _container_suffix_is_closed(suffix):
            return complete_end

    # A single surname-first author followed by a compact abbreviated venue
    # is also a closed head. The longest initials match keeps forms such as
    # ``Astumian, R. D. Phys. Chem.`` source-aligned.
    author = _SURNAME_FIRST_AUTHOR.match(prefix)
    if author is not None:
        suffix = prefix[author.end():].strip(" \t\r\n,.;:!?\"'“”‘’()")
        if _container_suffix_is_closed(suffix):
            return author.end()
    return None


def _strict_surname_first_author_container_boundary(prefix: str) -> int | None:
    """Prove a complete surname-first list before a strict abbreviated venue."""
    complete_end = _surname_first_author_list_end(prefix)
    if complete_end is not None and _strict_abbreviated_container_tail(
        prefix[complete_end:],
    ):
        return complete_end
    author = _SURNAME_FIRST_AUTHOR.match(prefix)
    if author is not None and _strict_abbreviated_container_tail(prefix[author.end():]):
        return author.end()
    return None



def _initialed_author_container_boundary(prefix: str) -> int | None:
    """Find a closed initialized author list followed by a comma boundary."""
    initialed_name = re.compile(
        r"(?:[A-Z]\.\s*){1,3}[A-Z][^\W\d_][\w'’\-]*"
    )
    author_separator = re.compile(r"\s*(?:,|\s+(?:and|&)\s+)\s*", re.I)
    first = initialed_name.match(prefix)
    if first is None:
        return None
    cursor = first.end()
    while True:
        separator = author_separator.match(prefix, cursor)
        if separator is None:
            return None
        next_name = initialed_name.match(prefix, separator.end())
        if next_name is None:
            return separator.end() if "," in separator.group(0) else None
        if re.fullmatch(r"\s*,\s*", separator.group(0)):
            # A comma can introduce another initialed author or the title.
            following_separator = author_separator.match(prefix, next_name.end())
            if following_separator is None:
                return separator.end()
        cursor = next_name.end()
