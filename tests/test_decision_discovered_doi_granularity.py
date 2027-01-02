# tests/test_decision_discovered_doi_granularity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Discovered DOI admission must preserve the citation unit's granularity."""

from __future__ import annotations

import json
from urllib.parse import unquote, urlparse

from core.resolve import service as resolve
from core.resolve import decision


def _metadata_result(**overrides) -> dict:
    result = {
        "status": "resolved",
        "resolution_basis": "metadata_search",
        "doi": "10.1000/candidate",
        "matched_title": "Candidate record",
        "metadata_match": {"title_overlap": 1.0},
    }
    result.update(overrides)
    return result


def _promote(monkeypatch, ref: dict, result: dict, validation: dict):
    resolved_identifier = result.get("resolved_identifier")
    candidate_doi = (
        resolved_identifier.get("value")
        if isinstance(resolved_identifier, dict)
        and str(resolved_identifier.get("type") or "").casefold() == "doi"
        else result["doi"]
    )

    def authority_get(url: str, *args, **kwargs):
        parsed = urlparse(url)
        handle_prefix = "/api/handles/"
        agency_prefix = "/doiRA/"
        if parsed.path.startswith(handle_prefix):
            requested = unquote(parsed.path[len(handle_prefix):])
        elif parsed.path.startswith(agency_prefix):
            requested = unquote(parsed.path[len(agency_prefix):])
        else:
            requested = ""
        if parsed.netloc == "doi.org" and requested.casefold() == candidate_doi.casefold():
            if parsed.path.startswith("/api/handles/"):
                return 200, json.dumps({"handle": candidate_doi, "responseCode": 1})
            if parsed.path.startswith("/doiRA/"):
                return 200, json.dumps([{"DOI": candidate_doi, "RA": "Crossref"}])
        raise AssertionError(f"unexpected offline HTTP request: {url}")

    monkeypatch.setattr(resolve, "_get", authority_get)
    monkeypatch.setattr(
        resolve,
        "_crossref_resolver_module",
        lambda: type(
            "Crossref",
            (),
            {"resolve_doi": staticmethod(lambda _doi, *, ref=None: validation)},
        ),
    )
    attempts: list[dict] = []
    return decision._promote_validated_identifier(ref, result, attempts), attempts


def test_legal_discovered_doi_without_citation_anchor_is_withheld(monkeypatch):
    result, attempts = _promote(
        monkeypatch,
        {
            "source_kind": "legal_instrument",
            "raw_entry": "Convention on the protection of investments (2010).",
        },
        _metadata_result(),
        {"status": "resolved", "matched_title": "Investment law", "work_type": "journal-article"},
    )

    assert result["status"] == "unverified"
    assert result["candidate_identifiers"] == {"doi": "10.1000/candidate"}
    assert "no structural anchor" in result["reason"]
    assert attempts[-1]["reason"].endswith("no structural anchor for discovered DOI admission")


def test_legal_discovered_doi_without_anchor_in_candidate_metadata_is_withheld(monkeypatch):
    result, _attempts = _promote(
        monkeypatch,
        {
            "source_kind": "legal_instrument",
            "raw_entry": "Convention on Investments, 17 U.N.T.S. 123 (1950).",
        },
        _metadata_result(),
        {"status": "resolved", "matched_title": "Investment law", "work_type": "journal-article"},
    )

    assert result["status"] == "unverified"
    assert "does not contain the citation legal anchor" in result["reason"]


def test_legal_discovered_doi_with_exact_icsid_docket_is_promoted(monkeypatch):
    result, _attempts = _promote(
        monkeypatch,
        {
            "source_kind": "legal_instrument",
            "raw_entry": "Example v. State, ICSID Case No. ARB/10/7 (Award).",
        },
        _metadata_result(),
        {
            "status": "resolved",
            "matched_title": "Award in ICSID Case No. ARB/10/7",
            "work_type": "journal-article",
        },
    )

    assert result["status"] == "resolved"
    assert result["resolution_basis"] == "metadata_search"
    assert result["resolved_identifier"]["value"] == "10.1000/candidate"


def test_chapter_to_strict_in_container_is_withheld(monkeypatch):
    result, _attempts = _promote(
        monkeypatch,
        {
            "source_kind": "chapter_like",
            "title": "The Citation-Owned Chapter",
            "raw_entry": "Author. The Citation-Owned Chapter. In: Collected Essays. 2020.",
        },
        _metadata_result(matched_title="Collected Essays"),
        {"status": "resolved", "matched_title": "Collected Essays", "work_type": "edited-book"},
    )

    assert result["status"] == "unverified"
    assert "strict In: container" in result["reason"]


def test_unknown_kind_year_before_in_container_with_place_publisher_is_withheld(monkeypatch):
    result, _attempts = _promote(
        monkeypatch,
        {
            "source_kind": "unknown",
            "title": "A Citation-Owned Chapter",
            "raw_entry": (
                "Author. A Citation-Owned Chapter. 1985. "
                "In: General Collected Studies. Paris: Example Press."
            ),
        },
        _metadata_result(matched_title="General Collected Studies"),
        {
            "status": "resolved",
            "matched_title": "General Collected Studies",
            "work_type": "book",
        },
    )

    assert result["status"] == "unverified"
    assert result["candidate_identifiers"] == {"doi": "10.1000/candidate"}
    assert "strict In: container" in result["reason"]


def test_container_volume_suffix_is_closed_and_preserves_token_boundaries(monkeypatch):
    ref = {
        "source_kind": "unknown",
        "title": "A Citation-Owned Chapter",
        "raw_entry": (
            "Author. A Citation-Owned Chapter. 1985. "
            "In: General Studies: Subtitle. Paris: Example Press."
        ),
    }
    cases = (
        ("General Studies - Subtitle - 3", "book", "unverified"),
        ("General Studies - Subtitle Appendix - 3", "book", "resolved"),
        ("General Studies - 3 Subtitle", "book", "resolved"),
        ("General Studies - Subtitle - III", "edited-book", "unverified"),
        ("General Studies - Subtitle - 3", "journal-article", "resolved"),
    )
    for candidate_title, work_type, expected_status in cases:
        result, _attempts = _promote(
            monkeypatch,
            ref,
            _metadata_result(matched_title=candidate_title),
            {
                "status": "resolved",
                "matched_title": candidate_title,
                "work_type": work_type,
            },
        )
        assert result["status"] == expected_status, candidate_title


def test_chapter_candidate_with_its_own_title_and_ordinary_article_are_unchanged(monkeypatch):
    chapter, _attempts = _promote(
        monkeypatch,
        {
            "source_kind": "chapter_like",
            "title": "The Citation-Owned Chapter",
            "raw_entry": "Author. The Citation-Owned Chapter. In: Collected Essays. 2020.",
        },
        _metadata_result(matched_title="The Citation-Owned Chapter"),
        {"status": "resolved", "matched_title": "The Citation-Owned Chapter", "work_type": "edited-book"},
    )
    article, _attempts = _promote(
        monkeypatch,
        {"source_kind": "article_like", "raw_entry": "Author. Ordinary article. 2020."},
        _metadata_result(),
        {"status": "resolved", "matched_title": "Candidate record", "work_type": "book"},
    )

    assert chapter["resolution_basis"] == "metadata_search"
    assert article["resolution_basis"] == "metadata_search"
    assert chapter["resolved_identifier"]["validated_via"] == "crossref"
    assert article["resolved_identifier"]["validated_via"] == "crossref"


def test_explicit_doi_is_not_subject_to_discovered_doi_relation_gate(monkeypatch):
    original = _metadata_result(doi="10.1000/explicit")

    result, attempts = _promote(
        monkeypatch,
        {
            "doi": "10.1000/explicit",
            "source_kind": "legal_instrument",
            "raw_entry": "Convention on Investments (2010).",
        },
        original,
        {"status": "resolved", "matched_title": "Unrelated", "work_type": "book"},
    )

    assert result["status"] == "resolved"
    assert result["resolution_basis"] == "doi"
    assert result["resolved_identifier"]["value"] == "10.1000/explicit"
    assert attempts[-1].get("reason") is None


def test_unique_same_work_correction_survives_first_author_conflict(monkeypatch):
    result = _metadata_result(
        resolved_identifier={
            "type": "doi",
            "value": "10.9999/ref7",
            "validated_via": "crossref:unique_same_work_correction",
        },
        metadata_match={
            "title_overlap": 0.9,
            "cited_first_author": "attia",
            "matched_first_author": "yao",
            "author_match": False,
        },
    )

    promoted, _attempts = _promote(monkeypatch, {"ay_surname": "attia"}, result, {})

    assert promoted == result
