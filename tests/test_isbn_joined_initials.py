# tests/test_isbn_joined_initials.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The declared PMID/ISBN record against the byline and coordinates of the entry."""

from __future__ import annotations

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve.adjudication_declared_identifier import (
    AGREES, CONTRADICTED, UNCORROBORATED, declared_identifier_verdict,
)
from core.resolve.matching.titles import title_overlap

_RECORD = {
    "status": "resolved", "via": "openlibrary",
    "matched_title": "Statistical Methods for Research Workers", "matched_year": 1925,
    "matched_authors": ["Ronald A Fisher", "Frank Yates"],
    "matched_author_records": [{"name": "Ronald A Fisher"}, {"name": "Frank Yates"}],
}


@pytest.mark.parametrize("byline, expected", [
    ("Fisher RA", AGREES), ("Fisher, RA", AGREES), ("Fisher R.A.", AGREES),
    ("RA Fisher", AGREES), ("FISHER RA", AGREES),
    ("Fisher RA, editor", AGREES), ("Fisher RA, Yates F, editors", AGREES),
    ("Kendall MG, editor", CONTRADICTED),
    # The first initial agrees, as in "Fisher, R. Z. (1925)".
    ("Fisher RZ", AGREES),
    # Foreign initials, and an author's initials beside another author's name.
    ("Fisher ZQ", CONTRADICTED), ("Yates RA", CONTRADICTED),
    ("Fisher ZQ, Yates F", CONTRADICTED), ("Kendall RA", CONTRADICTED),
])
def test_translated_book_under_its_own_author_is_not_accused(byline, expected):
    raw = (f"{byline}. Metodi statistici per ricercatori e studiosi. "
           "Edinburgh: Oliver and Boyd; 1925. ISBN 978-0-387-84857-0.")
    [reference] = default_parse_references(raw)
    overlap = title_overlap(_RECORD["matched_title"], raw)

    assert declared_identifier_verdict(reference, _RECORD, overlap) == expected


_ARTICLE = {
    "status": "resolved", "via": "europepmc", "pmid": "30601736",
    "matched_title": "Sparse coding of odour mixtures in the insect brain", "matched_year": 2019,
    "matched_authors": ["Smith J", "Doe A"],
    "matched_author_records": [{"family": "Smith", "given": "J"}, {"family": "Doe", "given": "A"}],
    "matched_venue": "Nature", "matched_volume": "512", "matched_issue": "3", "matched_page": "18-20",
}


@pytest.mark.parametrize("entry", [
    "Smith J, Doe A. Nature. 2019;999(3):18-20.",
    "Smith J, Doe A. Nature. 2011;512(3):18-20.",
    "Smith J, Doe A. Nature. 2011;999(3):18-20.",
    "Higgs PW. Phys Rev Lett. 1964;13(16):508-509.",
])
def test_an_entry_without_a_title_is_never_another_work_than_its_pmid(entry):
    [reference] = default_parse_references(f"{entry} PMID: 30601736.")
    reference = {**reference, "title": None}
    overlap = title_overlap(_ARTICLE["matched_title"], entry)

    assert declared_identifier_verdict(reference, _ARTICLE, overlap) == UNCORROBORATED


@pytest.mark.parametrize("entry", [
    "Иванов ИИ, Петров ПП. Журнал неврологии и психиатрии. 2015;999(3):10-18.",
    "Иванов ИИ, Петров ПП. Журнал неврологии и психиатрии им. С.С. Корсакова. 2015;999(3):10-18.",
    "Иванов ИИ, Петров ПП. Журнал неврологии и психиатрии. Нижний Новгород. 2015;999(3):10-18.",
    "Παπαδόπουλος Γ, Νικολάου Κ. Αρχεία Ελληνικής Ιατρικής. Αθήνα. 2015;999(3):10-18.",
    "Marchetti L, Thompson RK. Лечение депрессии у пожилых пациентов. Lancet. 2011;377(4):101-109.",
])
def test_words_in_another_script_are_never_proof_of_another_title(entry):
    """They may be the journal's own name, which the record gives transliterated."""
    [reference] = default_parse_references(f"{entry} PMID: 30601736.")
    overlap = title_overlap(_ARTICLE["matched_title"], entry)

    assert declared_identifier_verdict(reference, _ARTICLE, overlap) == UNCORROBORATED


@pytest.mark.parametrize("entry, byline, title", [
    ("Smith J, Doe AB. N Engl J Med. 2011;999(3):700-720.", "Smith J, Doe AB", None),
    ("Marchetti L, Thompson RK. N Engl J Med. 2011;999(3):700-720.", "Marchetti L, Thompson RK", None),
    ("Higgs PW. Phys Rev Lett. 1964;13(16):508-509.", "Higgs PW", "Higgs PW"),
])
def test_a_byline_or_a_journal_read_as_the_title_is_no_title(entry, byline, title):
    [reference] = default_parse_references(f"{entry} PMID: 30601736.")
    overlap = title_overlap(_ARTICLE["matched_title"], entry)

    assert reference["title"] == title
    for read_as_title in (title, byline):
        reference["title"] = read_as_title
        assert declared_identifier_verdict(reference, _ARTICLE, overlap) == UNCORROBORATED


@pytest.mark.parametrize("entry, journal_or_label", [
    ("Higgs, P. W. (1964). Physical Review Letters, 13(16), 508-509.",
     "Physical Review Letters, 13(16), 508-509"),
    ("P. W. Higgs, Phys. Rev. Lett. 13, 508 (1964).", "Phys. Rev. Lett. 13"),
    ("Терапевтический архив. 2011;83(4):10-15.", "PMID: 30601736"),
])
def test_an_entry_read_without_a_title_does_not_contradict_the_pmid(entry, journal_or_label):
    [reference] = default_parse_references(f"{entry} PMID: 30601736.")
    overlap = title_overlap(_ARTICLE["matched_title"], entry)

    assert reference["title"] is None
    # Nor would it if the journal or the identifier's label were read as the title.
    for title in (None, journal_or_label):
        assert declared_identifier_verdict(
            {**reference, "title": title}, _ARTICLE, overlap) == UNCORROBORATED


@pytest.mark.parametrize("entry", [
    "Smith J, Doe A. Deep learning for protein structure prediction. Nature. 2011;999(3):700-720.",
])
def test_the_title_of_another_work_still_contradicts_the_pmid(entry):
    [reference] = default_parse_references(f"{entry} PMID: 30601736.")
    overlap = title_overlap(_ARTICLE["matched_title"], entry)

    assert reference["title"]
    assert declared_identifier_verdict(reference, _ARTICLE, overlap) == CONTRADICTED
