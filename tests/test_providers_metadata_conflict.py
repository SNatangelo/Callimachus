# tests/test_providers_metadata_conflict.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Title-search DOI candidates must not override conflicting bibliographic identity."""

from __future__ import annotations

import json
import time
import urllib.parse

import pytest

from core.resolve import service as resolve
from core.resolve import result_metadata

from core.resolve import service as resolve
from core.infra.db.repository import (
    RunRepository,
    _validate_metadata_match,
    _validate_resolve_fulltext_payload,
)
from core.resolve import decision, matching
from core.resolve.providers import (
    crossref_metadata,
    datacite,
    lens,
    openalex,
    semantic_scholar,
)
from core.fetch.extraction import fetch_html
from core.resolve.providers._openalex import work_result


def _positive_doi_org_fixture(monkeypatch, doi: str) -> None:
    def get(url, accept="application/json"):
        del accept
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parsed.path)
        if parsed.hostname == "doi.org" and path == f"/doiRA/{doi}":
            return 200, json.dumps([{"DOI": doi, "RA": "Crossref"}])
        raise AssertionError(f"unexpected DOI authority request: {url}")

    monkeypatch.setattr(resolve, "_get", get)


@pytest.fixture(autouse=True)
def _offline_retraction_watch(monkeypatch, tmp_path):
    mailto = "fixture@example.invalid"
    monkeypatch.setenv("CITATION_VERIFIER_MAILTO", mailto)
    monkeypatch.setattr(resolve._rw, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(resolve._rw, "CACHE_FILE", tmp_path / "retraction_watch.csv")
    # Hermetic registry: a fresh, empty in-memory set, so no lookup reaches the
    # download path (is_retracted would otherwise refresh an expired set).
    monkeypatch.setattr(resolve._rw, "_loaded_set", set())
    monkeypatch.setattr(resolve._rw, "_loaded_export", None)
    monkeypatch.setattr(resolve._rw, "_loaded_at", time.time())

    class CsvResponse:
        status = 200

        def read(self):
            return b"DOI\n"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def retraction_watch_open_request(request, timeout):
        assert request.full_url == (
            "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"
        )
        assert timeout == resolve._rw.TIMEOUT
        return CsvResponse()

    monkeypatch.setattr(resolve._rw, "open_request", retraction_watch_open_request)
from core.fetch.candidates import _finalize_specs
from core.fetch.queue import _candidate_context


def _response(items: list[dict]) -> tuple[int, str]:
    return 200, json.dumps({"message": {"items": items}})


def test_metadata_matching_repairs_line_break_hyphenation_and_degraded_short_title():
    conway = {
        "title": "Organization in autobiograph-\nical memory",
        "raw_entry": (
            "Conway, M. A., & Bekerian, D. A. (1987). Organization in "
            "autobiograph-\nical memory. Memory & Cognition, 15, 119–132."
        ),
        "year": 1987,
    }
    conway_record = {
        "title": ["Organization in autobiographical memory"],
        "author": [{"family": "Conway"}],
        "published-print": {"date-parts": [[1987]]},
        "container-title": ["Memory & Cognition"],
    }
    profile = matching.profiles._metadata_match_profile(
        conway, conway_record, conway_record["title"][0],
    )
    assert profile["title_overlap"] == 1.0
    assert profile["author_match"] is True

    metzger = {
        "title": "Nano Lett",
        "raw_entry": (
            "Metzger, B.; Hentschel, M. Doubling the effciency of third harmonic "
            "generation by positioning ITO nanocrystals into the hot-spot of "
            "plasmonic gap-antennas. Nano Lett. 2014, 14, 2867–2872."
        ),
        "year": 2014,
    }
    metzger_record = {
        "title": [(
            "Doubling the efficiency of third harmonic generation by positioning "
            "ITO nanocrystals into the hot-spot of plasmonic gap-antennas"
        )],
        "author": [{"family": "Metzger"}],
        "published-print": {"date-parts": [[2014]]},
        "container-title": ["Nano Letters"],
    }
    profile = matching.profiles._metadata_match_profile(
        metzger, metzger_record, metzger_record["title"][0],
    )
    assert profile["title_overlap"] == 0.0
    assert matching.titles.title_overlap(
        metzger_record["title"][0], metzger["raw_entry"],
    ) >= 0.85
    assert profile["author_match"] is True


def test_crossref_retries_without_year_when_filtered_rows_are_all_incompatible(monkeypatch):
    ref = {
        "title": (
            "Home versus abroad: China’s differing sovereignty concepts in the "
            "South China Sea and the Arctic"
        ),
        "raw_entry": (
            "Liselotte Odgaard, Home versus abroad: China’s differing sovereignty "
            "concepts in the South China Sea and the Arctic, 37 Cambridge Rev. "
            "Int’l Affs. 60 (2024)."
        ),
        "year": 2024,
        "source_type": "article",
        "source_kind": "article_like",
    }
    unrelated = [{
        "DOI": f"10.9999/wrong-{index}",
        "title": [f"Unrelated filtered result number {index}"],
        "author": [{"family": "Other"}],
        "published-print": {"date-parts": [[2024]]},
        "container-title": ["Other Journal"],
    } for index in range(5)]
    exact = {
        "DOI": "10.1080/09557571.2022.2078278",
        "title": [ref["title"]],
        "author": [{"family": "Odgaard"}],
        "published-online": {"date-parts": [[2022]]},
        "published-print": {"date-parts": [[2024]]},
        "container-title": ["Cambridge Review of International Affairs"],
        "type": "journal-article",
    }
    filters = []

    def get(url, *_args, **_kwargs):
        parsed = urllib.parse.urlsplit(url)
        assert parsed.hostname == "api.crossref.org"
        assert parsed.path == "/works"
        query = urllib.parse.parse_qs(parsed.query)
        assert query.get("query.bibliographic") == [
            "Home versus abroad: China’s differing sovereignty concepts in the South China Sea and the Arctic odgaard"
            if query.get("filter") else ref["raw_entry"]
        ]
        filters.append(query.get("filter", [None])[0])
        return _response(unrelated if query.get("filter") else [exact])

    monkeypatch.setattr(resolve, "_get", get)
    result = crossref_metadata.discover(ref)

    assert filters[0] == "from-pub-date:2023,until-pub-date:2025"
    assert None in filters
    assert len(filters) == 2
    assert result["status"] == "resolved"
    assert resolve._result_doi(result) == "10.1080/09557571.2022.2078278"


def test_openalex_repository_location_is_not_projected_as_publication_venue():
    msg = work_result._to_crossref_like({
        "title": "The Generative Internet",
        "publication_year": 2005,
        "authorships": [{"author": {"display_name": "Jonathan Zittrain"}}],
        "primary_location": {"source": {
            "display_name": "Digital Access to Scholarship at Harvard",
            "type": "repository",
        }},
    })
    assert msg["container-title"] == []

    profile = matching.profiles._metadata_match_profile({
        "title": "The Generative Internet",
        "raw_entry": (
            "Jonathan L. Zittrain, The Generative Internet, 119 Harv. L. Rev. "
            "1975, 1981 (2006)."
        ),
        "year": 2006,
    }, msg, "The Generative Internet")
    assert profile["title_overlap"] == 1.0
    assert profile["author_match"] is True
    assert profile["venue_overlap"] is None


def _mla7_ref() -> dict:
    return {
        "id": "mla7",
        "ref_number": 7,
        "raw_entry": (
            'Heneks, Grace. "What Race Problem?" MELUS, vol. 45, no. 4, '
            "winter 2020, pp. 133-54. JSTOR, "
            "https://www.jstor.org/stable/10.2307/27105880."
        ),
        "title": '"What Race Problem?" MELUS, vol',
        "year": 2020,
        "doi": "10.2307/27105880",
        "source_type": "article",
        "source_kind": "article_like",
    }


def _mla7_crossref_record() -> dict:
    return {
        "DOI": "10.1093/melus/mlaa044",
        "title": [
            "“What Race Problem?”: The Satirical Gaze of (White) History in "
            "<i>The Underground Railroad</i>"
        ],
        "author": [{"family": "Heneks", "given": "Grace"}],
        "published-print": {"date-parts": [[2021]]},
        "published-online": {"date-parts": [[2020]]},
        "container-title": ["MELUS"],
        "type": "journal-article",
        "link": [{
            "URL": "https://academic.oup.com/melus/article-pdf/46/1/133/mlaa044.pdf",
            "content-type": "application/pdf",
        }],
    }


def test_mla7_short_title_is_accepted_only_in_identifier_fallback_context(monkeypatch):
    ref = _mla7_ref()
    record = _mla7_crossref_record()
    monkeypatch.setattr(resolve._rw, "is_retracted", lambda _doi: False)

    def get(url, *_args, **_kwargs):
        parsed = urllib.parse.urlsplit(url)
        assert parsed.hostname == "api.crossref.org"
        assert parsed.path == "/works"
        query = urllib.parse.parse_qs(parsed.query)
        bibliographic = query.get("query.bibliographic")
        assert len(bibliographic or []) == 1
        assert '"what race problem?"' in bibliographic[0].casefold()
        return _response([record])

    old_get = resolve._get
    try:
        resolve._get = get
        ordinary = crossref_metadata.discover(ref)
        fallback = crossref_metadata.discover(ref, identifier_fallback=True)
    finally:
        resolve._get = old_get

    assert ordinary["status"] == "unverified"
    assert ordinary["metadata_match"]["title_overlap"] == 0.333
    assert ordinary["metadata_match"]["year_match"] is False
    assert not ordinary.get("fulltext_links")

    assert fallback["status"] == "resolved"
    assert fallback["reason"] == (
        "metadata search match via strict short-title identifier fallback"
    )
    assert fallback["metadata_match"] == ordinary["metadata_match"]
    assert fallback["fulltext_links"][0]["content_type"] == "application/pdf"


def test_short_title_identifier_fallback_match_fails_closed_at_every_boundary():
    ref = _mla7_ref()
    record = _mla7_crossref_record()
    matched_title = record["title"][0]
    profile = matching.profiles._metadata_match_profile(ref, record, matched_title)

    def accepted(
        *,
        candidate_ref: dict | None = None,
        candidate_title: str | None = None,
        candidate_profile: dict | None = None,
        identifier_fallback: bool = True,
    ) -> bool:
        return matching.titles._short_quoted_title_identifier_fallback_match(
            candidate_ref or ref,
            candidate_title or matched_title,
            candidate_profile or profile,
            identifier_fallback=identifier_fallback,
        )

    assert accepted()
    assert not accepted(identifier_fallback=False)
    assert not accepted(candidate_profile={
        **profile, "author_match": True, "matched_first_author": "smith",
    })
    assert not accepted(candidate_profile={
        **profile, "matched_venue": "American Literature",
    })
    assert not accepted(candidate_profile={**profile, "matched_year": 2022})
    assert not accepted(candidate_title="The Satirical Gaze: What Race Problem?")
    assert not accepted(candidate_ref={
        **ref,
        "raw_entry": 'Heneks, Grace. "Race Problem?" MELUS, winter 2020.',
    })


def test_crossref_license_is_declared_metadata_not_open_access_or_observed_fulltext():
    meta = crossref_metadata._fulltext_meta({
        "DOI": "10.9999/licensed-only",
        "license": [{"URL": "https://example.org/license"}],
        "link": [{"URL": "https://example.org/landing", "content-type": "text/html"}],
    })

    assert meta["oa_declared_status"] == "licensed"
    assert meta["oa_status"] == "unknown"
    assert meta["fulltext_exists"] is True
    assert meta["fulltext_links"][-1]["content_type"] == "doi"


def test_crossref_doi_landing_alone_does_not_claim_fulltext_exists():
    meta = crossref_metadata._fulltext_meta({"DOI": "10.9999/doi-only"})

    assert meta["fulltext_exists"] == "unknown"
    assert meta["oa_status"] == "unknown"


def test_crossref_registered_resource_mapping_survives_resolve_and_matches_landing(tmp_path):
    doi = "10.65109/sibo5381"
    resource_url = "https://dl.acm.org/doi/10.5555/2484920.2485087"
    title = "Object focused q-learning for autonomous agents"
    crossref_record = {
        "DOI": doi,
        "type": "proceedings-article",
        "title": [title],
        "author": [
            {"given": "Luis C.", "family": "Cobo"},
            {"given": "Charles L.", "family": "Isbell"},
            {"given": "Andrea L.", "family": "Thomaz"},
        ],
        "published": {"date-parts": [[2013, 5, 6]]},
        "resource": {"primary": {"URL": resource_url}},
    }
    projected = crossref_metadata._fulltext_meta(crossref_record)
    assert projected["fulltext_exists"] == "unknown"
    # Only a distinct DOI embedded in the exact publisher /doi/<DOI> path is
    # registered-resource identity evidence for an existing DOI resolution.
    for primary_url in (
        "https://dl.acm.org/doi/10.65109/sibo5381",
        "https://dl.acm.org/content/10.5555/2484920.2485087",
    ):
        ordinary = crossref_metadata._fulltext_meta({
            **crossref_record, "resource": {"primary": {"URL": primary_url}},
        })
        assert ordinary["fulltext_exists"] == "unknown"
        assert ordinary["fulltext_links"][-1] == {
            "url": f"https://doi.org/{doi}", "content_type": "doi",
        }
    result = resolve._annotate_primary_fulltext_links({
        "status": "resolved",
        "via": "crossref_metadata",
        "doi": doi,
        "resolved_identifier": {
            "type": "doi", "value": doi, "validated_via": "crossref",
        },
        "matched_title": title,
        "matched_authors": ["Cobo", "Isbell", "Thomaz"],
        "matched_year": 2013,
        "existence_confidence": "medium",
        "metadata_match": {"score": 0.91},
        "work_type": "proceedings-article",
        "fulltext_exists": projected["fulltext_exists"],
        "fulltext_links": projected["fulltext_links"],
    })
    ref = {
        "id": "r1",
        "ref_number": 2,
        "raw_entry": (
            "Luis C. Cobo, Charles L. Isbell, and Andrea L. Thomaz. 2013. "
            "Object Focused Q-learning for Autonomous Agents. In AAMAS."
        ),
        "title": title,
        "year": 2013,
        "ay_surname": "cobo",
        "source_type": "unknown",
        "source_kind": "report_like",
    }
    repo = RunRepository.create(
        str(tmp_path), run_id="crossref-resource", input_path="in", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="f",
    )
    try:
        repo.replace_parse_payload(claims=[], references=[ref], citations=[])
        # Resolve's finalizer emits no top-level doi or metadata_match; the run
        # database refuses them.
        repo.upsert_resolve_result("r1", {
            key: value for key, value in result.items()
            if key not in {"doi", "metadata_match"}
        })
        stored = repo.get_resolve_result("r1")
        assert stored is not None
        identity_context = stored.fulltext_links[0]["identity_context"]
        assert identity_context["canonical_url"] == resource_url
        assert identity_context["source_confidence"] == 0.91

        resolve_result = {
            "status": stored.status,
            "via": stored.via,
            "matched_title": stored.matched_title,
            "resolved_identifier": stored.resolved_identifier,
        }
        landing_meta = {
            "dc.identifier": ["2485087", "10.5555/2484920.2485087"],
            "publication_doi": ["10.5555/2484920.2485087"],
            "og:title": [
                f"{title} | Proceedings of the 2013 international conference "
                "on Autonomous agents and multi-agent systems"
            ],
        }

        def profile(
            *,
            reference=ref,
            metadata=landing_meta,
            context=identity_context,
            requested=f"https://doi.org/{doi}",
            final=resource_url,
        ):
            return fetch_html.landing_identity_profile(
                reference,
                resolve_result,
                metadata,
                context,
                requested_url=requested,
                final_url=final,
            )

        landing = profile()

        assert landing["status"] == "matched"
        assert landing["canonical_doi"] == doi

        duplicate_specs = _finalize_specs([
            {
                "url": f"https://doi.org/{doi}",
                "method": "metadata",
                "kind": "doi",
                "identity_context": dict(identity_context),
            },
            {
                "url": f"https://doi.org/{doi}",
                "method": "metadata",
                "kind": "doi",
                "identity_context": dict(identity_context, title="Unrelated title"),
            },
        ])
        assert len(duplicate_specs) == 1
        assert duplicate_specs[0]["identity_context_conflict"] is True
        conflicted_context = _candidate_context(duplicate_specs[0])
        assert conflicted_context["context_conflict"] is True
        assert profile(context=conflicted_context)["status"] == "conflict"

        mismatched_resource = dict(identity_context, canonical_url=resource_url + "?other=1")
        assert profile(context=mismatched_resource)["status"] == "conflict"
        assert profile(final=resource_url + "?other=1")["status"] == "conflict"

        extra_doi = dict(landing_meta, **{
            "dc.identifier": ["2485087", "10.5555/2484920.2485087", "10.5555/other"]
        })
        assert profile(metadata=extra_doi)["status"] == "conflict"
        assert profile(reference=dict(ref, doi="10.9999/different"))["status"] == "conflict"
        assert profile(reference=dict(ref, doi=doi))["status"] == "conflict"
        assert profile(
            reference=dict(ref, pmid="12345678"),
            metadata=dict(landing_meta, citation_pmid=["87654321"]),
        )["status"] == "conflict"

        malformed_resource = dict(identity_context, canonical_url="javascript:open(1)")
        assert profile(context=malformed_resource)["status"] == "conflict"
        wrong_provider = dict(identity_context, provider="other_provider")
        assert profile(context=wrong_provider)["status"] == "conflict"

        wrong_component = dict(landing_meta, **{
            "og:title": [f"Unrelated title | {title}"]
        })
        assert profile(metadata=wrong_component)["status"] == "conflict"
        no_component = dict(landing_meta, **{
            "og:title": [f"{title} companion proceedings title"]
        })
        assert profile(metadata=no_component)["status"] == "conflict"
        wrong_explicit_title = dict(landing_meta, **{
            "citation_title": ["Unrelated cited title"]
        })
        assert profile(metadata=wrong_explicit_title)["status"] == "conflict"
    finally:
        repo.close()


def test_crossref_deduplicates_repeated_fulltext_url_before_persistence():
    pdf_url = (
        "https://pubs.aip.org/aip/apl/article-pdf/doi/"
        "10.1063/1.5100160/14522339/241902_1_online.pdf"
    )
    meta = crossref_metadata._fulltext_meta({
        "DOI": "10.1063/1.5100160",
        "link": [
            {"URL": pdf_url, "content-type": "application/pdf", "intended-application": use}
            for use in ("text-mining", "syndication", "similarity-checking")
        ],
    })

    assert [link["url"] for link in meta["fulltext_links"]] == [
        pdf_url,
        "https://doi.org/10.1063/1.5100160",
    ]
    assert meta["fulltext_links"][0]["intended_application"] == "text-mining"
    _validate_resolve_fulltext_payload(meta)


def test_crossref_creative_commons_license_is_declared_open_not_observed_open():
    meta = crossref_metadata._fulltext_meta({
        "DOI": "10.9999/declared-open",
        "license": [{"URL": "https://creativecommons.org/licenses/by/4.0/"}],
    })

    assert meta["oa_declared_status"] == "open"
    assert meta["oa_status"] == "unknown"


def test_oa_declaration_is_emitted_only_when_it_contains_evidence():
    unknown = result_metadata._meta_subset({
        "oa_declared_status": "unknown",
        "oa_license_urls": [],
    })
    licensed = result_metadata._meta_subset({
        "oa_declared_status": "licensed",
        "oa_license_urls": ["https://example.org/license"],
    })

    assert "oa_declared_status" not in unknown
    assert "oa_license_urls" not in unknown
    assert licensed["oa_declared_status"] == "licensed"
    assert licensed["oa_license_urls"] == ["https://example.org/license"]


def test_crossref_title_search_keeps_two_hard_conflicts_as_noncanonical_candidate():
    ref = {
        "title": "A Precisely Named Multimodal Research Corpus",
        "raw_entry": "Smith AB. A Precisely Named Multimodal Research Corpus. In Example Conference. 2020.",
        "year": 2020,
        "source_type": "article",
    }
    candidate = {
        "DOI": "10.9999/wrong-doi",
        "title": ["A Precisely Named Multimodal Research Corpus"],
        "author": [{"family": "Jones"}],
        "issued": {"date-parts": [[2017]]},
        "container-title": ["Different Journal"],
    }
    old_get = resolve._get
    try:
        resolve._get = lambda *args, **kwargs: _response([candidate])
        raw_result = crossref_metadata.discover(ref)
    finally:
        resolve._get = old_get
    result = decision._promote_validated_identifier(ref, raw_result, [])
    assert result["status"] == "unverified"
    assert result["metadata_conflict"] is True
    assert result["candidate_identifiers"] == {"doi": "10.9999/wrong-doi"}
    assert "doi" not in result
    assert result["metadata_match"]["hard_conflicts"] == ["author", "year"]


def test_openalex_title_search_keeps_two_hard_conflicts_as_noncanonical_candidate():
    ref = {
        "title": "A Precisely Named Multimodal Research Corpus",
        "raw_entry": "Smith AB. A Precisely Named Multimodal Research Corpus. In Example Conference. 2020.",
        "year": 2020,
        "source_type": "article",
    }
    record = {
        "id": "https://openalex.org/W-wrong",
        "doi": "https://doi.org/10.9999/wrong-doi",
        "title": "A Precisely Named Multimodal Research Corpus",
        "publication_year": 2017,
        "authorships": [{"author": {"display_name": "Alex Jones"}}],
        "primary_location": {"source": {"display_name": "Different Journal"}},
    }
    old_get = resolve._get
    try:
        resolve._get = lambda *args, **kwargs: (200, json.dumps({"results": [record]}))
        raw_result = openalex.discover(ref)
    finally:
        resolve._get = old_get
    assert raw_result["status"] == "unverified"
    assert "resolved_identifier" not in raw_result


def test_openalex_search_keeps_landing_and_selected_record_provenance_without_pdf_claim(monkeypatch):
    title = "A Carefully Named Study of Transfer Learning"
    record_id = "https://openalex.org/W1234567890"
    landing = "https://repository.example/papers/transfer-learning.pdf"
    record = {
        "id": record_id,
        "title": title,
        "publication_year": 2021,
        "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
        "open_access": {
            "oa_status": "green",
            "oa_url": "https://repository.example/oa-record.pdf",
        },
        "best_oa_location": {
            "landing_page_url": landing,
            "pdf_url": None,
            "source": {"display_name": "Example Repository"},
        },
    }
    ref = {
        "title": title,
        "raw_entry": f"Lovelace, A. (2021). {title}.",
        "year": 2021,
        "authors": [{"family": "Lovelace"}],
        "source_type": "article",
    }
    monkeypatch.setattr(
        resolve,
        "_get",
        lambda *args, **kwargs: (200, json.dumps({"results": [record]})),
    )

    result = openalex.discover(ref)

    assert result["status"] == "resolved"
    link = next(item for item in result["fulltext_links"] if item["url"] == landing)
    assert link["content_type"] == "html"
    assert link["identity_context"] == {
        "provider": "openalex",
        "provider_record_id": record_id,
        "identifiers": {"openalex_id": record_id},
        "title": title,
    }
    assert result["fulltext_exists"] == "unknown"
    assert result["oa_status"] == "green"
    oa_link = next(
        item for item in result["fulltext_links"]
        if item["url"] == "https://repository.example/oa-record.pdf"
    )
    assert oa_link["content_type"] == "link"

    from core.fetch.candidates import _finalize_specs
    from core.fetch.refdata import _metadata_link_items

    annotated = resolve._annotate_primary_fulltext_links(dict(result))
    candidates = _finalize_specs(_metadata_link_items(annotated))
    candidate = next(item for item in candidates if item["url"] == landing)
    contexts = candidate.get("identity_contexts") or [candidate.get("identity_context")]
    assert any(
        context.get("identifiers", {}).get("openalex_id") == record_id
        for context in contexts
        if isinstance(context, dict)
    )

    record["best_oa_location"]["pdf_url"] = "https://repository.example/papers/transfer-learning.pdf"
    with_pdf = openalex.discover(ref)
    assert with_pdf["fulltext_exists"] is True
    assert any(
        item["url"] == record["best_oa_location"]["pdf_url"]
        and item["content_type"] == "pdf"
        for item in with_pdf["fulltext_links"]
    )

    record["best_oa_location"]["pdf_url"] = None
    record["primary_location"] = {"pdf_url": landing}
    record["open_access"]["oa_url"] = landing
    landing_and_pdf = openalex.discover(ref)
    same_url_links = [
        item for item in landing_and_pdf["fulltext_links"] if item["url"] == landing
    ]
    assert len(same_url_links) == 1
    assert same_url_links[0]["content_type"] == "pdf"
    assert landing_and_pdf["fulltext_exists"] is True


def test_datacite_title_result_without_pdf_does_not_claim_fulltext(monkeypatch):
    doi = "10.5555/provider-links"
    title = "A Provider Link Classification Study"
    datacite_payload = {
        "data": [{
            "id": doi,
            "attributes": {
                "doi": doi,
                "titles": [{"title": title}],
                "publicationYear": 2024,
            },
        }],
    }
    monkeypatch.setattr(
        resolve,
        "_get",
        lambda *args, **kwargs: (200, json.dumps(datacite_payload)),
    )
    datacite_result = datacite.discover({
        "title": title,
        "raw_entry": f"Author. (2024). {title}.",
        "year": 2024,
    })
    assert datacite_result["fulltext_exists"] == "unknown"


def test_lens_landing_page_does_not_claim_fulltext_but_pdf_does():
    doi = "10.5555/lens-links"
    landing_only = lens._fulltext_meta(resolve, {
        "external_ids": [{"type": "doi", "value": doi}],
        "open_access": {"locations": [{
            "landing_page_urls": ["https://repository.example/landing"],
            "pdf_urls": [],
        }]},
    })
    with_pdf = lens._fulltext_meta(resolve, {
        "external_ids": [{"type": "doi", "value": doi}],
        "open_access": {"locations": [{
            "landing_page_urls": ["https://repository.example/landing"],
            "pdf_urls": ["https://repository.example/paper.pdf"],
        }]},
    })

    assert landing_only["fulltext_exists"] == "unknown"
    assert with_pdf["fulltext_exists"] is True


def test_semantic_scholar_doi_only_does_not_claim_fulltext_but_pdf_does():
    doi = "10.5555/semantic-links"
    doi_only = semantic_scholar._fulltext_meta(resolve, {
        "externalIds": {"DOI": doi},
    })
    with_pdf = semantic_scholar._fulltext_meta(resolve, {
        "externalIds": {"DOI": doi},
        "openAccessPdf": {"url": "https://repository.example/paper.pdf"},
    })

    assert doi_only["fulltext_exists"] == "unknown"
    assert with_pdf["fulltext_exists"] is True


def test_identifier_promotion_refuses_a_resolved_metadata_conflict():
    result = decision._promote_validated_identifier(
        {"year": 2020},
        {
            "status": "resolved",
            "resolution_basis": "metadata_search",
            "doi": "10.9999/wrong-doi",
            "metadata_match": {
                "author_match": False,
                "cited_first_author": "smith",
                "matched_first_author": "jones",
                "year_match": False,
                "matched_year": 2017,
                "venue_overlap": None,
            },
        },
        [],
    )
    assert result["status"] == "unverified"
    assert result["metadata_conflict"] is True
    assert "resolved_identifier" not in result


def test_identifier_promotion_refuses_arendt_shields_author_collision_before_validation(monkeypatch):
    result = {
        "status": "resolved",
        "resolution_basis": "metadata_search",
        "doi": "10.2307/442863",
        "abstract": "Wrong candidate abstract.",
        "fulltext_links": [{"url": "https://example.org/wrong.pdf"}],
        "auxiliary_fulltext_links": [{"url": "https://example.org/wrong-aux.pdf"}],
        "identifiers": {"doi": "10.2307/442863", "pmid": "999"},
        "resolved_identifier": {"type": "doi", "value": "10.2307/442863"},
        "metadata_match": {
            "score": 0.6,
            "title_overlap": 1.0,
            "author_match": False,
            "cited_first_author": "arendt",
            "matched_first_author": "shields",
            "year_match": True,
            "matched_year": 1951,
            "venue_overlap": None,
            "matched_venue": "The Western Political Quarterly",
        },
    }
    old_crossref = resolve._crossref_resolver_module
    _positive_doi_org_fixture(monkeypatch, "10.2307/442863")
    try:
        resolve._crossref_resolver_module = lambda: (_ for _ in ()).throw(
            AssertionError("Crossref validation must not run")
        )
        guarded = decision._promote_validated_identifier(
            {"ay_surname": "arendt", "year": 1951}, result, []
        )
    finally:
        resolve._crossref_resolver_module = old_crossref

    assert guarded["status"] == "unverified"
    assert guarded["existence_confidence"] == "low"
    assert guarded["metadata_conflict"] is True
    assert guarded["metadata_match"]["author_conflict"] is True
    assert guarded["metadata_match"]["year_conflict"] is False
    assert guarded["metadata_match"]["venue_conflict"] is False
    _validate_metadata_match(guarded["metadata_match"], "metadata_match")
    assert guarded["candidate_identifiers"] == {"doi": "10.2307/442863"}
    for field in (
        "abstract",
        "fulltext_links",
        "auxiliary_fulltext_links",
        "doi",
        "identifiers",
        "resolved_identifier",
    ):
        assert field not in guarded


def test_single_author_mismatch_without_reliable_ay_anchor_keeps_promotion(monkeypatch):
    result = {
        "status": "resolved",
        "resolution_basis": "metadata_search",
        "doi": "10.2307/442863",
        "metadata_match": {
            "title_overlap": 1.0,
            "author_match": False,
            "cited_first_author": "arendt",
            "matched_first_author": "shields",
            "year_match": True,
            "matched_year": 1951,
            "venue_overlap": None,
        },
    }
    old_crossref = resolve._crossref_resolver_module
    _positive_doi_org_fixture(monkeypatch, "10.2307/442863")
    try:
        resolve._crossref_resolver_module = lambda: type(
            "Crossref", (), {"resolve_doi": staticmethod(lambda _doi, **_kwargs: {"status": "resolved"})}
        )
        for ref in ({"year": 1951}, {"ay_surname": "doe", "year": 1951}):
            promoted = decision._promote_validated_identifier(ref, dict(result), [])
            assert promoted["resolved_identifier"]["value"] == "10.2307/442863"
            assert promoted["resolution_basis"] == "metadata_search"
    finally:
        resolve._crossref_resolver_module = old_crossref


def test_anchored_author_collision_tolerates_equivalent_or_non_author_names():
    cases = (
        ("Spasojevic", "Spasojevic", "Spasojević"),
        ("Zuloaga", "Zuloaga", "Z."),
        ("UNCTAD", "UNCTAD", "un trade and development"),
        ("See", "See", "Mancano"),
    )
    for anchor, cited, matched in cases:
        assert not matching.authors._anchored_metadata_author_conflict(
            {
                "author_match": False,
                "cited_first_author": cited,
                "matched_first_author": matched,
            },
            anchor,
        )
    assert not matching.authors._anchored_metadata_author_conflict(
        {
            "cited_first_author": "arendt",
            "matched_first_author": "shields",
        },
        "arendt",
    )


def test_declared_doi_basis_is_not_subject_to_anchored_metadata_guard(monkeypatch):
    result = {
        "status": "resolved",
        "resolution_basis": "doi",
        "doi": "10.2307/442863",
        "resolved_identifier": {"type": "doi", "value": "10.2307/442863"},
        "metadata_match": {
            "author_match": False,
            "cited_first_author": "arendt",
            "matched_first_author": "shields",
        },
    }
    _positive_doi_org_fixture(monkeypatch, "10.2307/442863")
    assert decision._promote_validated_identifier(
        {"ay_surname": "arendt"}, result, []
    ) is result


def test_metadata_search_without_doi_is_not_subject_to_anchored_metadata_guard():
    result = {
        "status": "resolved",
        "resolution_basis": "metadata_search",
        "metadata_match": {
            "author_match": False,
            "cited_first_author": "arendt",
            "matched_first_author": "shields",
        },
    }
    assert decision._promote_validated_identifier(
        {"ay_surname": "arendt"}, result, []
    ) is result


def test_declared_doi_is_not_subject_to_anchored_metadata_guard(monkeypatch):
    result = {
        "status": "resolved",
        "resolution_basis": "metadata_search",
        "doi": "10.2307/442863",
        "metadata_match": {
            "title_overlap": 1.0,
            "author_match": False,
            "cited_first_author": "arendt",
            "matched_first_author": "shields",
        },
    }
    old_crossref = resolve._crossref_resolver_module
    _positive_doi_org_fixture(monkeypatch, "10.2307/442863")
    try:
        resolve._crossref_resolver_module = lambda: type(
            "Crossref", (), {"resolve_doi": staticmethod(lambda _doi, **_kwargs: {"status": "resolved"})}
        )
        promoted = decision._promote_validated_identifier(
            {"doi": "10.2307/442863", "ay_surname": "arendt"}, result, []
        )
    finally:
        resolve._crossref_resolver_module = old_crossref
    assert promoted["resolved_identifier"]["value"] == "10.2307/442863"


def test_consort_ref14_hard_conflicts_keep_a_discovered_doi_noncanonical():
    ref = {
        "title": (
            "CONSORT 2010 Explanation and Elaboration: updated guidelines for "
            "reporting parallel group randomised trials"
        ),
        "raw_entry": (
            "Moher D, et al. CONSORT 2010 Explanation and Elaboration: updated "
            "guidelines for reporting parallel group randomised trials. BMJ. 2010."
        ),
        "year": 2010,
    }
    profile = matching.profiles._metadata_match_profile(
        ref,
        {
            "author": [{"family": "Green"}],
            "issued": {"date-parts": [[2014]]},
            "container-title": ["International Journal of Unrelated Clinical Methods"],
        },
        ref["title"],
    )
    result = decision._promote_validated_identifier(
        ref,
        {
            "status": "resolved",
            "resolution_basis": "metadata_search",
            "doi": "10.9999/consort-wrong",
            "metadata_match": profile,
        },
        [],
    )
    assert result["status"] == "unverified"
    assert result["candidate_identifiers"] == {"doi": "10.9999/consort-wrong"}
    assert result["metadata_match"]["metadata_conflict"] is True
    assert result["metadata_match"]["hard_conflicts"] == ["author", "year", "venue"]


def test_conference_or_online_first_year_difference_is_plausible_when_other_signals_are_strong():
    ref = {
        "title": "Strong Conference Paper Title",
        "raw_entry": "Smith AB. Strong Conference Paper Title. In Proceedings of Example Conference. 2018.",
        "year": 2018,
        "source_type": "article",
    }
    candidate = {
        "DOI": "10.9999/right-doi",
        "title": ["Strong Conference Paper Title"],
        "author": [{"family": "Smith"}],
        "published-online": {"date-parts": [[2018]]},
        "published-print": {"date-parts": [[2019]]},
        "container-title": ["Proceedings of Example Conference"],
        "type": "proceedings-article",
    }
    profile = matching.profiles._metadata_match_profile(ref, candidate, candidate["title"][0])
    assert profile["year_mismatch_plausible"] is True
    assert not profile.get("metadata_conflict")

    old_get = resolve._get
    try:
        resolve._get = lambda *args, **kwargs: _response([candidate])
        result = crossref_metadata.discover(ref)
    finally:
        resolve._get = old_get
    assert result["status"] == "resolved"
    assert result["metadata_match"]["year_mismatch_plausible"] is True


def test_exact_title_and_author_do_not_identify_a_distant_publication_year():
    title = "ImageNet classification with deep convolutional neural networks"
    ref = {
        "title": title,
        "raw_entry": (
            "A. Krizhevsky, I. Sutskever, and G. E. Hinton. " + title
            + ". In Advances in Neural Information Processing Systems, pages 1097–1105, 2012."
        ),
        "year": 2012, "source_type": "article",
    }
    candidate = {
        "DOI": "10.1145/3065386", "title": [title],
        "author": [{"family": "Krizhevsky"}, {"family": "Sutskever"}, {"family": "Hinton"}],
        "published-print": {"date-parts": [[2017]]},
        "container-title": ["Communications of the ACM"], "type": "journal-article",
    }
    old_get = resolve._get
    try:
        resolve._get = lambda *args, **kwargs: _response([candidate])
        result = crossref_metadata.discover(ref)
    finally:
        resolve._get = old_get
    assert result["status"] == "unverified"
    assert result.get("resolved_identifier") is None
    assert not result.get("doi")
    assert result["metadata_match"]["matched_year"] == 2017


def test_identifier_promotion_does_not_freeze_another_publication_year():
    from unittest.mock import Mock

    title = "A Precisely Named Conference Research Paper"
    ref = {"title": title, "raw_entry": "Smith AB. " + title + ". Example Conference. 2012.",
           "year": 2012, "source_type": "article"}
    profile = matching.profiles._metadata_match_profile(ref, {
        "author": [{"family": "Smith"}], "published-print": {"date-parts": [[2017]]},
        "container-title": ["Example Conference"],
    }, title)
    result = {"status": "resolved", "via": "openalex_search", "doi": "10.9999/later-version",
              "matched_title": title, "resolution_basis": "metadata_search", "metadata_match": profile}
    lookup = Mock(side_effect=AssertionError("A conflicting year must be withheld before DOI validation"))
    original = resolve._crossref_resolver_module
    try:
        resolve._crossref_resolver_module = lookup
        guarded = decision._promote_validated_identifier(ref, result, [])
    finally:
        resolve._crossref_resolver_module = original
    assert guarded["status"] == "unverified"
    assert guarded["candidate_identifiers"] == {"doi": "10.9999/later-version"}
    assert "doi" not in guarded
    lookup.assert_not_called()


def test_literal_doi_fallback_keeps_identity_while_a_different_doi_needs_year_corroboration():
    title = "A Precisely Named Conference Research Paper"
    ref = {"title": title, "raw_entry": "Smith AB. " + title + ". Example Conference. 2012.",
           "year": 2012, "source_type": "article", "doi": "https://doi.org/10.9999/declared-work"}
    for candidate_doi, expected in (("10.9999/declared-work", "resolved"),
                                    ("10.9999/another-work", "unverified")):
        candidate = {"DOI": candidate_doi, "title": [title],
                     "author": [{"family": "Smith"}],
                     "published-print": {"date-parts": [[2017]]},
                     "container-title": ["Example Conference"], "type": "journal-article"}
        old_get = resolve._get
        try:
            resolve._get = lambda *args, **kwargs: _response([candidate])
            result = crossref_metadata.discover(ref, identifier_fallback=True)
        finally:
            resolve._get = old_get
        assert result["status"] == expected, candidate_doi


def _ref7_shape_ref() -> dict:
    return {
        "title": (
            "Artificial intelligence-enabled electrocardiography for identification "
            "of patients with low ejection fraction: a pragmatic study"
        ),
        "raw_entry": (
            "Attia ZI, Kapa S, Lopez-Jimenez F et al (2021) Artificial "
            "intelligence-enabled electrocardiography for identification of patients "
            "with low ejection fraction: a pragmatic study. Nat Med 27(1):49–58"
        ),
        "year": 2021, "source_type": "article", "source_kind": "article_like",
        "cited_coordinates": [
            {"kind": "container", "normalized_value": "Nat Med"},
            {"kind": "volume", "normalized_value": "27"},
            {"kind": "issue", "normalized_value": "1"},
            {"kind": "article_page_range", "normalized_value": "49-58"},
        ],
    }


def _ref7_shape_record(doi: str = "10.9999/ref7") -> dict:
    return {
        "DOI": doi,
        "title": [(
            "Artificial intelligence–enabled electrocardiograms for identification "
            "of patients with low ejection fraction: a pragmatic, randomized clinical trial"
        )],
        "author": [{"family": name} for name in (
            "Yao", "Kapa", "Lopez-Jimenez", "Attia", "Friedman",
        )],
        "published-print": {"date-parts": [[2021]]},
        "container-title": ["Nature Medicine"], "volume": "27", "issue": "5", "page": "815-819",
        "type": "journal-article",
    }


def _crossref_correction_get(
    ref: dict,
    record: dict,
    doi: str,
    *,
    agency_record: dict,
    handle_record: dict | None = None,
    observed: list[tuple[str, str]] | None = None,
):
    """Fixture only the exact Crossref search and DOI authority routes under test."""
    expected_title = resolve._article_title_candidate(ref)

    def get(url, accept="application/json"):
        del accept
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parsed.path)
        if parsed.hostname == "api.crossref.org" and path == "/works":
            query = urllib.parse.parse_qs(parsed.query)
            bibliographic = query.get("query.bibliographic")
            assert len(bibliographic or []) == 1
            assert expected_title.casefold() in bibliographic[0].casefold()
            if observed is not None:
                observed.append(("crossref", bibliographic[0]))
            return _response([record])
        if parsed.hostname == "doi.org" and path == f"/doiRA/{doi}":
            if observed is not None:
                observed.append(("whichra", doi))
            assert agency_record.get("DOI") == doi
            return 200, json.dumps([agency_record])
        if parsed.hostname == "doi.org" and path == f"/api/handles/{doi}":
            if observed is not None:
                observed.append(("handle", doi))
            if handle_record is None:
                raise AssertionError(f"unexpected Handle request: {url}")
            assert handle_record.get("handle") == doi
            return 200, json.dumps(handle_record)
        raise AssertionError(f"unexpected DOI correction request: {url}")

    return get


def test_crossref_unique_same_work_correction_is_admitted_and_carries_authors(monkeypatch):
    ref, record = _ref7_shape_ref(), _ref7_shape_record()
    monkeypatch.setattr(
        resolve, "_get",
        _crossref_correction_get(
            ref, record, record["DOI"],
            agency_record={"DOI": record["DOI"], "RA": "Crossref"},
        ),
    )
    monkeypatch.setattr(resolve._rw, "is_retracted", lambda _doi: False)
    result = crossref_metadata.discover(ref)
    assert result["status"] == "resolved"
    assert result["matched_authors"] == [
        "Yao", "Kapa", "Lopez-Jimenez", "Attia", "Friedman",
    ]
    assert result["resolved_identifier"] == {
        "type": "doi", "value": "10.9999/ref7",
        "validated_via": "crossref:unique_same_work_correction",
    }

    monkeypatch.setattr(
        resolve.resolver_policy, "canonical_companion_modules",
        lambda *_args, **_kwargs: [],
    )
    completed = resolve._complete_discovery_after_optional(
        ref, result, [result], discovery_only=True,
    )
    assert completed["result"]["status"] == "resolved"
    assert completed["result"]["resolved_identifier"] == result["resolved_identifier"]


@pytest.mark.parametrize("handle_status", ["resolved", "not_found", "unresolved"])
def test_unique_same_work_correction_uses_handle_after_unknown_whichra(
    monkeypatch, handle_status,
):
    ref, record = _ref7_shape_ref(), _ref7_shape_record()
    original_doi = "10.9999/declared-wrong"
    ref["doi"] = original_doi
    monkeypatch.setattr(resolve._rw, "is_retracted", lambda _doi: False)
    alternate_doi = record["DOI"]
    handle_response = {
        "resolved": {"responseCode": 1, "handle": alternate_doi},
        "not_found": {"responseCode": 100, "handle": alternate_doi},
        "unresolved": {"responseCode": 7, "handle": alternate_doi},
    }[handle_status]
    monkeypatch.setattr(
        resolve, "_get",
        _crossref_correction_get(
            ref, record, alternate_doi,
            agency_record={"DOI": alternate_doi, "RA": "Unknown"},
            handle_record=handle_response,
        ),
    )
    candidate = crossref_metadata.discover(ref)
    assert candidate["resolved_identifier"]["value"] == alternate_doi
    assert candidate["resolved_identifier"]["validated_via"] == (
        "crossref:unique_same_work_correction"
    )

    original_refutation = {
        "status": "not_found",
        "via": "doi.org",
        "reason": "original declared DOI returned Handle not found",
        "identifiers": {"doi": original_doi},
    }
    attempts = [original_refutation]
    checked = []
    monkeypatch.setattr(
        resolve, "_get",
        _crossref_correction_get(
            ref, record, alternate_doi,
            agency_record={"DOI": alternate_doi, "RA": "Unknown"},
            handle_record=handle_response,
            observed=checked,
        ),
    )
    promoted = decision._promote_validated_identifier(ref, candidate, attempts)

    assert checked == [
        ("whichra", alternate_doi), ("handle", alternate_doi),
    ]
    assert attempts[0] is original_refutation
    agency_attempt = next(
        attempt for attempt in attempts
        if attempt.get("record_id") == resolve._doi_registration_agency_url(alternate_doi)
    )
    assert agency_attempt["status"] == "unresolved"
    assert agency_attempt["enrichment_only"] is True
    alternate_attempt = next(
        attempt for attempt in attempts
        if attempt.get("record_id") == resolve._doi_handle_url(alternate_doi)
    )
    assert alternate_attempt.get("provider_via") == "doi.org"
    assert alternate_attempt["status"] == handle_status
    assert promoted["matched_title"] == candidate["matched_title"]
    assert promoted["metadata_match"] == candidate["metadata_match"]
    if handle_status == "resolved":
        assert promoted["resolved_identifier"] == candidate["resolved_identifier"]
    else:
        assert promoted["status"] == "unverified"
        assert "resolved_identifier" not in promoted
        assert "doi" not in promoted
        assert "identifiers" not in promoted
        assert promoted["candidate_identifiers"]["doi"] == alternate_doi


@pytest.mark.parametrize("prior_method", ["doiRA", "handle"])
def test_unique_same_work_correction_retries_prior_unresolved_authority_attempt(
    monkeypatch, prior_method,
):
    ref, record = _ref7_shape_ref(), _ref7_shape_record()
    ref["doi"] = "10.9999/declared-wrong"
    monkeypatch.setattr(resolve._rw, "is_retracted", lambda _doi: False)
    alternate_doi = record["DOI"]
    monkeypatch.setattr(
        resolve, "_get",
        _crossref_correction_get(
            ref, record, alternate_doi,
            agency_record={"DOI": alternate_doi, "RA": "Crossref"},
        ),
    )
    candidate = crossref_metadata.discover(ref)
    assert candidate["resolved_identifier"]["value"] == alternate_doi
    original_refutation = {
        "status": "not_found", "via": "doi.org",
        "identifiers": {"doi": ref["doi"]},
    }
    prior_authority_attempt = {
        "status": "unresolved",
        "via": "identifier_authority:doi.org",
        "record_id": (
            resolve._doi_registration_agency_url(alternate_doi)
            if prior_method == "doiRA"
            else resolve._doi_handle_url(alternate_doi)
        ),
        "reason": f"first {prior_method} request was inconclusive",
        "identifiers": {"doi": alternate_doi},
    }
    if prior_method == "doiRA":
        prior_authority_attempt.update(enrichment_only=True, http_status=200)
    else:
        prior_authority_attempt.update(
            attempt_kind="identifier_fallback", provider_via="doi.org",
        )
    attempts = [original_refutation, prior_authority_attempt]
    checked = []
    monkeypatch.setattr(
        resolve, "_get",
        _crossref_correction_get(
            ref, record, alternate_doi,
            agency_record={"DOI": alternate_doi, "RA": "Unknown"},
            handle_record={"responseCode": 1, "handle": alternate_doi},
            observed=checked,
        ),
    )
    promoted = decision._promote_validated_identifier(ref, candidate, attempts)

    assert checked == [
        ("whichra", alternate_doi), ("handle", alternate_doi),
    ]
    assert attempts[0] is original_refutation
    assert attempts[1] is prior_authority_attempt
    assert promoted["resolved_identifier"] == candidate["resolved_identifier"]
    new_agency_attempt = next(
        attempt for attempt in attempts
        if attempt is not prior_authority_attempt
        and attempt.get("record_id") == resolve._doi_registration_agency_url(alternate_doi)
    )
    assert new_agency_attempt["status"] == "unresolved"
    assert new_agency_attempt["enrichment_only"] is True
    new_handle_attempt = next(
        attempt for attempt in attempts
        if attempt is not prior_authority_attempt
        and attempt.get("record_id") == resolve._doi_handle_url(alternate_doi)
    )
    assert new_handle_attempt["status"] == "resolved"
    assert new_handle_attempt.get("provider_via") == "doi.org"
    assert promoted["matched_title"] == candidate["matched_title"]
    assert promoted["metadata_match"] == candidate["metadata_match"]


def test_crossref_same_work_correction_rejects_missing_author_or_multiple_candidates(monkeypatch):
    ref, record = _ref7_shape_ref(), _ref7_shape_record()
    missing_author = dict(record, author=[
        {"family": "Yao"}, {"family": "Attia"}, {"family": "Kapa"},
    ])
    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: _response([missing_author]))
    assert crossref_metadata.discover(ref)["status"] == "unverified"

    second = _ref7_shape_record("10.9999/ref7-second")
    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: _response([record, second]))
    assert crossref_metadata.discover(ref)["status"] == "unverified"


def test_crossref_exceptional_gate_does_not_reject_correct_single_author_match(monkeypatch):
    ref = {
        "title": "A precise eight token article title for a single author",
        "raw_entry": "Smith, J. A precise eight token article title for a single author. 2021.",
        "year": 2021, "source_type": "article", "source_kind": "article_like",
        "cited_coordinates": [
            {"kind": "container", "normalized_value": "Journal Name"},
            {"kind": "volume", "normalized_value": "27"},
        ],
    }
    record = {
        "DOI": "10.9999/single", "title": [ref["title"]], "author": [{"family": "Smith"}],
        "published-print": {"date-parts": [[2021]]}, "container-title": ["Journal Name"],
        "volume": "27", "type": "journal-article",
    }
    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: _response([record]))
    assert crossref_metadata.discover(ref)["status"] == "resolved"


def test_final_named_author_before_parenthesized_year_is_required_for_correction():
    ref, record = _ref7_shape_ref(), _ref7_shape_record()
    ref["raw_entry"] = "Attia ZI, Kapa S, Wrongname F (2021)"
    assert "wrongname" in matching.authors._explicit_preyear_surnames(ref)
    assert not matching.profiles.is_unique_same_work_correction_candidate(
        ref, record, record["title"][0], matching.profiles._metadata_match_profile(ref, record, record["title"][0]),
    )


def test_crossref_same_work_record_preserves_updated_by_retraction(monkeypatch):
    ref, record = _ref7_shape_ref(), _ref7_shape_record()
    record["updated-by"] = [{"type": "retraction", "DOI": "10.9999/notice", "source": "publisher"}]
    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: _response([record]))
    monkeypatch.setattr(resolve._rw, "is_retracted", lambda _doi: False)
    result = crossref_metadata.discover(ref)
    assert result["retracted"] is True


def test_genuine_author_conflict_flags_moderate_title_collision():
    # A WHO report (institutional author) matched to a commentary about it, and a
    # personal-author collision: moderate overlap + contradicting first authors.
    assert matching.authors._genuine_author_conflict({
        "author_match": False, "title_overlap": 0.714,
        "cited_first_author": "organization", "matched_first_author": "jesudason"})
    assert matching.authors._genuine_author_conflict({
        "author_match": False, "title_overlap": 0.75,
        "cited_first_author": "Schlagman", "matched_first_author": "Mace"})


def test_genuine_author_conflict_ignores_parsing_noise():
    # Each of these is the SAME work (or an unusable author token); none may flag.
    keep = [
        # near-exact title -> same work; an author "mismatch" there is parse noise
        {"author_match": False, "title_overlap": 1.0,
         "cited_first_author": "bulletin", "matched_first_author": "Taylor"},
        # diacritic-only difference
        {"author_match": False, "title_overlap": 1.0,
         "cited_first_author": "Spasojevic", "matched_first_author": "Spasojević"},
        # acronym vs expansion (UNCTAD)
        {"author_match": False, "title_overlap": 1.0,
         "cited_first_author": "UNCTAD", "matched_first_author": "un trade and development"},
        # matched is only an initial of the cited surname
        {"author_match": False, "title_overlap": 1.0,
         "cited_first_author": "Zuloaga", "matched_first_author": "Z."},
        # a legal-citation stopword, not an author
        {"author_match": False, "title_overlap": 0.75,
         "cited_first_author": "See", "matched_first_author": "Mancano"},
        # authors confirmed to match
        {"author_match": True, "title_overlap": 0.6,
         "cited_first_author": "Smith", "matched_first_author": "Jones"},
    ]
    for profile in keep:
        assert not matching.authors._genuine_author_conflict(profile), profile


def _crossref_discover_with_profile(monkeypatch, ref, matched_title, profile):
    candidate = {"title": [matched_title]}
    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: _response([candidate]))
    monkeypatch.setattr(
        resolve,
        "_metadata_match_profile",
        lambda _ref, _msg, _title: dict(profile),
    )
    return crossref_metadata.discover(ref)


def test_crossref_rejects_medium_overlap_when_aggregate_score_is_below_admission_minimum(monkeypatch):
    result = _crossref_discover_with_profile(
        monkeypatch,
        {
            "title": "Citation-owned title",
            "raw_entry": "Smith. Citation-owned title. 2020.",
            "source_type": "article",
        },
        "Different candidate title",
        {"score": 0.3749, "title_overlap": 0.833, "matched_year": None},
    )

    assert result["status"] == "unverified"
    assert result["resolution_basis"] == "metadata_search"
    assert result["metadata_match"]["score"] == 0.3749
    assert result["metadata_match"]["title_overlap"] == 0.833


def test_crossref_keeps_declared_strong_overlap_and_aggregate_score_paths(monkeypatch):
    ref = {
        "title": "Citation-owned title",
        "raw_entry": "Smith. Citation-owned title. 2020.",
        "source_type": "article",
    }
    for profile in (
        {"score": 0.0, "title_overlap": 0.85, "matched_year": None},
        {"score": resolve.METADATA_VERIFY_MIN, "title_overlap": 0.5, "matched_year": None},
    ):
        result = _crossref_discover_with_profile(
            monkeypatch, ref, "Different candidate title", profile,
        )
        assert result["status"] == "resolved"


def test_crossref_accepts_only_closed_typographic_equivalence_of_citation_title(monkeypatch):
    profile = {"score": 0.3749, "title_overlap": 0.833, "matched_year": None}
    controls = (
        ("Ultralarge photonic crystals", "Ultra-large photonic crystals"),
        ("Quasiphase matching in LiNbO3", "Quasi-phase matching in LiNbO_3"),
        ("Directbonded silicon devices", "Direct-bonded silicon devices"),
    )
    for cited_title, matched_title in controls:
        result = _crossref_discover_with_profile(
            monkeypatch,
            {
                "title": cited_title,
                "raw_entry": f"Smith. {cited_title}. 2020.",
                "source_type": "article",
            },
            matched_title,
            profile,
        )
        assert result["status"] == "resolved"


def test_crossref_typographic_equivalence_requires_explicit_citation_title(monkeypatch):
    result = _crossref_discover_with_profile(
        monkeypatch,
        {"raw_entry": "Smith. Citation text without a parsed title. 2020.", "source_type": "article"},
        "Citation text without a parsed title",
        {"score": 0.3749, "title_overlap": 0.833, "matched_year": None},
    )

    assert result["status"] == "unverified"


def test_crossref_typographic_equivalence_preserves_word_boundaries(monkeypatch):
    profile = {"score": 0.3749, "title_overlap": 0.833, "matched_year": None}
    for cited_title, matched_title in (
        ("The rapist", "Therapist"),
        ("Direct, bonded silicon devices", "Directbonded silicon devices"),
    ):
        result = _crossref_discover_with_profile(
            monkeypatch,
            {
                "title": cited_title,
                "raw_entry": f"Smith. {cited_title}. 2020.",
                "source_type": "article",
            },
            matched_title,
            profile,
        )
        assert result["status"] == "unverified"


def _seer_qeios_ref(*, with_title_span: bool) -> dict:
    title = "Cancer stat facts: lung and bronchus cancer"
    raw_entry = (
        "National Cancer Institute, Surveillance, Epidemiology, and End Results "
        "Program. Cancer stat facts: lung and bronchus cancer. Accessed October 2026."
    )
    ref = {
        "title": title,
        "raw_entry": raw_entry,
        "first_author": "institute",
        "year": 2026,
        "source_type": "unknown",
    }
    if with_title_span:
        start = raw_entry.index(title)
        ref["bibliographic_parse"] = {
            "fields": {
                "title": {
                    "spans": [{
                        "start": start,
                        "end": start + len(title),
                        "raw_value": title,
                    }],
                },
            },
        }
    return ref


def _seer_qeios_record() -> dict:
    return {
        "DOI": "10.32388/5owtl5",
        "title": ["Surveillance, Epidemiology, and End Results Program"],
        "author": [{"family": "National Cancer Institute"}],
        "published-online": {"date-parts": [[2020]]},
        "container-title": ["Qeios"],
        "type": "reference-entry",
    }


def test_seer_title_span_prevents_qeios_corporate_author_match_from_resolving(monkeypatch):
    ref = _seer_qeios_ref(with_title_span=True)
    record = _seer_qeios_record()
    profile = matching.profiles._metadata_match_profile(ref, record, record["title"][0])
    assert profile["title_overlap"] == 0.0
    assert profile["author_match"] is True

    monkeypatch.setattr(resolve, "_get", lambda *args, **kwargs: _response([record]))
    result = crossref_metadata.discover(ref)
    assert result["status"] == "unverified"
    assert result["metadata_match"]["title_overlap"] == 0.0


def test_discovered_identity_requires_independent_title_match_without_span():
    ref = _seer_qeios_ref(with_title_span=False)
    record = _seer_qeios_record()
    profile = matching.profiles._metadata_match_profile(ref, record, record["title"][0])
    # This reproduces the raw-entry profile's misleading title evidence: the
    # candidate's title is present in the citation's institutional author block.
    assert profile["title_overlap"] >= 0.95
    assert profile["author_match"] is True

    result = {
        "status": "resolved",
        "resolution_basis": "metadata_search",
        "via": "crossref_metadata",
        "doi": record["DOI"],
        "matched_title": record["title"][0],
        "metadata_match": profile,
        "resolved_identifier": {
            "type": "doi",
            "value": record["DOI"],
            "validated_via": "crossref",
        },
    }
    args = {
        "status": "resolved",
        "via": "crossref_metadata",
        "reference_status_tag": None,
        "fabrication_risk": None,
        "resolution_basis": "metadata_search",
        "meta": {},
        "bibliographic_identity_status": "identified",
    }
    weak = decision._build_resolution_decision(ref, result, [], **args)
    assert weak.identity_state == decision.IdentityState.WEAKLY_CORROBORATED.value

    matching_result = {
        **result,
        "matched_title": ref["title"],
        "metadata_match": {**profile, "title_overlap": 1.0},
    }
    strong = decision._build_resolution_decision(ref, matching_result, [], **args)
    assert strong.identity_state == decision.IdentityState.RESOLVED_STRONG_DISCOVERED.value


def test_explicit_reference_url_is_not_eligible_for_article_metadata_discovery():
    ref = {
        "title": "Cancer stat facts: lung and bronchus cancer",
        "raw_entry": "National Cancer Institute. Cancer stat facts: lung and bronchus cancer.",
        "url": "https://seer.cancer.gov/statfacts/html/lungb.html",
        "source_type": "webpage",
        "source_kind": "webpage_like",
    }
    for source_type, source_kind in (
        ("webpage", "webpage_like"), ("report", "report_like"),
        ("unknown", "unknown"), ("article", "article_like"),
    ):
        cited_url_ref = {**ref, "source_type": source_type, "source_kind": source_kind}
        assert not matching.titles._article_like_resolution_candidate(cited_url_ref)
        assert not crossref_metadata.supports(cited_url_ref)
