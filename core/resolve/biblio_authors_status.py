#!/usr/bin/env python3
# core/resolve/biblio_authors_status.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author-list status comparison for bibliographic reconciliation."""

from __future__ import annotations

import re

from .biblio_author_names import (
    _author_name_equivalent, _author_name_fields, _author_name_parts, _name_parts_pair,
)
from .biblio_values import (_ET_AL_MARKER, _author_comparison_items)


def _has_explicit_et_al_marker(value: object) -> bool:
    if isinstance(value, str):
        items = (value,)
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        return False
    for item in items:
        if isinstance(item, str):
            candidates = (item,)
        elif isinstance(item, dict):
            candidates = (item.get("name"), item.get("literal"))
        else:
            continue
        if any(
            isinstance(candidate, str)
            and _ET_AL_MARKER.fullmatch(candidate.strip()) is not None
            for candidate in candidates
        ):
            return True
    return False


def _authors_status(
    cited: object, observed: object, *,
    first_author_only: bool = False, allow_omitted_middle_initial: bool = True,
) -> tuple[str, str]:
    cited_authors = _author_comparison_items(cited)
    observed_authors = _author_comparison_items(observed)
    if not cited_authors or not observed_authors:
        return "unverified", "author_values_unavailable"
    if first_author_only:
        return "unverified", "author_list_scope_unqualified"
    if _has_explicit_et_al_marker(cited) or _has_explicit_et_al_marker(observed):
        return "unverified", "author_list_partial"
    if len(cited_authors) != len(observed_authors):
        return "unverified", "author_list_count_difference"
    pairs = list(zip(cited_authors, observed_authors))
    strict = [
        _author_name_equivalent(left, right, allow_omitted_middle_initial=False)
        for left, right in pairs
    ]
    comparisons = [
        result if result is True or not allow_omitted_middle_initial else _author_name_equivalent(left, right)
        for result, (left, right) in zip(strict, pairs)
    ]
    if any(comparison is False for comparison in comparisons):
        pairings = [
            [
                _author_name_equivalent(left, right, allow_omitted_middle_initial=allow_omitted_middle_initial)
                for right in observed_authors
            ]
            for left in cited_authors
        ]
        # The same people in another order: every name fits one name of the other
        # list and no more. A fit may be unconfirmed ("Travis, D." / "Dominic A.
        # Travis"), as in a list given in the registered order, but not all of
        # them. The order does differ: a pair in the same position has just failed.
        if (
            any(value is True for row in pairings for value in row)
            and all(sum(value is not False for value in row) == 1 for row in pairings)
            and all(sum(value is not False for value in column) == 1 for column in zip(*pairings))
        ):
            return "mismatch", "authors_order_mismatch"
        return "mismatch", "authors_mismatch"
    if any(comparison is None for comparison in comparisons):
        return "unverified", "author_name_comparison_unavailable"
    for i, (cited_author, observed_author) in enumerate(pairs):
        if strict[i] is True:
            continue
        # An omitted initial can match an individual name without uniquely
        # pairing the two bylines, for example when they contain homonyms.
        if any(
            _author_name_equivalent(cited_author, candidate) is not False
            for j, candidate in enumerate(observed_authors) if j != i
        ) or any(
            _author_name_equivalent(candidate, observed_author) is not False
            for j, candidate in enumerate(cited_authors) if j != i
        ):
            return "unverified", "author_name_comparison_unavailable"
    if any(result is not True for result in strict):
        return "match", "authors_middle_initial_omission_match"
    return "match", "authors_declared_lists_match"


def _fully_spelled_author_parts(value: object) -> tuple[tuple[str, ...], str] | None:
    fields = _author_name_fields(value)
    if fields is None:
        return None
    name, family, given, particle = fields
    if particle or (isinstance(value, dict) and value.get("suffix")):
        return None
    if isinstance(value, dict):
        if family is None or given is None:
            return None
        if not all(token.isalpha() for text in (family, given) for token in text.split()):
            return None
        parsed = _author_name_parts(name, family=family, given=given)
        displayed = _author_name_parts(name)
    else:
        if name.count(",") > 1 or ("," not in name and len(name.split()) != 2):
            return None
        if not all(token.isalpha() for token in name.replace(",", " ").split()):
            return None
        parsed = _author_name_parts(name)
        displayed = parsed
    if parsed is None or displayed != parsed:
        return None
    family_key, given_tokens = parsed
    if (
        len(family_key.split()) != 1
        or len(family_key) < 2
        or not family_key.isalpha()
        or not given_tokens
        or any(len(token) < 2 or not token.isalpha() for token in given_tokens)
    ):
        return None
    return given_tokens, family_key


def _one_alphabetic_character_edit(left: str, right: str) -> bool:
    if not left or not right or not left.isalpha() or not right.isalpha():
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    if abs(len(left) - len(right)) != 1:
        return False
    shorter, longer = (left, right) if len(left) < len(right) else (right, left)
    short_index = long_index = skipped = 0
    while short_index < len(shorter) and long_index < len(longer):
        if shorter[short_index] == longer[long_index]:
            short_index += 1
            long_index += 1
            continue
        if skipped:
            return False
        skipped = 1
        long_index += 1
    return True


# A shorter given name one letter away is often another name ("Jun" / "Jin", "Wei" / "Fei").
_MIN_ONE_LETTER_GIVEN_NAME = 4
# Letters that transcriptions of one Cyrillic or Arabic given name write differently:
# "Alexander" / "Aleksandr", "Dmitry" / "Dmitrii", "Yuri" / "Iurii", "Yulia" / "Iuliia", "Muhammad" / "Mohamed".
_TRANSCRIPTIONS = tuple((re.compile(pattern), written) for pattern, written in (
    (r"\Amo?u?hamm?[aeu]d\Z", "muhammad"),
    (r"x", "ks"), (r"\Ayo?u", "iu"), (r"\Aya", "ia"), (r"\Aye", "e"),
    (r"(?:[iy]{1,2}|ij)(?=a?\Z)", "i"), (r"nder\Z", "ndr"),
))


def _transcribed_given_name(name: str) -> str:
    for pattern, written in _TRANSCRIPTIONS:
        name = pattern.sub(written, name)
    return name


def _given_name_variant(left: object, right: object) -> bool:
    """Same family, first given names that are spellings of one name.

    One letter apart ("Sergey" / "Sergei" Levine) or two transcriptions
    ("Aleksandr" / "Alexander"): it suggests one person, never proves it. Later
    given names must fit each other: the same word, or its initial.
    """
    parts = _name_parts_pair(left, right)
    if parts is None:
        return False
    (left_family, left_given), (right_family, right_given) = parts
    return (
        left_family == right_family and bool(left_given) and bool(right_given)
        and min(len(left_given[0]), len(right_given[0])) >= _MIN_ONE_LETTER_GIVEN_NAME
        and left_given[0] != right_given[0]
        and (_one_alphabetic_character_edit(left_given[0], right_given[0])
             or _transcribed_given_name(left_given[0]) == _transcribed_given_name(right_given[0]))
        and all(
            a == b or (min(len(a), len(b)) == 1 and a[0] == b[0])
            for a, b in zip(left_given[1:], right_given[1:])
        )
    )


def _one_character_author_edit(cited_author: object, observed_author: object) -> bool:
    cited_parts = _fully_spelled_author_parts(cited_author)
    observed_parts = _fully_spelled_author_parts(observed_author)
    if cited_parts is None or observed_parts is None:
        return False
    cited_given, cited_family = cited_parts
    observed_given, observed_family = observed_parts
    given_differs = cited_given != observed_given
    family_differs = cited_family != observed_family
    if given_differs == family_differs:
        return False
    if given_differs:
        if len(cited_given) != len(observed_given):
            return False
        differing_tokens = [
            index for index, (left, right) in enumerate(zip(cited_given, observed_given))
            if left != right
        ]
        if len(differing_tokens) != 1:
            return False
        index = differing_tokens[0]
        if not _one_alphabetic_character_edit(cited_given[index], observed_given[index]):
            return False
    if family_differs and not _one_alphabetic_character_edit(cited_family, observed_family):
        return False
    return True


def _one_character_author_list_difference(cited: object, observed: object) -> bool:
    """Accept at most two record typos, each one alphabetic character in one author."""
    cited_authors = _author_comparison_items(cited)
    observed_authors = _author_comparison_items(observed)
    if (
        cited_authors is None or observed_authors is None
        or len(cited_authors) < 2 or len(cited_authors) != len(observed_authors)
    ):
        return False
    comparisons = [
        _author_name_equivalent(left, right, allow_omitted_middle_initial=False)
        for left, right in zip(cited_authors, observed_authors)
    ]
    differing_indexes = [index for index, result in enumerate(comparisons) if result is False]
    if (
        not 1 <= len(differing_indexes) <= 2
        or len(differing_indexes) >= len(cited_authors)
        or any(result is not True for index, result in enumerate(comparisons) if index not in differing_indexes)
    ):
        return False
    if not all(
        _one_character_author_edit(cited_authors[index], observed_authors[index])
        for index in differing_indexes
    ):
        return False
    for index in range(len(cited_authors)):
        if index in differing_indexes:
            continue
        cited_peer = _fully_spelled_author_parts(cited_authors[index])
        observed_peer = _fully_spelled_author_parts(observed_authors[index])
        if cited_peer is None or observed_peer is None or cited_peer != observed_peer:
            return False
    for differing_index in differing_indexes:
        for index in range(len(cited_authors)):
            if index == differing_index:
                continue
            if (
                _author_name_equivalent(
                    cited_authors[differing_index], observed_authors[index],
                    allow_omitted_middle_initial=False,
                ) is not False
                or _author_name_equivalent(
                    cited_authors[index], observed_authors[differing_index],
                    allow_omitted_middle_initial=False,
                ) is not False
            ):
                return False
    return True
