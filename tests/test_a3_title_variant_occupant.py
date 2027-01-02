# tests/test_a3_title_variant_occupant.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Graded wrong-title rule for a coordinate occupant.

When the first author and every cited coordinate match the occupant:
1. a title differing only by subtitle, truncation or a leading article is the
   cited work (no accusation);
2. a title sharing at least 70% of one side's distinctive words is the cited
   work with a title error (resolved with a yellow title warning);
3. any other title names another work (suspected fabrication stays).
"""
from __future__ import annotations

import json

import pytest

from core.infra.db.resolve_attempt_storage import validate_resolve_attempts
from core.resolve import service as resolve
from core.resolve.matching.coordinate_occupant import (
    TITLE_VARIANT_IDENTITY_BASIS,
    TITLE_VARIANT_MIN_OVERLAP,
    occupant_relation, record_relation,
)
from core.resolve.matching.profiles import _metadata_match_profile
from core.resolve.matching.titles import title_overlap
from core.resolve import providers
from core.resolve.providers import crossref_metadata
from core.resolve.providers._pubmed import coordinates as pubmed_coordinates

_SSC = (
    "Surviving Sepsis Campaign: International Guidelines for Management of "
    "Sepsis and Septic Shock: 2016"
)
_E2_TITLE = "Recommendations for the care of adult patients with sepsis: 2016 update"
_AUTHORS = ("Rhodes", "Evans", "Alhazzani", "Levy")


def _ref(title: str, *, first_author: str = "Rhodes", pages: str = "304-377",
         issue: str = "3") -> dict:
    authors = (first_author, *_AUTHORS[1:])
    return {
        "id": "e2", "ref_number": 1, "source_kind": "article_like",
        "source_type": "article", "year": 2017, "title": title,
        "ay_surname": first_author, "authors": list(authors),
        "first_author": first_author,
        "raw_entry": (
            f"{first_author} A, Evans LE, Alhazzani W, Levy MM, et al. {title}. "
            f"Intensive Care Med. 2017;43({issue}):{pages}."
        ),
        "cited_coordinates": [
            {"kind": "container", "normalized_value": "Intensive Care Med"},
            {"kind": "volume", "normalized_value": "43"},
            {"kind": "issue", "normalized_value": issue},
            {"kind": "article_page_range", "normalized_value": pages},
        ],
    }


def _candidate(title: str = _SSC, *, page: str = "304-377", issue: str = "3") -> dict:
    return {
        "status": "resolved", "via": "pubmed_citation_match",
        "matched_title": title, "matched_authors": list(_AUTHORS),
        # A PubMed record carries the NLM title and its ISO abbreviation.
        "matched_year": 2017, "matched_venue": "Intensive care medicine",
        "matched_journal_abbrev": "Intensive Care Med", "matched_volume": "43", "matched_issue": issue, "matched_page": page,
        "pmid": "28101605",
    }


def _occupancy(ref: dict, candidate: dict) -> dict:
    return pubmed_coordinates.pubmed_coordinate_occupancy_search(
        ref, None,
        citation_match=lambda **_kwargs: dict(candidate),
        normalize_doi=resolve._normalize_doi_value,
    )


def _relation(
    ref: dict, occupant_title: str, candidate: dict | None = None, grade=occupant_relation,
) -> str:
    candidate = candidate or _candidate(occupant_title)
    msg = {
        "title": [occupant_title],
        "author": [{"family": name} for name in candidate["matched_authors"]],
        "published": {"date-parts": [[candidate["matched_year"]]]},
        "container-title": [candidate["matched_venue"]],
        "volume": candidate["matched_volume"], "issue": candidate["matched_issue"],
        "page": candidate["matched_page"],
    }
    profile = _metadata_match_profile(ref, msg, occupant_title)
    return grade(ref, profile, occupant_title, title_overlap)


def _only_unconfirmed(ref: dict, occupant_title: str, candidate: dict | None = None) -> bool:
    """The record confirms nothing, and its title is too close to accuse."""
    return (
        _relation(ref, occupant_title, candidate, record_relation) == "other_work"
        and _relation(ref, occupant_title, candidate) == "cited_work"
    )


# --- Tier 3: e2 itself stays another work ------------------------------------


def test_e2_reworded_title_with_same_author_and_coordinates_stays_accused():
    ref = _ref(_E2_TITLE)
    assert _relation(ref, _SSC) == "other_work"
    result = _occupancy(ref, _candidate())
    assert result["status"] == "resolved"
    assert "identity_basis" not in result


def test_overlap_just_below_threshold_stays_accused():
    # 3 of 5 distinctive cited words (0.60) are in the occupant title.
    title = "Sepsis campaign guidelines for paediatric units"
    assert max(title_overlap(title, _SSC), title_overlap(_SSC, title)) < TITLE_VARIANT_MIN_OVERLAP
    assert _relation(_ref(title), _SSC) == "other_work"


# --- Tier 1: same title up to subtitle, truncation, article, punctuation ------


def test_subtitle_only_citation_stays_clean():
    ref = _ref("Surviving Sepsis Campaign")
    assert _relation(ref, _SSC) == "cited_work"
    result = _occupancy(ref, _candidate())
    assert result["status"] == "unverified"
    # The cited work itself, not a title variant: it blocks accusations only.
    assert result["identity_basis"] == "coordinate_occupant_cited_work"


def test_spaced_hyphen_subtitle_is_a_subtitle():
    occupant = (
        "Prone positioning in severe acute respiratory distress syndrome - a "
        "multicentre randomised trial of mortality, oxygenation, long-term "
        "functional recovery and quality of life in adults"
    )
    cited = "Prone positioning in severe acute respiratory distress syndrome"
    assert title_overlap(occupant, cited) < 0.50
    assert _relation(_ref(cited), occupant) == "cited_work"


def test_truncated_title_is_the_same_title():
    occupant = (
        "Effect of intensive versus standard blood pressure control on "
        "cardiovascular outcomes and all cause mortality among older hypertensive "
        "adults with chronic kidney disease in rural communities"
    )
    cited = (
        "Effect of intensive versus standard blood pressure control on "
        "cardiovascular outcomes"
    )
    assert title_overlap(occupant, cited) < 0.50
    assert _relation(_ref(cited), occupant) == "cited_work"


def test_leading_article_case_and_diacritics_do_not_change_the_title():
    occupant = (
        "The Global Burden of Sépsis Survivors: estimates from 195 countries and "
        "territories across two decades of follow-up"
    )
    cited = "Global burden of sepsis survivors"
    assert _relation(_ref(cited), occupant) == "cited_work"


def test_same_main_title_with_a_different_subtitle_is_not_a_subtitle_variant():
    occupant = "Surviving Sepsis Campaign: research priorities for 2023"
    cited = "Surviving Sepsis Campaign: guidelines for children"
    assert _only_unconfirmed(_ref(cited, first_author="Vincent"), occupant)


def test_widened_title_forms_need_the_first_author():
    occupant = (
        "Effect of intensive versus standard blood pressure control on "
        "cardiovascular outcomes and all cause mortality among older hypertensive "
        "adults with chronic kidney disease in rural communities"
    )
    cited = (
        "Effect of intensive versus standard blood pressure control on "
        "cardiovascular outcomes"
    )
    assert _only_unconfirmed(_ref(cited, first_author="Vincent"), occupant)


@pytest.mark.parametrize(("cited", "occupant"), [
    (_SSC, _SSC),
    ("Surviving Sepsis Campaign", _SSC),
    ("Surviving Sepsis Campaign: International Guidelines for Management", _SSC),
    (_SSC.replace("Guidelines", "Guidlines"), _SSC),
    ("Linee guida per la gestione della sepsi", "[Guidelines for the management of sepsis]."),
    ("", _SSC),
    # A shorter title made of the record's own words, not a word prefix.
    ("International guidelines for septic shock management", _SSC),
])
@pytest.mark.parametrize("first_author", ["Rhodas", "Vincent"])
def test_a_pubmed_occupant_is_never_accused_on_the_author_alone(cited, occupant, first_author):
    # ECitMatch blanks an author it cannot match and answers for the pages: a
    # wrong or misread author then reaches the record of the cited work.
    result = _occupancy(_ref(cited, first_author=first_author), _candidate(occupant))
    assert result["status"] == "unverified"
    assert result["identity_basis"] == "coordinate_occupant_cited_work"


def test_an_unread_author_does_not_turn_a_shortened_title_into_another_work():
    ref = {**_ref(_VARIANT), "authors": [], "first_author": None}
    result = _occupancy(ref, _candidate())
    assert result["status"] == "unverified"
    assert result["identity_basis"] == "coordinate_occupant_cited_work"


@pytest.mark.parametrize(("occupant", "relation"), [
    # Too short to be scored: no shared word is another work, one may not be.
    ("Lung cancer", "other_work"),
    ("Sepsis care", "cited_work"),
    ("Sepsis", "cited_work"),
])
def test_a_short_occupant_title_accuses_only_when_it_shares_no_word(occupant, relation):
    assert title_overlap(occupant, _SSC) is None
    assert _relation(_ref(_SSC, first_author="Vincent"), occupant) == relation


@pytest.mark.parametrize("first_author", ["Rhodes", "Vincent"])
def test_a_pubmed_occupant_with_a_contradicting_title_stays_accused(first_author):
    result = _occupancy(_ref(_E2_TITLE, first_author=first_author), _candidate())
    assert result["status"] == "resolved"
    assert "identity_basis" not in result


# --- Tier 2: substantially overlapping title -> work exists, title error ------


_VARIANT = "Sepsis campaign guidelines: 2016 statement"


def test_overlapping_title_is_the_cited_work_with_a_title_error():
    ref = _ref(_VARIANT)
    assert title_overlap(_VARIANT, _SSC) >= TITLE_VARIANT_MIN_OVERLAP
    assert _relation(ref, _SSC) == "title_variant"
    result = _occupancy(ref, _candidate())
    assert result["status"] == "unverified"
    assert result["identity_basis"] == TITLE_VARIANT_IDENTITY_BASIS
    validate_resolve_attempts([result])


def test_title_variant_needs_the_first_author():
    assert _only_unconfirmed(_ref(_VARIANT, first_author="Vincent"), _SSC)


def test_title_variant_needs_the_complete_page_range():
    ref = _ref(_VARIANT, pages="304-376")
    assert _only_unconfirmed(ref, _SSC)
    result = _occupancy(ref, _candidate())
    assert result["status"] == "unverified"
    assert result["identity_basis"] == "coordinate_occupant_cited_work"


def test_title_variant_needs_the_issue():
    ref = _ref(_VARIANT, issue="2")
    assert _only_unconfirmed(ref, _SSC, _candidate(issue="3"))
    # A different issue never confirms the occupancy tuple either.
    result = _occupancy(ref, _candidate(issue="3"))
    assert result["status"] == "unverified"
    assert result["identity_basis"] == "coordinate_occupant_cited_work"


def test_abbreviated_journal_does_not_block_a_title_variant():
    candidate = {**_candidate(), "matched_venue": "Intensive Care Medicine"}
    assert _relation(_ref(_VARIANT), _SSC, candidate) == "title_variant"


def test_failed_pubmed_query_is_not_hidden_behind_a_title_variant():
    answers = iter([
        _candidate(),
        {"status": "unresolved", "via": "pubmed_citation_match", "reason": "HTTP 503"},
    ])
    result = pubmed_coordinates.pubmed_coordinate_occupancy_search(
        _ref(_VARIANT), None,
        citation_match=lambda **_kwargs: next(answers),
        normalize_doi=resolve._normalize_doi_value,
    )
    assert result["status"] == "unresolved"
    assert "identity_basis" not in result


def test_registry_keeps_only_an_unverified_title_variant_marker():
    variant = {
        "status": "unverified", "via": "crossref_coordinate_occupancy",
        "reason": "variant", "identity_basis": TITLE_VARIANT_IDENTITY_BASIS,
    }
    assert providers._normalize_coordinate_occupancy(crossref_metadata, variant) == variant
    for forged in (
        {**variant, "status": "resolved", "matched_title": _SSC, "metadata_match": {}},
        {**variant, "identity_basis": "web_search"},
    ):
        normalized = providers._normalize_coordinate_occupancy(crossref_metadata, forged)
        assert normalized["status"] == "unresolved"


def test_crossref_title_variant_is_not_an_accusation(monkeypatch):
    work = {
        "DOI": "10.1007/s00134-017-4683-6", "title": [_SSC],
        "author": [{"family": name} for name in _AUTHORS],
        "container-title": ["Intensive Care Medicine"], "volume": "43", "issue": "3",
        "page": "304-377", "published": {"date-parts": [[2017]]},
    }
    body = json.dumps({"message": {"total-results": 1, "items": [work]}})
    monkeypatch.setattr("core.resolve.service._get", lambda _url: (200, body))
    ref = _ref(_VARIANT)
    ref["cited_coordinates"][0]["normalized_value"] = "Intensive Care Medicine"
    result = crossref_metadata.occupy_coordinates(ref)
    assert result["status"] == "unverified"
    assert result["identity_basis"] == TITLE_VARIANT_IDENTITY_BASIS
    assert result["doi"] == "10.1007/s00134-017-4683-6"


def _finalize(monkeypatch, title: str) -> dict:
    monkeypatch.setattr(
        pubmed_coordinates, "pubmed_coordinate_correction_search",
        lambda _ref, **_kwargs: None,
    )
    monkeypatch.setattr(resolve, "_pubmed_citation_match", lambda **_kwargs: _candidate())
    monkeypatch.setattr(resolve.resolver_modules, "occupy_coordinates", lambda _ref: [])
    monkeypatch.setattr(resolve, "_issue_attestation_checks", lambda _ref, _status: [])
    unverified = {"status": "unverified", "via": "crossref_metadata", "reason": "none"}
    return resolve._finalize_resolution(_ref(title), dict(unverified), [dict(unverified)])


def test_finalize_resolves_title_variant_with_a_yellow_title_warning(monkeypatch):
    output = _finalize(monkeypatch, _VARIANT)
    assert output["status"] == "resolved"
    assert output["title_flag"] == "warn"
    # Existing yellow outcome: resolved, title warning, identity not admitted.
    assert output["reference_status_tag"] == "weak_metadata_match"
    adjudication = output["evidence_profile"]["bibliographic_adjudication"]
    assert adjudication["outcome"] != "refuted"
    assert not adjudication["refutations"]
    validate_resolve_attempts(output["attempts"])


def test_finalize_keeps_e2_suspected_fabricated(monkeypatch):
    output = _finalize(monkeypatch, _E2_TITLE)
    assert output["status"] == "unverified"
    assert output["reference_status_tag"] == "suspected_fabricated"
    assert output["evidence_profile"]["bibliographic_adjudication"]["outcome"] == "refuted"


def test_finalize_adopts_crossref_and_pubmed_variants_of_one_title(monkeypatch):
    work = {
        "DOI": "10.1007/s00134-017-4683-6", "title": [_SSC],
        "author": [{"family": name} for name in _AUTHORS],
        "container-title": ["Intensive Care Medicine"], "volume": "43", "issue": "3",
        "page": "304-377", "published": {"date-parts": [[2017]]},
    }
    body = json.dumps({"message": {"total-results": 1, "items": [work]}})
    monkeypatch.setattr(
        pubmed_coordinates, "pubmed_coordinate_correction_search",
        lambda _ref, **_kwargs: None,
    )
    # PubMed prints the title with a closing period and the abbreviated
    # journal; the citation and Crossref give the full journal name.
    monkeypatch.setattr(
        resolve, "_pubmed_citation_match", lambda **_kwargs: _candidate(_SSC + "."),
    )
    monkeypatch.setattr("core.resolve.service._get", lambda _url, **_kwargs: (200, body))
    monkeypatch.setattr(
        resolve.resolver_modules, "occupy_coordinates",
        lambda ref: [providers._normalize_coordinate_occupancy(
            crossref_metadata, crossref_metadata.occupy_coordinates(ref),
        )],
    )
    monkeypatch.setattr(resolve, "_issue_attestation_checks", lambda _ref, _status: [])
    unverified = {"status": "unverified", "via": "crossref_metadata", "reason": "none"}
    ref = _ref(_VARIANT)
    ref["cited_coordinates"][0]["normalized_value"] = "Intensive Care Medicine"
    output = resolve._finalize_resolution(ref, dict(unverified), [dict(unverified)])
    variants = [
        item for item in output["attempts"]
        if item.get("identity_basis") == TITLE_VARIANT_IDENTITY_BASIS
    ]
    assert {item["via"] for item in variants} == {
        "pubmed_coordinate_occupancy", "crossref_coordinate_occupancy",
    }
    assert output["status"] == "resolved"
    assert output["title_flag"] == "warn"
    assert output["reference_status_tag"] == "weak_metadata_match"
