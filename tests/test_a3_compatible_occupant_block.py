# tests/test_a3_compatible_occupant_block.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A compatible coordinate occupant blocks every provider's accusation.

When one provider holds the cited work at the cited coordinates, another
provider's different work there is no proof that the citation is fabricated:
a missed fabrication is acceptable, a false accusation is not.
"""
from __future__ import annotations

import pytest

from core.infra.db.resolve_attempt_validation import validate_resolve_attempts
from core.resolve import service as resolve
from core.resolve.matching.coordinate_occupant import (
    COMPATIBLE_OCCUPANT_IDENTITY_BASIS, PAGES_IN_UNPLACED_RECORD_FINDING,
)
from core.resolve.occupancy_variant import title_variant_occupant
from core.resolve.providers import _normalize_coordinate_occupancy
from core.resolve.providers._pubmed import coordinates as pubmed_coordinates
from core.resolve.bibliographic_adjudication import adjudicate_bibliographic_evidence
from core.resolve.resolver_coverage import bibliographic_suspicion
from tests.test_a3_closed_world_findings import (
    _CROSSREF, _Adapter, _absence_attempt, _crossref, _misses, _occupancy_refuted,
    _pubmed_occupant, _ref, _work,
)

_CITED_TITLE = "Claimed article with incompatible title"


def _crossref_holds_the_cited_work(monkeypatch) -> dict:
    return _crossref(
        monkeypatch, _ref(),
        {**_work("10.1000/cited", "110-112", title=_CITED_TITLE), "author": [{"family": "Claimed"}]},
    )


def test_crossref_holding_the_cited_work_blocks_a_pubmed_accusation(monkeypatch):
    # Crossref holds the cited work at the cited pages; PubMed holds a
    # different work there.  PubMed alone would accuse; beside Crossref it must not.
    crossref = _crossref_holds_the_cited_work(monkeypatch)
    assert crossref["status"] == "unverified"
    assert crossref["identity_basis"] == COMPATIBLE_OCCUPANT_IDENTITY_BASIS
    assert "coordinate_finding" not in crossref
    assert _occupancy_refuted([_pubmed_occupant()])
    assert not _occupancy_refuted([_pubmed_occupant(), crossref])
    assert not _occupancy_refuted([crossref, _pubmed_occupant()])


def test_a_compatible_occupant_identifies_nothing(monkeypatch):
    # The marker only withholds accusations: it is never adopted as the cited work.
    crossref = _crossref_holds_the_cited_work(monkeypatch)
    assert title_variant_occupant([crossref]) is None


def test_the_compatible_marker_is_accepted_only_on_an_unverified_attempt(monkeypatch):
    crossref = _crossref_holds_the_cited_work(monkeypatch)
    assert _normalize_coordinate_occupancy(_Adapter(), crossref)["identity_basis"] == (
        COMPATIBLE_OCCUPANT_IDENTITY_BASIS
    )
    assert validate_resolve_attempts([crossref])[0]["identity_basis"] == (
        COMPATIBLE_OCCUPANT_IDENTITY_BASIS
    )
    resolved = {**crossref, "status": "resolved", "matched_title": "A wholly different work"}
    assert _normalize_coordinate_occupancy(_Adapter(), resolved)["status"] == "unresolved"
    unknown = {**crossref, "identity_basis": "coordinate_occupant_guess"}
    assert _normalize_coordinate_occupancy(_Adapter(), unknown)["status"] == "unresolved"


def test_an_unplaced_record_keeps_its_finding_beside_a_compatible_occupant(monkeypatch):
    # A finding names no work, so it never sits beside an identity basis;
    # either marker blocks the accusation.
    crossref = _crossref(
        monkeypatch, _ref(),
        {**_work("10.1000/cited", "110-112", title=_CITED_TITLE), "author": [{"family": "Claimed"}]},
        _work("10.1000/x", "110-112", issue=None),
    )
    assert crossref["coordinate_finding"] == PAGES_IN_UNPLACED_RECORD_FINDING
    assert "identity_basis" not in crossref
    assert not _occupancy_refuted([_pubmed_occupant(), crossref])


# --- PubMed side ---------------------------------------------------------------

_PM_CITED = "Lo screening del tumore polmonare in Italia: risultati di uno studio pilota"
_PM_OTHER = "Chronic pain management in elderly patients: a systematic review"


def _pm_ref() -> dict:
    return {
        "source_kind": "article_like", "source_type": "article", "year": 2015,
        "ay_surname": "Rossi", "title": _PM_CITED,
        "raw_entry": f"Rossi G, Bianchi F. {_PM_CITED}. Recenti Prog Med. 2015;106:180-185.",
        "cited_coordinates": [
            {"kind": "container", "normalized_value": "Recenti Prog Med"},
            {"kind": "volume", "normalized_value": "106"},
            {"kind": "article_page_range", "normalized_value": "180-185"},
            {"kind": "issue", "normalized_value": "4"},
        ],
    }


def _pm_candidate(title: str, authors: list[str], pmid: str) -> dict:
    return {
        "status": "resolved", "via": "pubmed_citation_match", "pmid": pmid,
        "matched_title": title, "matched_authors": authors,
        "matched_year": "2015", "matched_venue": "Recenti Prog Med",
        "matched_volume": "106", "matched_issue": "4", "matched_page": "180-5",
        "article_ids": {"pubmed": pmid},
    }


_PM_COMPATIBLE = _pm_candidate(_PM_CITED, ["Rossi", "Bianchi"], "25900002")
_PM_FOREIGN = _pm_candidate(_PM_OTHER, ["Verdi", "Neri"], "25900001")


def _pubmed(answers: list[dict], prior: dict | None = None) -> dict | None:
    queue = list(answers)
    return pubmed_coordinates.pubmed_coordinate_occupancy_search(
        _pm_ref(), prior, citation_match=lambda **_kwargs: dict(queue.pop(0)),
        normalize_doi=resolve._normalize_doi_value, allow_authorless=True,
    )


def test_a_pubmed_occupant_holding_the_cited_work_carries_the_marker():
    occupancy = _pubmed([_PM_COMPATIBLE, _PM_COMPATIBLE])
    assert occupancy["status"] == "unverified"
    assert occupancy["identity_basis"] == COMPATIBLE_OCCUPANT_IDENTITY_BASIS
    assert not _occupancy_refuted([
        {**_pubmed_occupant(), "via": _CROSSREF}, occupancy,
    ])


@pytest.mark.parametrize("answers, prior", [
    ([_PM_COMPATIBLE, _PM_FOREIGN], None),
    ([_PM_FOREIGN, _PM_COMPATIBLE], None),
    ([_PM_FOREIGN], _PM_COMPATIBLE),
], ids=["author-then-authorless", "authorless-holds-it", "prior-holds-it"])
def test_a_pubmed_record_of_the_cited_work_spares_another_at_the_same_page(answers, prior):
    occupancy = _pubmed(answers, prior)
    assert occupancy["status"] == "unverified"
    assert occupancy["identity_basis"] == COMPATIBLE_OCCUPANT_IDENTITY_BASIS


def test_a_lone_foreign_pubmed_occupant_still_accuses():
    occupancy = _pubmed([_PM_FOREIGN, _PM_FOREIGN])
    assert occupancy["status"] == "resolved"
    assert "identity_basis" not in occupancy


_PM_FAILED = {"status": "unresolved", "via": "pubmed_citation_match", "reason": "ECitMatch timed out"}
_PM_EMPTY = {"status": "unverified", "via": "pubmed_citation_match", "reason": "no ECitMatch answer"}


def test_a_later_empty_answer_never_hides_the_record_of_the_cited_work():
    occupancy = _pubmed([_PM_COMPATIBLE, _PM_EMPTY])
    assert occupancy["identity_basis"] == COMPATIBLE_OCCUPANT_IDENTITY_BASIS


@pytest.mark.parametrize("answers", [
    [_PM_COMPATIBLE, _PM_FAILED], [_PM_FAILED, _PM_COMPATIBLE],
], ids=["later-query-failed", "first-query-failed"])
def test_a_failed_query_is_reported_rather_than_the_record_of_the_cited_work(answers):
    # The failure keeps the checks incomplete, so another provider's occupant
    # or a complete-issue absence can never reach a refutation.
    occupancy = _pubmed(answers)
    assert occupancy["status"] == "unresolved"
    assert "identity_basis" not in occupancy
    verdict = adjudicate_bibliographic_evidence(
        _ref(), status="unverified", evidence={"minimum_checks_completed": True},
        result={"status": "unverified"}, attempts=[_pubmed_occupant_via_crossref(), occupancy],
    )
    assert verdict["outcome"] == "checks_incomplete"


# --- Several works at the cited coordinates -------


def _pubmed_occupant_via_crossref() -> dict:
    return {**_pubmed_occupant(), "via": _CROSSREF}


def test_crossref_listing_the_cited_work_among_several_blocks_a_pubmed_accusation(monkeypatch):
    crossref = _crossref(
        monkeypatch, _ref(),
        {**_work("10.1000/cited", "110-112", title=_CITED_TITLE), "author": [{"family": "Claimed"}]},
        _work("10.1000/other", "110-120"),
    )
    assert crossref["status"] == "ambiguous"
    assert not _occupancy_refuted([_pubmed_occupant(), crossref])
    assert not _occupancy_refuted([crossref, _pubmed_occupant()])


def test_pubmed_finding_several_works_blocks_a_crossref_accusation():
    ambiguous = {"status": "ambiguous", "via": "pubmed_coordinate_occupancy",
                 "reason": "ECitMatch returned several citations"}
    assert _occupancy_refuted([_pubmed_occupant_via_crossref()])
    assert not _occupancy_refuted([ambiguous, _pubmed_occupant_via_crossref()])
    assert not _occupancy_refuted([_pubmed_occupant_via_crossref(), ambiguous])


# --- A held cited work contradicts every absence ------

_ISSUE_ABSENT = {
    "status": "complete", "target_status": "absent", "provider": "pmc_complete_issue",
    "cited_issue": "2", "completeness_basis": "complete issue table of contents",
}


def _holder() -> dict:
    return {"status": "unverified", "via": "pubmed_coordinate_occupancy", "reason": "holds it",
            "identity_basis": COMPATIBLE_OCCUPANT_IDENTITY_BASIS}


def _issue_verdict(attempts: list[dict]) -> dict:
    return adjudicate_bibliographic_evidence(
        _ref(), status="unverified",
        evidence={"minimum_checks_completed": True, "issue_attestations": [_ISSUE_ABSENT]},
        result={"status": "unverified"}, attempts=attempts,
    )


def test_a_held_cited_work_keeps_a_complete_issue_absence_from_refuting():
    assert _issue_verdict([])["outcome"] == "refuted"
    verdict = _issue_verdict([_holder()])
    assert verdict["outcome"] == "checks_incomplete"
    assert any(item["kind"] == "absent_from_complete_issue" for item in verdict["refutations"])
    assert bibliographic_suspicion(
        status="unverified", attempts=[*_misses(), _holder()], compatible_identity=False,
        adjudication=verdict,
    )["suspicion_level"] == "none"


def test_a_held_cited_work_raises_no_year_inventory_suspicion():
    adjudication = {"outcome": "checks_incomplete", "identity_status": "not_identified"}
    attempts = [*_misses(), _absence_attempt()]
    assert bibliographic_suspicion(
        status="unverified", attempts=attempts, compatible_identity=False, adjudication=adjudication,
    )["suspicion_level"] == "elevated"
    assert bibliographic_suspicion(
        status="unverified", attempts=[*attempts, _holder()], compatible_identity=False,
        adjudication=adjudication,
    )["suspicion_level"] == "none"


def test_a_foreign_author_specific_answer_is_final_without_a_second_request():
    def no_request(**_kwargs):
        pytest.fail("a positive prior candidate is final")

    occupancy = pubmed_coordinates.pubmed_coordinate_occupancy_search(
        _pm_ref(), dict(_PM_FOREIGN), citation_match=no_request,
        normalize_doi=resolve._normalize_doi_value, allow_authorless=True,
    )
    assert occupancy["status"] == "resolved"


_PM_AMBIGUOUS = {"status": "ambiguous", "via": "pubmed_citation_match",
                 "reason": "ECitMatch returned several citations"}


@pytest.mark.parametrize("answers, prior", [
    ([_PM_COMPATIBLE, _PM_AMBIGUOUS], None),
    ([_PM_AMBIGUOUS, _PM_COMPATIBLE], None),
    ([_PM_AMBIGUOUS], _PM_COMPATIBLE),
], ids=["holder-then-ambiguous", "ambiguous-then-holder", "prior-holder"])
def test_an_ambiguous_answer_beside_the_record_of_the_cited_work_keeps_the_marker(answers, prior):
    # Several records sharing the cited page are an answer, not a failure:
    # the record of the cited work still contradicts every absence.
    occupancy = _pubmed(answers, prior)
    assert occupancy["identity_basis"] == COMPATIBLE_OCCUPANT_IDENTITY_BASIS
    assert _issue_verdict([occupancy])["outcome"] == "checks_incomplete"


def test_several_records_without_the_cited_work_leave_a_complete_issue_absence_refuting():
    # Decided: several PubMed records at the cited first page, none of them the
    # cited work, do not soften a complete issue absence. A complete table of
    # contents would list the cited work if it were one of those records.
    occupancy = _pubmed([_PM_AMBIGUOUS, _PM_AMBIGUOUS])
    assert occupancy["status"] == "ambiguous"
    assert "identity_basis" not in occupancy
    verdict = _issue_verdict([occupancy])
    assert verdict["outcome"] == "refuted"
    assert any(item["kind"] == "absent_from_complete_issue" for item in verdict["refutations"])
