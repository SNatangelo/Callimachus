# core/resolve/matching/occupant_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Positive identity of a coordinate occupant's journal and first author.

The graded wrong-title rule (``coordinate_occupant.occupant_relation``) reads an
occupant as the cited work only when its journal and first author are
positively the cited ones.  The comparisons used elsewhere are tolerant on
purpose, because there they only refuse to call two values different: a
container comparison is "inconclusive" for any two names sharing a word and an
abbreviation shape ("Intensive Care Med" against "Critical Care Medicine"),
and the profile's author test is a substring test ("Rho" inside "Rhodes").
A positive identity needs the stricter questions answered here.
"""

from __future__ import annotations

import re
import unicodedata

from .authors import _expand_german_umlauts, _name_family
from ..word_lists import record_list, word_list

# Words an abbreviated journal title routinely omits.
_JOURNAL_FUNCTION_WORDS = frozenset(word_list("venue_words", "small_words_in_occupied_journals"))
_MIN_CONTRACTION = 3


def _words(text: object) -> list[str]:
    folded = unicodedata.normalize("NFKD", str(text or ""))
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", folded.casefold().replace("&", " and ")).split()


def _collapse_initials(words: list[str]) -> list[str]:
    """Join runs of single letters: "U S A" is printed for "USA"."""
    out: list[str] = []
    run = ""
    for word in words:
        if len(word) == 1 and word.isalpha():
            run += word
            continue
        if run:
            out.append(run)
            run = ""
        out.append(word)
    if run:
        out.append(run)
    return out


def _journal_words(text: object) -> list[str]:
    # Runs of single letters are one printed acronym ("U S A" for "USA"),
    # joined before function words are dropped so its "a" is kept.
    return [word for word in _collapse_initials(_words(text)) if word not in _JOURNAL_FUNCTION_WORDS]


def _abbreviates_word(short: str, long: str) -> bool:
    """Whether ``short`` is ``long`` or its ISO 4 style abbreviation.

    A truncation keeps the start of the word ("Med" for "Medicine", "J" for
    "Journal"); a contraction keeps its first letter and later letters in
    order ("Natl" for "National").  A contraction needs three letters.
    """
    if short == long:
        return True
    if not short.isalpha() or not long.isalpha() or len(short) >= len(long):
        return False
    if long.startswith(short):
        return True
    if len(short) < _MIN_CONTRACTION or short[0] != long[0]:
        return False
    remaining = iter(long[1:])
    return all(char in remaining for char in short[1:])


def _aligned(short: list[str], long: list[str]) -> bool:
    """Whether every word of ``short`` abbreviates the aligned words of ``long``.

    A word may abbreviate one word, or be the initials of two or more
    consecutive words ("USA" for "United States America").  Both sides must be
    consumed completely: a name with an extra or a missing word is another
    title.
    """
    memo: dict[tuple[int, int], bool] = {}

    def walk(i: int, j: int) -> bool:
        if (i, j) in memo:
            return memo[(i, j)]
        if i == len(short) or j == len(long):
            result = i == len(short) and j == len(long)
        else:
            word = short[i]
            result = _abbreviates_word(word, long[j]) and walk(i + 1, j + 1)
            span = len(word)
            if not result and span >= 2 and word.isalpha() and j + span <= len(long):
                initials = "".join(item[0] for item in long[j:j + span])
                result = initials == word and walk(i + 1, j + span)
        memo[(i, j)] = result
        return result

    return walk(0, 0)


# Whole names of one journal each, which differ by more than an abbreviation.
_ONE_JOURNAL_NAMES = tuple(
    frozenset(tuple(_journal_words(name)) for name in record["names"])
    for record in record_list("venue_words", "names_of_one_journal", ("names",))
)


def listed_as_one_journal(cited: object, matched: object) -> bool:
    """Whether both whole names are listed as names of one journal."""
    pair = {tuple(_journal_words(cited)), tuple(_journal_words(matched))}
    return any(pair <= names for names in _ONE_JOURNAL_NAMES)


def journals_positively_equal(cited: object, matched: object) -> bool:
    """Whether one journal name is the other, its abbreviation word by word, or listed with it."""
    cited_words = _journal_words(cited)
    matched_words = _journal_words(matched)
    if not cited_words or not matched_words:
        return False
    if cited_words == matched_words or listed_as_one_journal(cited, matched):
        return True
    return _aligned(cited_words, matched_words) or _aligned(matched_words, cited_words)


# A hyphen joining two words of a double-barrelled family ("Garcia-Lopez"),
# not the hyphen of hyphenated initials ("J.-P.").
_FAMILY_HYPHEN = re.compile(r"(?<=[^\W\d_]{2})-(?=[^\W\d_]{2})")


def _family_forms(name: object, *, printed: bool) -> set[tuple[str, ...]]:
    """Folded word forms of a family name, with and without umlaut digraphs.

    A printed author name ("Rhodes A", "van den Berg, J.") is reduced to its
    family by ``_name_family``; a registered family is used as given.
    """
    if not isinstance(name, str) or not name.strip():
        return set()
    forms = set()
    for text in (name, _expand_german_umlauts(name)):
        text = _FAMILY_HYPHEN.sub(" ", text)
        forms.add(tuple(_words(_name_family(text) if printed else text)))
    return {form for form in forms if form}


def _contains_words(outer: tuple[str, ...], inner: tuple[str, ...]) -> bool:
    size = len(inner)
    return any(outer[index:index + size] == inner for index in range(len(outer) - size + 1))


def first_authors_positively_equal(cited_name: object, matched_family: object) -> bool:
    """Whether the cited first author's family is the occupant's, word for word.

    Particles and double-barrelled names may be printed in part ("Berg" for
    "van den Berg", "Garcia" for "Garcia-Lopez"), but only as whole words:
    "Rho" is not "Rhodes".
    """
    cited_forms = _family_forms(cited_name, printed=True)
    matched_forms = _family_forms(matched_family, printed=False)
    for cited in cited_forms:
        for matched in matched_forms:
            if cited == matched:
                return True
            shorter, longer = sorted((cited, matched), key=len)
            if all(len(word) >= 2 for word in shorter) and _contains_words(longer, shorter):
                return True
    return False
