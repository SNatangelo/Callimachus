# tests/test_structural_bibliographic_heuristics.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import json
import urllib.error

from core.resolve.providers import crossref_metadata, europepmc, openalex
from core.resolve.providers.europepmc import supports_article_lookup
from core.resolve.providers.issue_pmc import supports_issue_attestation as pmc_supports_issue_attestation
from core.resolve.resolver_coverage import bibliographic_review_labels, bibliographic_suspicion
from core.resolve.matching.profiles import _article_coordinate_eligible, _journal_issue_eligible


def _ref(*, locator="77-85", isbn=None, source_type="unknown"):
    coordinates = [
        {"kind": "container", "normalized_value": "Journal of Critical Care"},
        {"kind": "volume", "normalized_value": "64"},
    ]
    if locator is not None:
        coordinates.append({"kind": "article_page_range", "normalized_value": locator})
    return {"title": "A title", "raw_entry": "Smith A. A title.", "year": 2022,
            "source_type": source_type, "isbn": isbn, "cited_coordinates": coordinates}


def test_unknown_type_complete_tuple_is_coordinate_eligible():
    ref = _ref()
    assert _article_coordinate_eligible(ref)
    assert supports_article_lookup(ref, {"canonical_title": "Journal of Critical Care"})


def test_missing_locator_remains_ineligible_for_article_lookup_but_can_attest_issue():
    ref = _ref(locator=None)
    assert not _article_coordinate_eligible(ref)
    assert not supports_article_lookup(ref, {"canonical_title": "Journal of Critical Care"})
    assert _journal_issue_eligible(ref)


def test_isbn_excludes_article_and_issue_coordinate_routes():
    ref = _ref(isbn="9780306406157", source_type="book")
    assert not _article_coordinate_eligible(ref)
    assert not _journal_issue_eligible(ref)


def test_pmc_issue_attestation_accepts_only_narrow_unknown_journal_shape():
    ref = _ref(locator=None)
    ref["cited_coordinates"].append({"kind": "issue", "normalized_value": "4"})
    assert pmc_supports_issue_attestation(ref)

    missing_issue = {**ref, "cited_coordinates": ref["cited_coordinates"][:-1]}
    assert not pmc_supports_issue_attestation(missing_issue)
    non_numeric_issue = {
        **ref,
        "cited_coordinates": [
            *ref["cited_coordinates"][:-1],
            {"kind": "issue", "normalized_value": "4A"},
        ],
    }
    assert not pmc_supports_issue_attestation(non_numeric_issue)
    assert not pmc_supports_issue_attestation({**ref, "isbn": "9780306406157"})
    assert not pmc_supports_issue_attestation({**ref, "source_type": "book"})


def test_elevated_suspicion_requires_two_misses_and_a_complete_year_inventory_absence():
    """Point 4: elevated comes only from a genuinely complete search, never from coverage."""
    attempts = [
        {"identity_search": {"resolver": "crossref", "query_contract": "q", "completion": "complete", "outcome": "no_compatible_identity"}},
        {"identity_search": {"resolver": "openalex", "query_contract": "q", "completion": "complete", "outcome": "no_compatible_identity"}},
    ]
    inventory = {
        "status": "unverified", "via": "crossref_coordinate_occupancy",
        "reason": "complete year inventory", "coordinate_finding": "absent_from_complete_year_inventory",
    }
    adjudication = {"outcome": "checks_incomplete", "identity_status": "not_identified"}

    def level(attempt_list, **overrides):
        return bibliographic_suspicion(**{
            "status": "unverified", "attempts": attempt_list, "compatible_identity": False,
            "adjudication": adjudication, **overrides,
        })

    assert level([*attempts, inventory]) == {
        "suspicion_level": "elevated",
        "conclusion": "complete_year_inventory_absence_with_completed_identity_misses",
        "providers": ["crossref", "openalex"],
    }
    assert level(attempts)["suspicion_level"] == "none"
    assert level([attempts[0], inventory])["suspicion_level"] == "none"
    assert level([*attempts, {**inventory, "coordinate_finding": "cited_pages_inside_other_work"}])["suspicion_level"] == "none"
    assert level([*attempts, {**inventory, "status": "unresolved"}])["suspicion_level"] == "none"
    assert level([*attempts, {**inventory, "via": "pubmed"}])["suspicion_level"] == "none"
    assert level([*attempts, inventory], compatible_identity=True)["suspicion_level"] == "none"
    assert level([*attempts, inventory], status="resolved")["suspicion_level"] == "none"
    assert level([*attempts, inventory], adjudication={"identity_status": "identified"})["suspicion_level"] == "none"
    assert level([*attempts, inventory], adjudication={**adjudication, "outcome": "refuted"})["suspicion_level"] == "none"
    assert level([*attempts, inventory], adjudication={**adjudication, "correction_status": "ambiguous"})["suspicion_level"] == "none"


def test_complete_issue_absence_keeps_elevated_suspicion_when_other_checks_are_incomplete():
    attempts = [
        {"identity_search": {"resolver": "crossref", "query_contract": "q", "completion": "complete", "outcome": "no_compatible_identity"}},
        {"identity_search": {"resolver": "openalex", "query_contract": "q", "completion": "complete", "outcome": "no_compatible_identity"}},
    ]
    incomplete_absence = {
        "outcome": "checks_incomplete", "identity_status": "not_identified",
        "check_status": "incomplete", "correction_status": "not_found",
        "refutations": [{
            "kind": "absent_from_complete_issue", "source": "springer_complete_issue",
            "basis": "official complete issue inventory",
        }],
    }
    result = bibliographic_suspicion(
        status="unverified", attempts=attempts,
        compatible_identity=False, adjudication=incomplete_absence,
    )
    assert result == {
        "suspicion_level": "elevated",
        "conclusion": "complete_issue_absence_with_incomplete_identity_checks",
        "providers": ["crossref", "openalex"],
    }

    assert bibliographic_suspicion(
        status="unverified", attempts=attempts,
        compatible_identity=False,
        adjudication={**incomplete_absence, "correction_status": "ambiguous"},
    )["suspicion_level"] == "none"
    assert bibliographic_suspicion(
        status="unverified", attempts=attempts,
        compatible_identity=False,
        adjudication={**incomplete_absence, "outcome": "refuted", "check_status": "complete"},
    )["suspicion_level"] == "none"
    assert bibliographic_suspicion(
        status="unverified", attempts=attempts[:1],
        compatible_identity=False, adjudication=incomplete_absence,
    )["suspicion_level"] == "none"
    assert bibliographic_suspicion(
        status="unverified", attempts=attempts,
        compatible_identity=False,
        adjudication={**incomplete_absence, "refutations": []},
    )["suspicion_level"] == "none"
    assert bibliographic_suspicion(
        status="unverified", attempts=attempts,
        compatible_identity=True, adjudication=incomplete_absence,
    )["suspicion_level"] == "none"


def test_review_labels_require_completed_typed_searches_and_a_well_formed_coordinate_lookup():
    attempts = [
        {"identity_search": {"resolver": "crossref", "completion": "complete", "outcome": "no_compatible_identity"}},
        {"identity_search": {"resolver": "openalex", "completion": "complete", "outcome": "candidate_incompatible"}},
    ]
    adjudication = {
        "outcome": "checks_incomplete", "identity_status": "not_identified",
        "check_status": "incomplete", "correction_status": "not_found",
    }
    coverage = {"authority": {
        "record_id": "nlm:1", "snapshot_sha256": "a" * 64,
        "canonical_title": "Journal of Tests",
    }, "article_lookups": [{
        "resolver": "pubmed", "query_contract": "coordinates",
        "scope": "canonical journal/year/volume/first locator", "completion": "complete",
        "match_status": "no_compatible_article", "http_status": 200,
        "source_url": "https://example.invalid", "response_sha256": "b" * 64,
        "reason": "complete lookup",
    }]}
    labels = bibliographic_review_labels(
        reference=_ref(), status="unverified", attempts=attempts,
        adjudication=adjudication, coverage=coverage,
    )
    assert labels == [
        {"code": "not_found_after_completed_searches", "providers": ["crossref", "openalex"]},
        {"code": "no_compatible_article_at_cited_coordinates", "providers": ["crossref", "openalex"], "lookup": {"resolver": "pubmed", "query_contract": "coordinates", "scope": "canonical journal/year/volume/first locator"}},
    ]
    assert bibliographic_review_labels(reference=_ref(), status="unverified", attempts=attempts[:1], adjudication=adjudication, coverage=coverage) == []
    assert bibliographic_review_labels(reference=_ref(), status="unverified", attempts=attempts, adjudication={**adjudication, "correction_status": None}, coverage=coverage) == []
    assert bibliographic_review_labels(reference=_ref(), status="unverified", attempts=attempts, adjudication={**adjudication, "correction_status": "ambiguous"}, coverage=coverage) == []
    assert bibliographic_review_labels(reference=_ref(), status="unverified", attempts=attempts, adjudication={**adjudication, "outcome": "refuted"}, coverage=coverage) == []
    malformed = {**coverage, "article_lookups": [{**coverage["article_lookups"][0], "response_sha256": ""}]}
    assert bibliographic_review_labels(reference=_ref(), status="unverified", attempts=attempts, adjudication=adjudication, coverage=malformed) == labels[:1]


def test_resolved_crossref_author_list_discrepancy_is_review_only(monkeypatch):
    reference = {
        "doi": "10.1001/jama.2017.3091",
        "year": 2017,
        "raw_entry": (
            "Tringale KR, Hattangadi-Gluth JA, Tannenbaum SL, et al. "
            "Types and distribution of payments from industry to physicians in 2015. "
            "JAMA. 2017;317(17):1774-84."
        ),
    }
    message = {
        "DOI": reference["doi"],
        "title": ["Types and Distribution of Payments From Industry to Physicians in 2015"],
        "author": [
            {"family": "Tringale"}, {"family": "Marshall"},
            {"family": "Mackey"}, {"family": "Connor"},
            {"family": "Murphy"}, {"family": "Hattangadi-Gluth"},
        ],
        "type": "journal-article",
    }
    monkeypatch.setattr(
        "core.resolve.service._get",
        lambda _url: (200, json.dumps({"message": message})),
    )

    attempt = crossref_metadata.resolve_doi(reference["doi"], ref=reference)
    labels = bibliographic_review_labels(
        reference=reference,
        status="resolved",
        attempts=[attempt],
        adjudication={"outcome": "identified", "identity_status": "identified"},
        coverage={},
    )

    assert attempt["matched_authors"] == [
        "Tringale", "Marshall", "Mackey", "Connor", "Murphy", "Hattangadi-Gluth",
    ]
    assert labels == [{
        "code": "author_list_discrepancy",
        "provider": "crossref",
        "missing_cited_authors": ["tannenbaum"],
        "evidence_scope": "returned_author_list_not_completeness_assertion",
    }]
    assert bibliographic_review_labels(
        reference=reference,
        status="resolved",
        attempts=[{**attempt, "matched_authors": [
            "Hattangadi-Gluth", "Tannenbaum", "Tringale",
        ]}],
        adjudication={"outcome": "identified", "identity_status": "identified"},
        coverage={},
    ) == []


def test_author_list_discrepancy_requires_multiple_explicit_and_returned_authors():
    base = {
        "status": "resolved", "via": "crossref",
        "matched_authors": ["Tringale", "Hattangadi-Gluth"],
    }
    adjudication = {"outcome": "identified", "identity_status": "identified"}
    assert bibliographic_review_labels(
        reference={"year": 2017, "raw_entry": "Tringale KR et al. 2017."},
        status="resolved", attempts=[base], adjudication=adjudication, coverage={},
    ) == []
    assert bibliographic_review_labels(
        reference={
            "year": 2017,
            "raw_entry": "Tringale KR, Tannenbaum SL, et al. 2017.",
        },
        status="resolved", attempts=[{**base, "matched_authors": ["Tringale"]}],
        adjudication=adjudication, coverage={},
    ) == []
    assert bibliographic_review_labels(
        reference={
            "year": 2020,
            "raw_entry": "Garcia AB, Muller CD, et al. A study. 2020.",
        },
        status="resolved",
        attempts=[{**base, "matched_authors": ["Müller", "García"]}],
        adjudication=adjudication,
        coverage={},
    ) == []
    assert bibliographic_review_labels(
        reference={"year": 2020, "raw_entry": "WHO Study Group. A study. 2020."},
        status="resolved",
        attempts=[base],
        adjudication=adjudication,
        coverage={},
    ) == []


def test_incomplete_bibliographic_source_label_requires_recognized_journal_without_locator():
    reference = _ref(locator=None)
    coverage = {"authority": {
        "record_id": "nlm:1", "snapshot_sha256": "a" * 64,
        "canonical_title": "Journal of Tests",
    }, "article_lookups": []}
    adjudication = {
        "outcome": "checks_incomplete", "identity_status": "not_identified",
        "check_status": "incomplete", "correction_status": "not_found",
    }
    assert bibliographic_review_labels(
        reference=reference, status="unverified", attempts=[],
        adjudication=adjudication, coverage=coverage,
    ) == [{"code": "incomplete_bibliographic_source", "missing_fields": ["article_locator"]}]
    assert bibliographic_review_labels(
        reference=_ref(), status="unverified", attempts=[], adjudication=adjudication,
        coverage=coverage,
    ) == []
    assert bibliographic_review_labels(
        reference=reference, status="unverified", attempts=[], adjudication=adjudication,
        coverage={"authority": {**coverage["authority"], "record_id": ""}},
    ) == []
    assert bibliographic_review_labels(
        reference=reference, status="resolved", attempts=[], adjudication=adjudication,
        coverage=coverage,
    ) == []
    assert bibliographic_review_labels(
        reference=reference, status="unverified", attempts=[],
        adjudication={**adjudication, "outcome": "refuted"}, coverage=coverage,
    ) == []
    assert bibliographic_review_labels(
        reference=reference, status="unverified", attempts=[],
        adjudication={**adjudication, "correction_status": "ambiguous"}, coverage=coverage,
    ) == []


def test_crossref_and_openalex_fallback_failures_are_inconclusive(monkeypatch):
    crossref_calls = 0
    crossref_urls = []

    def crossref_get(_url):
        nonlocal crossref_calls
        crossref_calls += 1
        crossref_urls.append(_url)
        if crossref_calls == 1:
            return 200, json.dumps({"message": {"items": []}})
        raise RuntimeError("fallback unavailable")

    monkeypatch.setattr("core.resolve.service._get", crossref_get)
    crossref_result = crossref_metadata.discover(_ref())
    assert crossref_result["identity_search"] == {
        "resolver": "crossref",
        "query_contract": (
            "Crossref bounded bibliographic title search; issued request URLs: "
            + " | ".join(crossref_urls)
        ),
        "completion": "incomplete",
        "outcome": "inconclusive",
    }

    openalex_calls = 0

    def openalex_get(_url):
        nonlocal openalex_calls
        openalex_calls += 1
        if openalex_calls == 1:
            return 200, json.dumps({"results": []})
        raise RuntimeError("fallback unavailable")

    monkeypatch.setattr("core.resolve.service._get", openalex_get)
    openalex_result = openalex.discover(_ref())
    assert openalex_result["identity_search"] == {
        "resolver": "openalex",
        "query_contract": "OpenAlex bounded title search",
        "completion": "incomplete",
        "outcome": "inconclusive",
    }


def test_completed_provider_searches_emit_typed_misses(monkeypatch):
    monkeypatch.setattr(
        "core.resolve.service._get",
        lambda _url: (200, json.dumps({"message": {"items": []}})),
    )
    crossref_result = crossref_metadata.discover({**_ref(), "year": None})
    assert crossref_result["identity_search"]["completion"] == "complete"
    assert crossref_result["identity_search"]["outcome"] == "no_compatible_identity"

    monkeypatch.setattr(
        "core.resolve.service._get",
        lambda _url: (200, json.dumps({"resultList": {"result": []}})),
    )
    europepmc_result = europepmc._europepmc(None, None, "A missing title", 2022)
    assert europepmc_result["identity_search"] == {
        "resolver": "europepmc",
        "query_contract": "Europe PMC bounded title search",
        "completion": "complete",
        "outcome": "no_compatible_identity",
    }

    def failed(_url):
        raise urllib.error.URLError("network unavailable")

    monkeypatch.setattr("core.resolve.service._get", failed)
    failed_result = europepmc._europepmc(None, None, "A missing title", 2022)
    assert failed_result["status"] == "unresolved"
    assert "identity_search" not in failed_result


def test_malformed_empty_objects_are_unresolved(monkeypatch):
    malformed = (
        (crossref_metadata.discover, {"message": {"items": [{}]}}),
        (openalex.discover, {"results": [{}]}),
        (
            lambda ref: europepmc._europepmc(None, None, ref["title"], ref["year"]),
            {"resultList": {"result": [{}]}},
        ),
    )
    for discover, payload in malformed:
        for body in ("{}", json.dumps(payload)):
            monkeypatch.setattr("core.resolve.service._get", lambda _url, body=body: (200, body))
            result = discover(_ref())
            assert result["status"] == "unresolved"
            if discover is crossref_metadata.discover:
                search = result["identity_search"]
                assert search["resolver"] == "crossref"
                assert search["completion"] == "incomplete"
                assert search["outcome"] == "inconclusive"
                assert search["query_contract"].startswith(
                    "Crossref bounded bibliographic title search; issued request URLs: "
                )
            else:
                assert "identity_search" not in result
