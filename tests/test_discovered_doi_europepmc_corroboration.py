# tests/test_discovered_doi_europepmc_corroboration.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from core.infra.db.repository import RunRepository
from core.app.library import catalog
from core.app.phases import resolve as resolve_phase
from core.fetch.storage import content_store
from core.app.pipeline import _should_fetch
from core.parse.parsing_common import _make_reference
from core.resolve import service
from core.resolve.providers._pubmed import coordinates as pubmed_coordinates
from core.resolve.providers import crossref_metadata
from core.resolve import resolver_coverage


ANW_RAW = (
    "Zhou, Y. et al. Manipulation of the buried interface for robust "
    "Formamidinium-based Sn-Pb perovskite solar cells with NiOx hole-transport "
    "layers. Angew. Chem. Int. Ed. 62, 202300759 (2023)."
)
ANW_DOI = "10.1002/anie.202300759"
ANW_EPMC_TITLE = (
    "Manipulation of the Buried Interface for Robust Formamidinium-based "
    "Sn-Pb Perovskite Solar Cells with NiO<sub>x</sub> Hole-Transport Layers."
)
ANW_CROSSREF_TITLE = (
    "Manipulation of the Buried Interface for Robust Formamidinium‐based "
    "Sn−Pb Perovskite Solar Cells with NiO<sub>x</sub> Hole‐Transport Layers"
)

SYNTHETIC_RAW = (
    "Rao, K. Study of Sn-Pb interface states with NiOx layers. "
    "Example Journal 5, 101-110 (2024)."
)
SYNTHETIC_DOI = "10.5555/rao.2024.5"
SYNTHETIC_TITLE = "Study of Sn-Pb interface states with NiOx layers."


def _ref(raw: str, *, actual_anw: bool = False) -> dict:
    ref = _make_reference(286 if actual_anw else 1, raw)
    ref.update({
        "id": "epmc-discovered-doi-corroboration",
        "ref_number": 286 if actual_anw else 1,
        "raw_entry": raw,
        "doi": None,
        "pmid": None,
        "pmcid": None,
        "isbn": None,
        "url": None,
    })
    if actual_anw:
        ref.update({
            "source_type": "unknown",
            "source_kind": "unknown",
            "source_type_confidence": "low",
            "indexability": "low",
        })
    else:
        ref.update({
            "source_type": "article",
            "source_kind": "article_like",
            "source_type_confidence": "high",
            "indexability": "high",
        })
    return ref


def _crossref_record(
    *, doi: str, title: str, author: str, year: int,
    venue: str, volume: str, issue: str, page: str,
    include_publisher_pdf_link: bool = True,
) -> dict:
    record = {
        "DOI": doi,
        "type": "journal-article",
        "title": [title],
        "author": [{"given": "Y.", "family": author}],
        "published-print": {"date-parts": [[year]]},
        "container-title": [venue],
        "volume": volume,
        "issue": issue,
        "page": page,
        "URL": f"https://doi.org/{doi}",
        "publisher": "Research Press",
    }
    if include_publisher_pdf_link:
        record["link"] = [{
            "URL": f"https://publisher.example/{doi}/fulltext.pdf",
            "content-type": "application/pdf",
            "intended-application": "text-mining",
        }]
    return record


def _captured_epmc_record() -> dict:
    # Relevant fields from the captured Europe PMC core response in
    # ange-sci-representation-diagnosis-010-001.json (SHA-256
    # f8a7fcd29c0bd8417b7450e95084fd1d18c634bca2332e7be13c7f2b7bc1e6bc).
    names = [
        "Zhou", "Wang", "Jin", "Zhang", "Zou", "Yao", "Zhu", "Cui",
        "Zhang", "Yu", "Chen", "Zhao", "Cao", "Lin", "Tai",
    ]
    return {
        "doi": ANW_DOI,
        "title": ANW_EPMC_TITLE,
        "pubYear": "2023",
        "pubTypeList": {"pubType": ["Journal Article"]},
        "authorList": {
            "author": [{"lastName": name, "firstName": "Y."} for name in names]
        },
        "journalInfo": {
            "yearOfPublication": 2023,
            "volume": "62",
            "issue": "15",
            "journal": {
                "title": "Angewandte Chemie (International ed. in English)",
                "issn": "1433-7851",
                "essn": "1521-3773",
            },
        },
        "pageInfo": "e202300759",
        "abstractText": "Captured EPMC abstract text.",
    }


def _captured_epmc_payload() -> bytes:
    # This fixture is a byte-for-byte copy of the immutable response captured
    # for the source-010 Angew case, rather than a reconstruction from its label.
    body_path = Path(__file__).resolve().parent / "fixtures" / "europepmc_native_core_title_representation.json"
    body = body_path.read_bytes()
    assert hashlib.sha256(body).hexdigest() == (
        "f8a7fcd29c0bd8417b7450e95084fd1d18c634bca2332e7be13c7f2b7bc1e6bc"
    )
    return body


def _synthetic_epmc_record() -> dict:
    record = _captured_epmc_record()
    record.update({
        "doi": SYNTHETIC_DOI,
        "title": SYNTHETIC_TITLE,
        "pubYear": "2024",
        "authorList": {"author": [{"lastName": "Rao", "firstName": "K."}]},
        "journalInfo": {
            "yearOfPublication": 2024,
            "volume": "5",
            "issue": "2",
            "journal": {
                "title": "Example Journal",
                "issn": "2049-3630",
                "essn": "2049-3630",
            },
        },
        "journalVolume": "5",
        "issue": "2",
        "pageInfo": "101-110",
        "publisherName": "Research Press",
        "firstPublicationUrl": "https://publisher.example/article",
        "firstPublicationDate": "2024-02-03",
    })
    return record


def _epmc_payload(record: dict | None = None) -> bytes:
    return json.dumps({
        "hitCount": 1 if record else 0,
        "resultList": {"result": [record] if record else []},
    }).encode("utf-8")


def _run_full_service(
    monkeypatch,
    *,
    raw: str,
    doi: str,
    crossref_title: str,
    author: str,
    year: int,
    venue: str,
    volume: str,
    issue: str,
    page: str,
    epmc_status: int = 200,
    epmc_body: bytes | None = None,
    direct_record: dict | None = None,
    actual_anw: bool = False,
    declared_doi: bool = False,
    include_crossref_pdf_link: bool = True,
) -> tuple[dict, dict, list[str], list[dict]]:
    ref = _ref(raw, actual_anw=actual_anw)
    if declared_doi:
        ref["doi"] = doi
    original_ref = copy.deepcopy(ref)
    crossref_msg = _crossref_record(
        doi=doi, title=crossref_title, author=author, year=year,
        venue=venue, volume=volume, issue=issue, page=page,
        include_publisher_pdf_link=include_crossref_pdf_link,
    )
    direct_msg = direct_record or crossref_msg
    captured_calls: list[str] = []

    def fake_get(url: str, *args, **kwargs):
        captured_calls.append(url)
        parsed = urlparse(url)
        handle_prefix = "/api/handles/"
        agency_prefix = "/doiRA/"
        if parsed.path.startswith(handle_prefix):
            requested_doi = unquote(parsed.path[len(handle_prefix):])
        elif parsed.path.startswith(agency_prefix):
            requested_doi = unquote(parsed.path[len(agency_prefix):])
        else:
            requested_doi = ""
        if parsed.netloc == "doi.org" and requested_doi.casefold() == doi.casefold():
            if parsed.path.startswith("/api/handles/"):
                return 200, json.dumps({"handle": doi, "responseCode": 1})
            if parsed.path.startswith("/doiRA/"):
                return 200, json.dumps([{"DOI": doi, "RA": "Crossref"}])
        if parsed.netloc == "api.crossref.org":
            if parsed.path.rstrip("/") == "/works":
                return 200, json.dumps({
                    "message": {"items": [crossref_msg], "total-results": 1},
                }).encode("utf-8")
            if "/works/" in parsed.path:
                requested = unquote(parsed.path.split("/works/", 1)[1])
                if requested.casefold() == doi.casefold():
                    return 200, json.dumps({"message": direct_msg}).encode("utf-8")
                return 404, b'{"message":{}}'
        if parsed.netloc == "www.ebi.ac.uk":
            query = parse_qs(parsed.query).get("query", [""])[0]
            if query.startswith("TITLE:"):
                return 200, _epmc_payload()
            if query == f'DOI:"{doi}"':
                body = epmc_body if epmc_body is not None else _epmc_payload(
                    _synthetic_epmc_record()
                )
                if actual_anw and epmc_body is None:
                    body = _captured_epmc_payload()
                return epmc_status, body
        raise AssertionError(f"unexpected offline HTTP request: {url}")

    class OpenAlexFixture:
        NAME = "openalex"
        RESOLVE_NAME = "openalex_search"

        @staticmethod
        def supports(_ref: dict) -> bool:
            return True

        @staticmethod
        def discover(_source_ref: dict) -> dict:
            return {"status": "unverified", "via": "openalex_search"}

    monkeypatch.setattr(service, "_get", fake_get)
    monkeypatch.setattr(service, "_resolver_registry", lambda: {
        "crossref_metadata": crossref_metadata,
        "openalex_search": OpenAlexFixture,
    })
    monkeypatch.setattr(service, "_load_fallback_order", lambda: ["openalex_search"])
    monkeypatch.setattr(service._rw, "load", lambda _email: None)
    monkeypatch.setattr(service._rw, "is_retracted", lambda _doi: False)
    monkeypatch.setattr(service, "_pubmed_enrich", lambda _ref: None)
    monkeypatch.setattr(pubmed_coordinates, "pubmed_coordinate_correction_search", lambda _ref, **_kwargs: None)
    monkeypatch.setattr(pubmed_coordinates, "pubmed_coordinate_occupancy_search", lambda *a, **k: None)
    monkeypatch.setattr(service.resolver_modules, "authoritative_identifier_capable", lambda: {})
    monkeypatch.setattr(service.resolver_modules, "resolve_enrichers", lambda: [])
    monkeypatch.setattr(service.resolver_modules, "occupy_coordinates", lambda _ref: [])
    monkeypatch.setattr(resolver_coverage, "coverage_authority", lambda _ref: None)

    result = service.resolve(ref)
    return result, ref, original_ref, captured_calls


@pytest.mark.parametrize(
    ("actual_anw", "raw", "doi", "crossref_title", "author", "year", "venue", "volume", "issue", "page"),
    [
        (
            True, ANW_RAW, ANW_DOI, ANW_CROSSREF_TITLE, "Zhou", 2023,
            "Angewandte Chemie International Edition", "62", "15", "e202300759",
        ),
        (
            False, SYNTHETIC_RAW, SYNTHETIC_DOI,
            "Study of Sn−Pb interface states with NiO<sub>x</sub> layers.",
            "Rao", 2024, "Example Journal", "5", "2", "101-110",
        ),
    ],
)
def test_weak_crossref_doi_is_only_a_lead_until_full_epmc_profile_and_direct_validation(
    monkeypatch, tmp_path, actual_anw, raw, doi, crossref_title, author, year, venue, volume, issue, page,
):
    result, ref, original_ref, calls = _run_full_service(
        monkeypatch,
        raw=raw,
        doi=doi,
        crossref_title=crossref_title,
        author=author,
        year=year,
        venue=venue,
        volume=volume,
        issue=issue,
        page=page,
        actual_anw=actual_anw,
    )

    assert ref["doi"] is None
    assert ref == original_ref
    assert result["status"] == "resolved"
    assert result["resolved_identifier"] == {
        "type": "doi", "value": doi, "validated_via": "crossref",
    }
    assert result["matched_title"] == (ANW_EPMC_TITLE if actual_anw else SYNTHETIC_TITLE)
    assert _should_fetch(ref, result) is True
    if not actual_anw:
        assert result["matched_author_records"] == [{
            "name": "Rao, K.", "given": "K.", "family": "Rao",
        }]
        assert result["matched_venue"] == "Example Journal"
        assert result["matched_year"] == 2024
        assert result["matched_volume"] == "5"
        assert result["matched_issue"] == "2"
        assert result["matched_page"] == "101-110"
        assert result["matched_publisher"] == "Research Press"
        assert result["matched_url"] == "https://publisher.example/article"
        assert result["publication_date"] == "2024-02-03"

    weak_crossref = [
        attempt for attempt in result["attempts"]
        if attempt.get("via") == "crossref_metadata"
        and attempt.get("doi") == doi
        and isinstance(attempt.get("metadata_match"), dict)
    ]
    assert weak_crossref
    assert weak_crossref[0]["metadata_match"]["author_match"] is True
    assert weak_crossref[0]["metadata_match"]["year_match"] is True
    assert weak_crossref[0]["metadata_match"]["title_overlap"] == 0.0

    native_candidate = next(
        attempt for attempt in result["attempts"]
        if attempt.get("via") == "europepmc"
        and attempt.get("resolution_basis") == "metadata_search"
        and attempt.get("doi") == doi
    )
    assert native_candidate["metadata_match"]["title_overlap"] >= 0.90
    assert native_candidate["metadata_match"]["author_match"] is True
    assert native_candidate["metadata_match"]["year_match"] is True
    provider_reason = native_candidate["reason"]
    assert "query_url=https://www.ebi.ac.uk/europepmc/webservices/rest/search?" in provider_reason
    response_digest = provider_reason.rsplit("decoded_response_sha256=", 1)[1]
    assert len(response_digest) == 64
    assert all(char in "0123456789abcdef" for char in response_digest)
    if actual_anw:
        assert response_digest == hashlib.sha256(
            _captured_epmc_payload().decode("utf-8").encode("utf-8")
        ).hexdigest()
    locator = next(
        item for item in native_candidate["metadata_match"]["coordinate_comparisons"]
        if item["kind"] == ("article_number" if actual_anw else "article_page_range")
    )
    if actual_anw:
        # The existing comparator treats this e-prefixed article number as
        # inconclusive; retain that exact native coordinate evidence without
        # inventing an article-number normalization.
        assert locator == {
            "kind": "article_number",
            "cited_value": "202300759",
            "matched_value": None,
            "status": "inconclusive",
        }
    else:
        assert locator["matched_value"] == "101-110"
        assert locator["status"] == "match"
    direct_validation = next(
        attempt for attempt in result["attempts"]
        if attempt.get("via") == "identifier_validation:crossref"
        and attempt.get("identifier_value") == doi
    )
    assert direct_validation["metadata_match"]["title_overlap"] == 0.0
    direct_locator = next(
        item for item in direct_validation["metadata_match"]["coordinate_comparisons"]
        if item["kind"] == locator["kind"]
    )
    assert direct_locator == locator
    assert ref["raw_entry"] == raw
    assert ref["doi"] is None
    doi_queries = [
        url for url in calls
        if urlparse(url).netloc == "www.ebi.ac.uk"
        and parse_qs(urlparse(url).query).get("query") == [f'DOI:"{doi}"']
    ]
    assert doi_queries
    assert len(doi_queries) == 1

    repo = RunRepository.create(
        str(tmp_path), run_id="epmc-discovered-doi-corroboration",
        input_path="fixture.txt", input_sha256="x", accuracy="standard",
        style=None, model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="fixture",
    )
    try:
        repo.replace_parse_payload(
            claims=[], references=[{
                "id": ref["id"], "ref_number": ref["ref_number"],
                "raw_entry": ref["raw_entry"],
            }], citations=[],
        )
        repo.upsert_resolve_result(ref["id"], result)
        stored = repo.get_resolve_result(ref["id"])
        assert stored is not None
        stored_epmc = next(
            attempt for attempt in stored.attempts
            if attempt.get("via") == "europepmc"
            and attempt.get("resolution_basis") == "metadata_search"
        )
        assert stored_epmc["metadata_match"] == native_candidate["metadata_match"]
        assert stored_epmc["reason"] == provider_reason
        assert "matched_author_records" not in stored_epmc
        if not actual_anw:
            assert stored_epmc["matched_authors"] == ["Rao, K."]
            assert "matched_volume" not in stored_epmc
            stored_validation = next(
                attempt for attempt in stored.attempts
                if attempt.get("via") == "identifier_validation:crossref"
                and attempt.get("identifier_value") == doi
            )
            assert stored_validation["metadata_match"] == direct_validation["metadata_match"]
    finally:
        repo.close()

    if not actual_anw:
        monkeypatch.setenv(content_store.ENV_STATE_DIR, str(tmp_path / "library-state"))
        library_run = str(tmp_path / "library-run")
        resolve_phase._record_library_resolution(
            library_run, ref, result, method="resolver_test",
        )
        inventory = catalog.inventory(library_run, query=SYNTHETIC_TITLE)
        assert inventory["total"] == 1
        item = inventory["items"][0]
        assert item["authors"][0]["name"] == "Rao, K."
        assert item["authors"][0]["given"] == "K."
        assert item["authors"][0]["family"] == "Rao"
        assert item["journal"] == "Example Journal"
        assert item["year"] == 2024
        assert item["volume"] == "5"
        assert item["issue"] == "2"
        assert item["pages"] == "101-110"
        assert item["publisher"] == "Research Press"
        assert item["url"] == "https://publisher.example/article"
        cached_resolution = catalog.lookup_resolution(library_run, ref)
        assert cached_resolution is not None


def test_declared_crossref_result_persists_rich_library_metadata_and_link_evidence(
    monkeypatch, tmp_path,
):
    result, ref, original_ref, _calls = _run_full_service(
        monkeypatch,
        raw=SYNTHETIC_RAW,
        doi=SYNTHETIC_DOI,
        crossref_title=SYNTHETIC_TITLE,
        author="Rao",
        year=2024,
        venue="Example Journal",
        volume="5",
        issue="2",
        page="101-110",
        declared_doi=True,
        include_crossref_pdf_link=True,
    )

    assert ref == original_ref
    assert result["status"] == "resolved"
    assert result["matched_author_records"] == [{
        "name": "Y. Rao", "given": "Y.", "family": "Rao",
    }]
    assert result["matched_venue"] == "Example Journal"
    assert result["matched_year"] == 2024
    assert result["matched_volume"] == "5"
    assert result["matched_issue"] == "2"
    assert result["matched_page"] == "101-110"
    assert result["matched_publisher"] == "Research Press"
    assert result["matched_url"] == f"https://doi.org/{SYNTHETIC_DOI}"
    crossref_link = next(
        link for link in result["fulltext_links"]
        if link["url"] == f"https://publisher.example/{SYNTHETIC_DOI}/fulltext.pdf"
    )
    assert crossref_link["intended_application"] == "text-mining"

    repo = RunRepository.create(
        str(tmp_path), run_id="declared-crossref-library-metadata",
        input_path="fixture.txt", input_sha256="x", accuracy="standard",
        style=None, model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="fixture",
    )
    try:
        repo.replace_parse_payload(
            claims=[], references=[{
                "id": ref["id"], "ref_number": ref["ref_number"],
                "raw_entry": ref["raw_entry"],
            }], citations=[],
        )
        repo.upsert_resolve_result(ref["id"], result)
        stored = repo.get_resolve_result(ref["id"])
        assert stored is not None
        assert stored.matched_title == result["matched_title"]
        assert result["selected_metadata_receipt"] is not None
        assert stored.selected_metadata_receipt == result["selected_metadata_receipt"]
        persisted_link = next(
            link for link in stored.fulltext_links
            if link["url"] == f"https://publisher.example/{SYNTHETIC_DOI}/fulltext.pdf"
        )
        assert persisted_link["intended_application"] == "text-mining"
        assert all(
            "matched_author_records" not in attempt
            and "matched_volume" not in attempt
            and "selected_metadata_receipt" not in attempt
            for attempt in stored.attempts
        )
    finally:
        repo.close()

    monkeypatch.setenv(content_store.ENV_STATE_DIR, str(tmp_path / "library-state"))
    library_run = str(tmp_path / "library-run")
    resolve_phase._record_library_resolution(
        library_run, ref, result, method="resolver_test",
    )
    cached = catalog.lookup_resolution(library_run, ref)
    assert cached is not None
    cached_author = cached["metadata"]["authors"][0]
    assert cached_author["name"] == "Y. Rao"
    assert cached_author["given"] == "Y."
    assert cached_author["family"] == "Rao"
    assert cached["metadata"]["journal"] == "Example Journal"
    assert cached["metadata"]["year"] == 2024
    assert cached["metadata"]["volume"] == "5"
    assert cached["metadata"]["issue"] == "2"
    assert cached["metadata"]["pages"] == "101-110"
    assert cached["metadata"]["publisher"] == "Research Press"
    assert cached["metadata"]["url"] == f"https://doi.org/{SYNTHETIC_DOI}"
    cached_link = next(
        link for link in cached["evidence_payload"]["fulltext_links"]
        if link["url"] == f"https://publisher.example/{SYNTHETIC_DOI}/fulltext.pdf"
    )
    assert cached_link["intended_application"] == "text-mining"


def _mutated_record(case: str) -> tuple[str, dict | None, int, bytes | None, dict | None]:
    raw = SYNTHETIC_RAW
    record = _synthetic_epmc_record()
    status = 200
    body = None
    direct = None
    if case == "nohits":
        body = _epmc_payload()
    elif case == "duplicate_records":
        body = json.dumps({
            "hitCount": 2,
            "resultList": {"result": [copy.deepcopy(record), copy.deepcopy(record)]},
        }).encode("utf-8")
    elif case == "malformed":
        body = b"{not-json"
    elif case == "malformed_author_list":
        record["authorList"] = "unexpected-shape"
    elif case == "malformed_pub_type_list":
        record["pubTypeList"] = "unexpected-shape"
    elif case == "malformed_fulltext_list":
        record["fullTextUrlList"] = "unexpected-shape"
    elif case == "http403":
        status = 403
        body = b"forbidden"
    elif case == "http429":
        status = 429
        body = b"rate limited"
    elif case == "wrong_epmc_doi":
        record["doi"] = "10.5555/not-the-lead"
    elif case == "wrong_direct_doi":
        direct = _crossref_record(
            doi="10.5555/not-the-lead", title="Unrelated provider title",
            author="Rao", year=2024, venue="Example Journal", volume="5",
            issue="2", page="101-110",
        )
    elif case == "missing_direct_doi":
        direct = _crossref_record(
            doi=SYNTHETIC_DOI, title="Unrelated provider title",
            author="Rao", year=2024, venue="Example Journal", volume="5",
            issue="2", page="101-110",
        )
        direct.pop("DOI")
    elif case == "author_mismatch":
        record["authorList"]["author"][0]["lastName"] = "Other"
    elif case == "year_mismatch":
        record["pubYear"] = "2023"
    elif case == "wrong_work_type":
        record["pubTypeList"]["pubType"] = ["Book Chapter"]
    elif case == "container_volume_conflict":
        record["journalInfo"]["journal"]["title"] = "Other Journal"
        record["journalInfo"]["volume"] = "7"
        record["pageInfo"] = "999-1009"
    elif case == "container_locator_conflict":
        record["journalInfo"]["journal"]["title"] = "Other Journal"
        record["pageInfo"] = "999-1009"
    elif case == "volume_locator_conflict":
        record["journalInfo"]["volume"] = "7"
        record["pageInfo"] = "999-1009"
    elif case.startswith("missing_"):
        field = case.removeprefix("missing_")
        if field == "title":
            record.pop("title")
        elif field == "authors":
            record.pop("authorList")
        elif field == "year":
            record.pop("pubYear")
        elif field == "journal":
            record["journalInfo"].pop("journal")
        elif field == "volume":
            record["journalInfo"].pop("volume")
        elif field == "page":
            record.pop("pageInfo")
        elif field == "issn":
            record["journalInfo"]["journal"].pop("issn")
            record["journalInfo"]["journal"].pop("essn")
        elif field == "type":
            record.pop("pubTypeList")
    elif case == "unicode_minus":
        record["title"] = record["title"].replace("Sn-Pb", "Sn−Pb")
    elif case == "greek":
        raw = "Rao, K. Study of α-Sn interface states. Example Journal 5, 101-110 (2024)."
        record["title"] = "Study of β-Sn interface states."
    elif case == "charge":
        raw = "Rao, K. Study of NiO⁻ interface states. Example Journal 5, 101-110 (2024)."
        record["title"] = "Study of NiO²⁻ interface states."
    elif case == "operator":
        record["title"] = "Study of Sn+Pb interface states with NiOx layers."
    elif case == "ordinal":
        raw = "Rao, K. Study of group 2 lattice states. Example Journal 5, 101-110 (2024)."
        record["title"] = "Study of group 3 lattice states."
    else:
        raise AssertionError(case)
    return raw, record, status, body, direct


@pytest.mark.parametrize(
    "case",
    [
        "nohits", "duplicate_records", "malformed", "malformed_author_list",
        "malformed_pub_type_list", "malformed_fulltext_list", "http403", "http429", "wrong_epmc_doi",
        "wrong_direct_doi", "missing_direct_doi", "author_mismatch", "year_mismatch", "wrong_work_type",
        "container_volume_conflict", "container_locator_conflict", "volume_locator_conflict",
        "missing_title", "missing_authors", "missing_year",
        "missing_journal", "missing_volume", "missing_page", "missing_issn", "missing_type",
        "unicode_minus", "greek", "charge", "operator", "ordinal",
    ],
)
def test_unconfirmed_or_conflicting_epmc_candidate_never_admits_discovered_doi(monkeypatch, case):
    raw, record, status, body, direct = _mutated_record(case)
    result, ref, original_ref, _calls = _run_full_service(
        monkeypatch,
        raw=raw,
        doi=SYNTHETIC_DOI,
        crossref_title="Unrelated metadata title without source ordinals",
        author="Rao",
        year=2024,
        venue="Example Journal",
        volume="5",
        issue="2",
        page="101-110",
        epmc_status=status,
        epmc_body=body if body is not None else _epmc_payload(record),
        direct_record=direct,
    )

    assert ref["doi"] is None
    assert ref == original_ref
    assert result.get("resolved_identifier") is None, (case, result)
    assert result.get("identity", {}).get("is_strong") is not True, (case, result)
    assert any(
        attempt.get("via") == "crossref_metadata"
        and attempt.get("doi") == SYNTHETIC_DOI
        for attempt in result.get("attempts", [])
    ), (case, result.get("attempts"))
    if case in {
        "container_volume_conflict", "container_locator_conflict", "volume_locator_conflict",
    }:
        # Native hard-pair rejection must happen before direct DOI validation;
        # later evidence cannot erase an incompatibility in the lead record.
        assert not any(
            attempt.get("via") == "identifier_validation:crossref"
            and attempt.get("identifier_value") == SYNTHETIC_DOI
            for attempt in result.get("attempts", [])
        ), result.get("attempts")
