# tests/test_unadmitted_metadata_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Unadmitted metadata candidates must not become operative fetch identities."""

from __future__ import annotations

from core.app import pipeline
from core.resolve import decision, service


DOI = "10.1007/bf01407909"
MATCHED_TITLE = "Algorithms for parallel memory allocation"
CITED_TITLE = "Resource allocation model of the effects of depressed mood states on memory"


def _reference(*, url: str | None = None) -> dict:
    ref = {
        "id": "ref-a91a11c363",
        "ref_number": 44,
        "raw_entry": (
            "Ellis & Ashbrook (1988). Resource allocation model of the effects of "
            "depressed mood states on memory."
        ),
        "title": CITED_TITLE,
        "year": 1988,
        "ay_surname": "Ellis",
        "source_type": "article",
        "source_kind": "article_like",
        "source_type_confidence": "high",
        "indexability": "high",
    }
    if url is not None:
        ref["url"] = url
    return ref


def _wrong_metadata_candidate() -> tuple[dict, list[dict]]:
    links = [
        {"url": f"https://doi.org/{DOI}", "content_type": "text/html"},
        {"url": "https://link.springer.com/article/10.1007/bf01407909", "content_type": "text/html"},
        {"url": "https://link.springer.com/content/pdf/10.1007/bf01407909.pdf", "content_type": "application/pdf"},
    ]
    profile = {
        "score": 0.625,
        "title_overlap": 0.5,
        "author_match": True,
        "cited_first_author": "Ellis",
        "matched_first_author": "Ellis",
        "year_match": True,
        "matched_year": 1988,
        "matched_venue": "International Journal of Parallel Programming",
    }
    candidate = {
        "status": "resolved",
        "via": "crossref_metadata",
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "matched_title": MATCHED_TITLE,
        "matched_authors": ["Ellis"],
        "metadata_match": profile,
        "identifiers": {"doi": DOI},
        "abstract": "Abstract belonging to the unrelated candidate.",
        "retracted": False,
        "fulltext_links": links,
    }
    # This is the archived selected-candidate shape: Crossref supplies the DOI
    # through its links, while adjudication has not admitted the title as the work.
    attempt = {**candidate, "fulltext_links": [dict(link) for link in links]}
    return candidate, [attempt]


def _finalize_weak_candidate(monkeypatch, *, ref: dict | None = None) -> dict:
    ref = ref or _reference()
    candidate, attempts = _wrong_metadata_candidate()
    monkeypatch.setattr(service, "_issue_attestation_checks", lambda *_args: [])
    # The registry retraction check must not download the real CSV.
    monkeypatch.setattr(service._rw, "is_retracted", lambda _doi: False)
    out = service._finalize_resolution(
        ref,
        candidate,
        attempts,
        enrichment_continuation={"kind": "enrichment_done", "enriched": dict(candidate)},
    )
    return out


def test_unidentified_metadata_doi_is_not_projected_or_used_for_cache(monkeypatch, tmp_path):
    ref = _reference()
    result = _finalize_weak_candidate(monkeypatch, ref=ref)

    assert result["status"] == "resolved"
    assert result["reference_status_tag"] == "weak_metadata_match"
    assert result["evidence_profile"]["bibliographic_adjudication"]["identity_status"] == "not_identified"
    assert result["identity"] == {
        "scheme": "none",
        "value": "",
        "is_strong": False,
        "class_": "none",
    }
    assert result["identity_state"] == "unverified"
    assert "resolved_identifier" not in result
    assert "identifiers" not in result
    assert result["abstract"] is None
    assert result["fulltext_links"] == []
    assert result["attempts"][0]["fulltext_links"][0]["url"] == f"https://doi.org/{DOI}"

    cache_refs = []
    monkeypatch.setattr(
        pipeline.content_store,
        "find_reusable_parsed_text",
        lambda _run_dir, effective_ref, **_kwargs: cache_refs.append(dict(effective_ref),) or None,
    )
    assert pipeline._cache_gate(str(tmp_path), ref, result) is None
    assert len(cache_refs) == 1
    assert cache_refs[0].get("doi") is None
    assert pipeline._should_fetch(ref, result) is False

    fetched = []
    processed = pipeline.process_source(
        ref,
        str(tmp_path),
        deps=pipeline.ProcessSourceDeps(
            resolve_ref=lambda _ref: result,
            fetch_fulltext=lambda *_args, **_kwargs: fetched.append(True),
        ),
    )
    assert processed.fetched is None
    assert processed.cached_source is None
    assert fetched == []


def test_cited_url_remains_fetchable_without_candidate_doi_overlay(monkeypatch, tmp_path):
    cited_url = "https://example.org/cited-record"
    ref = _reference(url=cited_url)
    result = _finalize_weak_candidate(monkeypatch, ref=ref)
    cache_refs = []
    monkeypatch.setattr(
        pipeline.content_store,
        "find_reusable_parsed_text",
        lambda _run_dir, effective_ref, **_kwargs: cache_refs.append(dict(effective_ref),) or None,
    )

    assert result["identity"]["scheme"] == "none"
    assert result["identity_state"] == "unverified"
    assert pipeline._should_fetch(ref, result) is True
    assert pipeline._cache_gate(str(tmp_path), ref, result) is None
    assert cache_refs[0]["url"] == cited_url
    assert cache_refs[0].get("doi") is None


def test_admitted_metadata_and_declared_doi_keep_their_identity():
    ref = {**_reference(), "doi": DOI}
    result = {
        "status": "resolved",
        "via": "crossref",
        "resolved_identifier": {"type": "doi", "value": DOI, "validated_via": "crossref"},
    }
    decision_result = decision._build_resolution_decision(
        ref,
        result,
        [],
        status="resolved",
        via="crossref",
        reference_status_tag="verified",
        fabrication_risk="low",
        resolution_basis="doi",
        meta={},
        bibliographic_identity_status="identified",
    )

    assert decision_result.identity.scheme == "doi"
    assert decision_result.identity.value == DOI
    assert decision_result.identity_state == "resolved_strong_declared"

    admitted = {
        "status": "resolved",
        "via": "crossref_metadata",
        "matched_title": CITED_TITLE,
        "resolved_identifier": {"type": "doi", "value": DOI, "validated_via": "crossref"},
    }
    admitted_decision = decision._build_resolution_decision(
        _reference(),
        admitted,
        [],
        status="resolved",
        via="crossref_metadata",
        reference_status_tag="verified",
        fabrication_risk="low",
        resolution_basis="metadata_search",
        meta={},
        bibliographic_identity_status="identified",
    )
    assert admitted_decision.identity.scheme == "doi"
    assert admitted_decision.identity.value == DOI
    assert admitted_decision.identity_state == "resolved_strong_discovered"

    for unsupported_title in (
        None,
        "Distinctive unrelated quantum spectroscopy framework for imaginary observatories",
    ):
        unsupported = decision._build_resolution_decision(
            _reference(),
            {**admitted, "matched_title": unsupported_title},
            [],
            status="resolved",
            via="crossref_metadata",
            reference_status_tag="verified",
            fabrication_risk="low",
            resolution_basis="metadata_search",
            meta={},
            bibliographic_identity_status="identified",
        )
        assert unsupported.identity_state == "weakly_corroborated"
        assert not any(
            row["stage"] in {"strong_discovery", "strong_confirmed"}
            for row in unsupported.trace
        )


def test_unidentified_metadata_suppresses_candidate_resolved_identifier():
    candidate = {
        "status": "resolved",
        "via": "crossref_metadata",
        "resolved_identifier": {
            "type": "doi", "value": DOI, "validated_via": "crossref",
        },
    }
    unadmitted = decision._build_resolution_decision(
        _reference(),
        candidate,
        [],
        status="resolved",
        via="crossref_metadata",
        reference_status_tag="weak_metadata_match",
        fabrication_risk="low",
        resolution_basis="metadata_search",
        meta={},
        bibliographic_identity_status="not_identified",
    )

    assert unadmitted.identity.scheme == "none"
    assert unadmitted.identity.value == ""
    assert unadmitted.identity_state == "unverified"
