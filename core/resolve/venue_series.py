# core/resolve/venue_series.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Recognise the conference series a venue string names, by exact alias only.

Pure and deterministic.  A venue is recognised only when, after dropping
years, ordinals, bare numbers and a leading "in"/"proceedings of the", it is
exactly one registered alias (optionally followed by that same series'
acronym).  Anything else, including any scope, preprint or publisher-series
marker, is unrecognised, so callers keep their unverified outcome.
"""

from __future__ import annotations

import re

from core.resolve.dblp_edition import _LEADING, _ORDINAL
from core.resolve.providers._issue_common import text_key
from core.shared.dblp_venue_contract import DBLP_VENUES
from core.shared.ordinal_words import ordinal_words_to_digits
from core.shared.venue_series_contract import (
    EXTRA_CONFERENCE_SERIES, JOURNAL_SERIES, SCOPE, SERIES,
)
from .word_lists import word_list

CONFERENCE = "conference"
JOURNAL = "journal"
SAME = "same"
DIFFERENT = "different"

_NUMBER = re.compile(r"\d+")
# "Joint" belongs to the registered IJCAI name; elsewhere it marks a joint event.
_IJCAI_JOINT = re.compile(r"\bjoint(?=\s+conference\s+on\s+artificial\s+intelligence\b)", re.I)
# Preprint containers, publisher series and sub-venue labels never name one
# main conference series, whatever series name they also carry.
_EXCLUDED_WORDS = frozenset(word_list("venue_words", "archives_and_series"))
_EXCLUDED_PHRASES = word_list("venue_words", "archive_and_series_names")


def _is_edition_token(token: str) -> bool:
    return bool(_NUMBER.fullmatch(token) or _ORDINAL.fullmatch(token))


def _core_tokens(text: str) -> list[str]:
    tokens = [t for t in ordinal_words_to_digits(text_key(text).split()) if not _is_edition_token(t)]
    while tokens[:1] and tokens[0] in _LEADING:
        tokens = tokens[1:]
    return tokens


def _alias_table() -> tuple[dict[str, frozenset[str]], dict[str, str]]:
    families: dict[str, set[str]] = {}
    kinds: dict[str, str] = {}
    groups = [(family, CONFERENCE) for family in (*SERIES, *EXTRA_CONFERENCE_SERIES)]
    groups += [((venue.name, *venue.acronym_aliases), CONFERENCE) for venue in DBLP_VENUES.values()]
    groups += [(family, JOURNAL) for family in JOURNAL_SERIES]
    for family, kind in groups:
        name = family[0]
        if kinds.setdefault(name, kind) != kind:
            raise ValueError(f"venue series {name} registered as both conference and journal")
        for alias in family:
            key = " ".join(_core_tokens(alias))
            if key:
                families.setdefault(key, set()).add(name)
    return {key: frozenset(names) for key, names in families.items()}, kinds


_ALIASES, _KINDS = _alias_table()


def _family(key: str) -> str | None:
    names = _ALIASES.get(key, frozenset())
    return next(iter(names)) if len(names) == 1 else None


def canonical_series(text: object) -> str | None:
    """Return the one series family ``text`` names exactly, else None."""
    if not isinstance(text, str) or not text.strip() or SCOPE.search(_IJCAI_JOINT.sub("", text)):
        return None
    key = text_key(text)
    words = key.split()
    if _EXCLUDED_WORDS.intersection(words) or any(
        re.search(rf"\b{phrase}\b", key) for phrase in _EXCLUDED_PHRASES
    ):
        return None
    tokens = _core_tokens(text)
    if not tokens:
        return None
    family = _family(" ".join(tokens))
    if family is not None or len(tokens) < 2:
        return family
    # A trailing acronym may follow the full name only when both name the
    # same series ("... Pattern Recognition (CVPR)").
    trailing = _family(tokens[-1])
    return trailing if trailing is not None and _family(" ".join(tokens[:-1])) == trailing else None


def series_relation(cited: object, registered: object) -> str | None:
    """Return SAME or DIFFERENT for two recognised conference series, else None."""
    left, right = canonical_series(cited), canonical_series(registered)
    if left is None or right is None or JOURNAL in (_KINDS[left], _KINDS[right]):
        return None
    return SAME if left == right else DIFFERENT


def names_same_series(cited: object, registered: object) -> bool:
    """Whether both names denote one conference series and no edition conflicts.

    Years, ordinals and volume numbers printed on both sides must share one,
    and "32nd" never agrees with "31st", whatever year they share; "Thirty-Second"
    reads as "32nd".
    """
    if series_relation(cited, registered) != SAME:
        return False
    left, right = (
        {token for token in ordinal_words_to_digits(text_key(str(value)).split()) if _is_edition_token(token)}
        for value in (cited, registered)
    )
    left_ordinals, right_ordinals = (
        {token for token in tokens if _ORDINAL.fullmatch(token)} for tokens in (left, right))
    if left_ordinals and right_ordinals and not left_ordinals & right_ordinals:
        return False
    return not left or not right or bool(left & right)
