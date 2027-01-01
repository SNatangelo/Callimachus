#!/usr/bin/env python3
# core/resolve/biblio_field_flags.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic advisory flags for implausible cited years and placeholder authors.

Pure functions: the run year is an explicit input, never read from a clock.
"""

from __future__ import annotations
from .word_lists import word_list

YEAR_IN_FUTURE = "year_in_future"
YEAR_NEXT_YEAR_REVIEW = "year_next_year_review"
PLACEHOLDER_AUTHOR = "placeholder_author"
PLACEHOLDER_AUTHOR_LIST = "placeholder_author_list"

# Level A: strings that are not real personal names; one occurrence suffices.
# "Anonymous" in any form is deliberately excluded (legitimate attribution).
_LEVEL_A = frozenset(word_list("author_words", "placeholder_authors"))

# Level B: plausible real names commonly used as placeholders; flagged only as
# a whole list of at least two, never as a single author.
_LEVEL_B = frozenset(word_list("author_words", "placeholder_authors_in_pairs"))


def _normalized(name: str) -> str:
    return " ".join(name.casefold().split())


def _year_flags(cited_year: int | None, in_press: bool, run_year: int) -> tuple[str, ...]:
    if cited_year is None or in_press:
        return ()
    if cited_year >= run_year + 2:
        return (YEAR_IN_FUTURE,)
    if cited_year == run_year + 1:
        return (YEAR_NEXT_YEAR_REVIEW,)
    return ()


def _author_flags(authors: list[str] | None, authors_field_status: str | None) -> tuple[str, ...]:
    if not authors:
        return ()
    names = [_normalized(author) for author in authors if isinstance(author, str)]
    if len(names) != len(authors):
        return ()
    flags: list[str] = []
    if any(name in _LEVEL_A for name in names):
        flags.append(PLACEHOLDER_AUTHOR)
    if (
        len(names) >= 2
        and all(name in _LEVEL_A or name in _LEVEL_B for name in names)
        and authors_field_status != "match"
    ):
        flags.append(PLACEHOLDER_AUTHOR_LIST)
    return tuple(flags)


def field_flags(
    *,
    cited_year: int | None,
    in_press: bool,
    authors: list[str] | None,
    authors_field_status: str | None,
    run_year: int,
) -> tuple[str, ...]:
    """Return the ordered advisory flags for one cited reference."""
    return _year_flags(cited_year, in_press, run_year) + _author_flags(authors, authors_field_status)
