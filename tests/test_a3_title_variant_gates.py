# tests/test_a3_title_variant_gates.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Gates of the graded wrong-title rule.

A coordinate occupant is read as the cited work (tier 1) or as the cited work
with a title error (tier 2) only when the first author and every cited
coordinate positively match it.  Each gate below fails closed: the occupant
then confirms nothing, and it accuses nothing while its title may still be the
cited one.  A variant is never adopted while any occupancy search failed.
"""
from __future__ import annotations

from core.resolve import service as resolve
from core.resolve.matching.coordinate_occupant import TITLE_VARIANT_IDENTITY_BASIS
from core.resolve.matching.profiles import _metadata_match_profile
from core.resolve.occupancy_variant import title_variant_occupant
from core.resolve.providers._pubmed import coordinates as pubmed_coordinates

from tests.test_a3_title_variant_occupant import (
    _E2_TITLE,
    _SSC,
    _VARIANT,
    _candidate,
    _only_unconfirmed,
    _ref,
    _relation,
)

_LONG = (
    "Effect of intensive versus standard blood pressure control on "
    "cardiovascular outcomes and all cause mortality among older hypertensive "
    "adults with chronic kidney disease in rural communities"
)
_TRUNCATED = (
    "Effect of intensive versus standard blood pressure control on "
    "cardiovascular outcomes"
)


def _pubmed_variant() -> dict:
    return {
        "status": "unverified", "via": "pubmed_coordinate_occupancy",
        "reason": "variant", "matched_title": _SSC, "pmid": "28101605",
        "identity_basis": TITLE_VARIANT_IDENTITY_BASIS,
    }


def _crossref_variant() -> dict:
    return {
        "status": "unverified", "via": "crossref_coordinate_occupancy",
        "reason": "variant", "matched_title": _SSC,
        "doi": "10.1007/s00134-017-4683-6",
        "identity_basis": TITLE_VARIANT_IDENTITY_BASIS,
    }


# --- M1: a failed occupancy search of either provider blocks adoption --------


def test_variant_is_adopted_when_every_occupancy_search_completed():
    adopted = title_variant_occupant([
        _pubmed_variant(),
        {"status": "unverified", "via": "crossref_coordinate_occupancy", "reason": "none"},
    ])
    assert adopted is not None and adopted["status"] == "resolved"


def test_pubmed_variant_is_not_adopted_when_crossref_occupancy_failed():
    for status in ("unresolved", "ambiguous"):
        failed = {"status": status, "via": "crossref_coordinate_occupancy", "reason": "HTTP 503"}
        assert title_variant_occupant([_pubmed_variant(), failed]) is None
        assert title_variant_occupant([failed, _pubmed_variant()]) is None


def test_crossref_variant_is_not_adopted_when_pubmed_occupancy_failed():
    for status in ("unresolved", "ambiguous"):
        failed = {"status": status, "via": "pubmed_coordinate_occupancy", "reason": "HTTP 503"}
        assert title_variant_occupant([failed, _crossref_variant()]) is None


def test_finalize_keeps_variant_unadopted_and_unaccused_when_crossref_failed(monkeypatch):
    monkeypatch.setattr(
        pubmed_coordinates, "pubmed_coordinate_correction_search",
        lambda _ref, **_kwargs: None,
    )
    monkeypatch.setattr(resolve, "_pubmed_citation_match", lambda **_kwargs: _candidate())
    monkeypatch.setattr(
        resolve.resolver_modules, "occupy_coordinates",
        lambda _ref: [{
            "status": "unresolved", "via": "crossref_coordinate_occupancy",
            "reason": "Crossref returned HTTP 503",
        }],
    )
    monkeypatch.setattr(resolve, "_issue_attestation_checks", lambda _ref, _status: [])
    unverified = {"status": "unverified", "via": "crossref_metadata", "reason": "none"}
    output = resolve._finalize_resolution(_ref(_VARIANT), dict(unverified), [dict(unverified)])
    assert output["status"] == "unverified"
    assert output["reference_status_tag"] != "suspected_fabricated"
    assert output["evidence_profile"]["bibliographic_adjudication"]["outcome"] != "refuted"


# --- M2: the journal must positively be the cited one ------------------------


def test_another_journal_with_an_inconclusive_name_blocks_both_tiers():
    other_journal = {**_candidate(), "matched_venue": "Critical Care Medicine"}
    assert _only_unconfirmed(_ref(_VARIANT), _SSC, other_journal)
    other_journal_long = {**_candidate(_LONG), "matched_venue": "Critical Care Medicine"}
    assert _only_unconfirmed(_ref(_TRUNCATED), _LONG, other_journal_long)


def test_word_prefix_abbreviation_of_the_cited_journal_passes():
    full_name = {**_candidate(), "matched_venue": "Intensive Care Medicine"}
    assert _relation(_ref(_VARIANT), _SSC, full_name) == "title_variant"


# --- M3: the first author must be the same surname, not a substring ----------


def test_first_author_substring_is_not_the_same_author():
    assert _only_unconfirmed(_ref(_VARIANT, first_author="Rho"), _SSC)
    assert _only_unconfirmed(_ref(_TRUNCATED, first_author="Rho"), _LONG)


def test_first_author_surname_with_diacritics_passes():
    assert _relation(_ref(_VARIANT, first_author="Rhödes"), _SSC) == "title_variant"


# --- M5: tier 1 is gated on every coordinate, not only the first author ------


def test_tier_one_title_form_needs_the_complete_page_range():
    assert _only_unconfirmed(_ref(_TRUNCATED, pages="304-376"), _LONG)


def test_tier_one_title_form_needs_the_issue():
    ref = _ref(_TRUNCATED, issue="2")
    assert _only_unconfirmed(ref, _LONG, _candidate(_LONG, issue="3"))


def test_tier_one_title_form_needs_the_year():
    ref = _ref(_TRUNCATED)
    ref["year"] = 2016
    assert _only_unconfirmed(ref, _LONG)


def test_tier_one_title_form_needs_the_volume():
    ref = _ref(_TRUNCATED)
    ref["cited_coordinates"][1]["normalized_value"] = "42"
    assert _only_unconfirmed(ref, _LONG)


def test_tier_one_title_form_with_every_coordinate_is_the_cited_work():
    assert _relation(_ref(_TRUNCATED), _LONG) == "cited_work"


def test_failed_pubmed_query_before_a_variant_is_reported_as_incomplete():
    answers = iter([
        {"status": "unresolved", "via": "pubmed_citation_match", "reason": "HTTP 503"},
        _candidate(),
    ])
    result = pubmed_coordinates.pubmed_coordinate_occupancy_search(
        _ref(_VARIANT), None,
        citation_match=lambda **_kwargs: next(answers),
        normalize_doi=resolve._normalize_doi_value,
    )
    assert result["status"] == "unresolved"
    assert result["via"] == "pubmed_coordinate_occupancy"
    assert "identity_basis" not in result


# --- A9 N1: a title-search match when the parser read no first author -------


def _without_parsed_author(ref: dict) -> dict:
    ref.update(authors=[], first_author=None, ay_surname=None)
    return ref


def _title_search_hit(ref: dict) -> dict:
    msg = {
        "title": [_SSC], "author": [{"family": name} for name in _candidate()["matched_authors"]],
        "published": {"date-parts": [[2017]]}, "container-title": ["Intensive Care Medicine"],
        "volume": "43", "issue": "3", "page": "304-377",
    }
    return {
        "status": "resolved", "via": "crossref_metadata",
        "resolution_basis": "metadata_search",
        "reason": "Crossref bibliographic search match", "matched_title": _SSC,
        "existence_confidence": "medium",
        "metadata_match": _metadata_match_profile(ref, msg, _SSC),
    }


def _finalize_title_search(monkeypatch, ref: dict, occupant: dict | None = None) -> dict:
    monkeypatch.setattr(
        pubmed_coordinates, "pubmed_coordinate_correction_search",
        lambda _ref, **_kwargs: None,
    )
    monkeypatch.setattr(
        resolve, "_pubmed_citation_match",
        lambda **_kwargs: dict(occupant) if occupant else {"status": "not_found"},
    )
    monkeypatch.setattr(resolve.resolver_modules, "occupy_coordinates", lambda _ref: [])
    monkeypatch.setattr(resolve, "_issue_attestation_checks", lambda _ref, _status: [])
    monkeypatch.setattr(
        resolve, "_attest_repository_record", lambda _ref, result, _attempts: result,
    )
    monkeypatch.setattr(
        resolve, "_enrich_resolved_metadata",
        lambda _ref, result, _attempts, continuation=None: result,
    )
    hit = _title_search_hit(ref)
    return resolve._finalize_resolution(ref, dict(hit), [dict(hit)])


def test_warn_title_search_match_without_a_parsed_author_is_unverified(monkeypatch):
    """With no first author read, a differing
    title cannot be graded a title error of the cited work, so a title-search
    match at the cited coordinates corroborates nothing and stays unverified."""
    output = _finalize_title_search(monkeypatch, _without_parsed_author(_ref(_VARIANT)))
    assert output["title_flag"] == "warn"
    assert output["status"] == "unverified"
    assert output["reason"].startswith("title search matched a different work")


def _accused(output: dict) -> bool:
    adjudication = (output.get("evidence_profile") or {}).get("bibliographic_adjudication") or {}
    return output.get("reference_status_tag") == "suspected_fabricated" or any(
        item.get("kind") == "coordinate_occupied_by_other_work"
        for item in adjudication.get("refutations") or ()
    )


def test_warn_title_search_match_without_a_parsed_author_is_never_accused(monkeypatch):
    """The record the title
    search matched occupies the cited coordinates, and the occupancy search
    finds it again; the first author the parser missed must not make it red."""
    output = _finalize_title_search(
        monkeypatch, _without_parsed_author(_ref(_VARIANT)), occupant=_candidate(),
    )
    assert output["status"] == "unverified"
    assert output["reference_status_tag"] not in {
        "verified", "weakly_verified", "suspected_fabricated",
    }
    assert not _accused(output)


def test_other_work_title_search_match_without_a_parsed_author_stays_accused(monkeypatch):
    """The N1 exemption is only for a title variant: a reworded title (E2)
    at the same coordinates is another work, parsed author or not."""
    output = _finalize_title_search(
        monkeypatch, _without_parsed_author(_ref(_E2_TITLE)), occupant=_candidate(),
    )
    assert output["status"] != "resolved"
    assert _accused(output)


def test_warn_title_search_match_with_the_parsed_author_stays_a_title_variant(monkeypatch):
    output = _finalize_title_search(monkeypatch, _ref(_VARIANT))
    assert output["title_flag"] == "warn"
    assert output["status"] == "resolved"
    assert output["reference_status_tag"] == "weak_metadata_match"


def test_same_title_search_match_without_a_parsed_author_stays_resolved(monkeypatch):
    output = _finalize_title_search(monkeypatch, _without_parsed_author(_ref(_SSC)))
    assert output["status"] == "resolved"


def test_missing_parsed_author_never_grades_an_occupant_a_title_variant():
    """Only the word-for-word first author confirms a title variant."""
    profile_ref = _without_parsed_author(_ref(_VARIANT))
    assert _only_unconfirmed(profile_ref, _SSC)
