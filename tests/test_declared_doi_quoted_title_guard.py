#!/usr/bin/env python3
# tests/test_declared_doi_quoted_title_guard.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A declared DOI never verifies green a titleless entry quoting another title."""

from __future__ import annotations

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve.adjudication_book_membership import _CONTAINER_START
from core.resolve.adjudication_declared_title import declared_doi_quoted_title_unexplained
from tests.test_resolve_declared_doi_entry_identity import (  # noqa: F401
    _ALPHAFOLD_DOI, _ESL_BOOK_DOI, _HIGGS_DOI, _accused, _offline, _resolve,
)

_BOOK_DOI = f"https://doi.org/{_ESL_BOOK_DOI}"
_UNRESOLVED = "identifier_error_unresolved"


@pytest.mark.parametrize("raw", [
    # A Harvard byline no reader closes: no title is read.
    "Smith-Doe & Partners (2009) 'Invented chapter of things', "
    f"The Elements of Statistical Learning. New York: Springer, pp. 1-9. {_BOOK_DOI}",
])
def test_titleless_entry_quoting_another_title_is_unverified_never_accused(raw):
    assert default_parse_references(raw)[0]["title"] is None
    result = _resolve(raw)

    assert not _accused(result)
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] == _UNRESOLVED


def test_given_first_byline_quoting_another_title_is_unverified_never_accused():
    # Since the A5 title guard Parse reads the invented quoted title of this byline.
    raw = (f'John A. Smith, Jane Doe. "Invented Chapter of Things." The Elements of Statistical Learning, '
           f"Springer, 2009, pp. 1-9. {_BOOK_DOI}")
    assert "Invented Chapter of Things" in default_parse_references(raw)[0]["title"]
    result = _resolve(raw)

    assert not _accused(result)
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] == _UNRESOLVED


@pytest.mark.parametrize("raw", [
    # DOI-only citations without a quoted title keep their current behaviour.
    f"P. W. Higgs, Phys. Rev. Lett. 13, 508 (1964). doi:{_HIGGS_DOI}",
    f"Jumper J, Evans R, Pritzel A. Nature. 2021;596(7873):583-589. doi:{_ALPHAFOLD_DOI}",
    # The quoted title is the record's own title.
    "Jumper, J., Evans, R. and Pritzel, A. (2021) 'Highly accurate protein structure prediction "
    f"with AlphaFold', Nature, 596(7873), pp. 583-589. doi:{_ALPHAFOLD_DOI}",
])
def test_doi_only_entry_or_one_quoting_the_records_title_is_unchanged(raw):
    result = _resolve(raw)

    assert result["status"] == "resolved"
    assert result["reference_status_tag"] == "verified"


_HARVARD_BOOK = "(2009) '{title}', {mark}The Elements of Statistical Learning. New York: Springer, pp. {pages}. "
_ESL_AUTHORS = "Hastie, T., Tibshirani, R. and Friedman, J. "


@pytest.mark.parametrize("mark", ["in ", "In: ", ""])
def test_real_harvard_chapter_cited_with_its_book_doi_is_yellow(mark):
    raw = _ESL_AUTHORS + _HARVARD_BOOK.format(title="Boosting and additive trees", mark=mark,
                                              pages="337-387") + _BOOK_DOI
    assert default_parse_references(raw)[0]["title"] == "Boosting and additive trees"

    result = _resolve(raw)

    assert not _accused(result)
    assert result["reference_status_tag"] == "verified_with_identifier_error"


@pytest.mark.parametrize("mark", ["in ", "In: ", ""])
def test_invented_harvard_chapter_by_other_authors_is_unverified_never_accused(mark):
    raw = "Smith, J. and Doe, A. " + _HARVARD_BOOK.format(
        title="Invented chapter of things", mark=mark, pages="1-9") + _BOOK_DOI
    assert default_parse_references(raw)[0]["title"] == "Invented chapter of things"

    result = _resolve(raw)

    assert not _accused(result)
    assert result["reference_status_tag"] == _UNRESOLVED


def test_harvard_article_with_another_title_follows_the_apa_outcome():
    tail = f"Nature, 596(7873), pp. 583-589. doi:{_ALPHAFOLD_DOI}"
    harvard = _resolve(f"Jumper, J., Evans, R. and Pritzel, A. (2021) 'Invented study of protein things', {tail}")
    apa = _resolve("Jumper, J., Evans, R., & Pritzel, A. (2021). Invented study of protein things. "
                   f"Nature, 596(7873), 583-589. https://doi.org/{_ALPHAFOLD_DOI}")

    assert (harvard["status"], harvard["reference_status_tag"]) == (apa["status"], apa["reference_status_tag"])
    assert not _accused(harvard) and harvard["reference_status_tag"] == _UNRESOLVED


@pytest.mark.parametrize("before, starts", [
    ("Boosting and additive trees', in", True),
    ("Boosting and additive trees,\u201d in", True),
    ("Boosting and additive trees. In:", True),
    ("Boosting trees in", False),          # prose "in" inside a longer title
    ("Boosting trees, within", False),
])
def test_harvard_lowercase_in_starts_a_container_only_after_a_break(before, starts):
    assert bool(_CONTAINER_START.search(before)) is starts


_TARGET = {"matched_title": "Highly accurate protein structure prediction with AlphaFold"}


@pytest.mark.parametrize("raw, unexplained", [
    ("Jumper J. 'Highly accurate protein structure', Nature.", False),   # a part of the record's title
    ("Jumper J. 'A study of things', Nature.", True),
    ("Jumper J. \u201cA study of things,\u201d Nature.", True),
    ("Jumper J. 'Two words', Nature.", False),                           # fewer than three words
    # An apostrophe inside the quoted title (straight or curly) never hides it.
    ("Jumper J. 'The author's new theory of things', Nature.", True),
    ("Jumper J. \u2018The author\u2019s new theory of things\u2019, Nature.", True),
    # The record's title with a subtitle the record does not register is the record's.
    ("Jumper J. 'Highly accurate protein structure prediction with AlphaFold: a review', Nature.", False),
    ("O'Brien J, Doe's A, the authors' text. Nature.", False),           # apostrophes are no quotes
    ("Jumper J. Nature 2021.", False),
])
def test_quoted_title_predicate(raw, unexplained):
    ref = {"title": None, "raw_entry": raw, "doi": _ALPHAFOLD_DOI}

    assert declared_doi_quoted_title_unexplained(ref, _TARGET) is unexplained


def test_a_read_title_leaves_the_predicate_to_the_title_comparison():
    ref = {"title": "A study of things", "raw_entry": "Jumper J. 'A study of things', Nature.",
           "doi": _ALPHAFOLD_DOI}

    assert declared_doi_quoted_title_unexplained(ref, _TARGET) is False


@pytest.mark.parametrize("byline", [
    # The record's own authors and coordinates prove nothing about a title the entry does not print.
    "John Jumper, Richard Evans and Alexander Pritzel",
    "Mary Invented, Paul Madeup and Anna Nobody",
])
def test_coordinates_never_verify_a_titleless_entry_quoting_another_title(byline):
    raw = (f"{byline} (2021) 'Invented study of protein things', Nature, 596(7873), pp. 583-589. "
           f"doi:{_ALPHAFOLD_DOI}")
    result = _resolve(raw)

    assert not _accused(result)
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] == _UNRESOLVED


def test_a_possessive_quoted_title_is_the_records_when_one_reading_is():
    # "'Workers' Compensation ...'" closes after "Workers" or after the title: the longer reading is the record's.
    target = {"matched_title": "Workers' compensation reform in practice"}
    quoted = "Smith J. 'Workers' Compensation reform in practice', eLife."
    ref = {"title": None, "raw_entry": quoted, "doi": _ALPHAFOLD_DOI}

    assert declared_doi_quoted_title_unexplained(ref, target) is False
    assert declared_doi_quoted_title_unexplained(
        dict(ref, raw_entry=quoted.replace("reform in practice", "of invented things")), target) is True


def test_given_first_harvard_chapter_stays_unverified():
    raw = ("John A. Smith and Jane Doe (2009) 'Invented chapter of things', The Elements of Statistical "
           f"Learning. New York: Springer, pp. 1-9. {_BOOK_DOI}")
    assert default_parse_references(raw)[0]["title"] in {None, "Invented chapter of things"}
    result = _resolve(raw)

    assert not _accused(result)
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] == _UNRESOLVED
