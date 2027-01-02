# tests/test_journal_same_names.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Names of one journal that differ by more than an abbreviation are one journal.

Responses are synthetic; no network is used.
"""
from __future__ import annotations

import json

import pytest

from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.matching import occupant_identity
from core.resolve.matching.coordinates import _cited_coordinate_comparisons
from core.resolve.matching.occupant_identity import journals_positively_equal, listed_as_one_journal
from tests import test_unanswered_crossref_search as unanswered

_SAME = [
    ("Tumori", "Tumori Journal"),
    ("Angew Chem Int Ed Engl", "Angewandte Chemie International Edition"),
    ("Q J Med", "QJM: An International Journal of Medicine"),
    ("Clin Orthop", "Clinical Orthopaedics and Related Research"),
]
_DIFFERENT = [
    ("Cancer", "The Cancer Journal"),
    ("Tumori", "Cancer"),
    ("Cell", "Cell Reports"),
    ("Angewandte Chemie", "Angewandte Chemie International Edition"),
    ("Clin Orthop", "Clinical Oral Implants Research"),
    ("Q J Med", "Quarterly Journal of Experimental Physiology"),
    ("Heart", "Heart Rhythm"),
    ("J Trauma", "Journal of Traumatic Stress"),
]


def _container_status(cited, registered):
    ref = {"cited_coordinates": [{"kind": "container", "normalized_value": cited}]}
    return _cited_coordinate_comparisons(ref, {"container-title": [registered]})[0]["status"]


@pytest.mark.parametrize("cited, registered", _SAME + [
    ("Br J Urol", "BJU International"),
    ("Br Heart J", "Heart"),
    ("Dtsch Med Wochenschr", "DMW - Deutsche Medizinische Wochenschrift"),
])
def test_a_listed_name_is_the_same_journal(cited, registered):
    assert journals_positively_equal(cited, registered)
    assert journals_positively_equal(registered, cited)
    assert _container_status(cited, registered) == "match"


@pytest.mark.parametrize("cited, registered", _DIFFERENT)
def test_another_title_stays_another_journal(cited, registered):
    assert not listed_as_one_journal(cited, registered)
    assert not journals_positively_equal(cited, registered)
    assert _container_status(cited, registered) != "match"


def test_a_name_belongs_to_one_journal_only():
    groups = occupant_identity._ONE_JOURNAL_NAMES
    assert all(len(names) > 1 and () not in names for names in groups)
    assert sum(map(len, groups)) == len(frozenset().union(*groups))


def _resolve(monkeypatch, cited, registered, *, doi, pages):
    """Resolve the entry citing ``cited`` while Crossref registers the work under ``registered``."""
    declared = {"right": unanswered._FOUND_DOI, "wrong": unanswered._DOI, None: None}[doi]
    record = {**unanswered._WORK, "DOI": unanswered._FOUND_DOI, "container-title": [registered],
              "published-print": {"date-parts": [[2021]]}}
    if not pages:
        del record["page"]
    raw = (f"Attia ZI, Kapa S, Lopez-Jimenez F. {unanswered._TITLE}. {cited}. 2021;27(1):49-58."
           + (f" doi:{declared}" if declared else ""))
    monkeypatch.setattr(unanswered, "_RAW", raw)
    monkeypatch.setattr(unanswered, "_DOI", declared)
    monkeypatch.setattr(unanswered, "_WORK", record)
    return unanswered._resolve(
        monkeypatch, None, searches=dict.fromkeys(unanswered._SEARCHES, [record]),
        registry=(200, json.dumps({"message": record})))


def _fields(verdict):
    return [finding["params"].get("field") for finding in verdict["findings"]]


@pytest.mark.parametrize("cited, registered", _SAME)
def test_a_lost_doi_digit_stays_an_identifier_error(monkeypatch, cited, registered):
    result = _resolve(monkeypatch, cited, registered, doi="wrong", pages=False)

    assert (result["reference_status_tag"], bibliographic_verdict(result)["level"]) == (
        "identifier_error_weak_metadata", 4)


@pytest.mark.parametrize("doi", ["right", None], ids=["right doi", "no doi"])
@pytest.mark.parametrize("cited, registered", _SAME)
def test_the_right_entry_has_no_journal_error(monkeypatch, cited, registered, doi):
    verdict = bibliographic_verdict(_resolve(monkeypatch, cited, registered, doi=doi, pages=True))

    assert verdict["level"] in (1, 2)
    assert "container" not in _fields(verdict)


def test_another_journal_still_contradicts_a_lost_doi(monkeypatch):
    result = _resolve(monkeypatch, "Cancer", "The Cancer Journal", doi="wrong", pages=False)

    assert (result["reference_status_tag"], bibliographic_verdict(result)["level"]) == (
        "suspected_fabricated", 5)


def test_another_journal_is_still_a_field_error(monkeypatch):
    verdict = bibliographic_verdict(
        _resolve(monkeypatch, "Cancer", "The Cancer Journal", doi="right", pages=True))

    assert verdict["level"] == 3
    assert "container" in _fields(verdict)
