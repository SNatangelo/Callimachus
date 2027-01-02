# tests/test_providers_europepmc.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
import unittest
from unittest import mock

from core.fetch import refdata
from core.infra.db.repository import _validate_resolve_fulltext_payload
from core.resolve import service as resolve_service
from core.resolve.providers._pubmed import coordinates as pubmed_coordinates
from core.resolve.providers import datacite
from core.resolve.providers import europepmc
from tests._bootstrap import seeded_doi_authority


def _coordinate_correction(ref):
    return pubmed_coordinates.pubmed_coordinate_correction_search(
        ref,
        citation_match=resolve_service._pubmed_citation_match,
        normalize_doi=resolve_service._normalize_doi_value,
    )


class EuropePMCProviderTests(unittest.TestCase):
    def test_resolve_doi_confirmation_is_case_insensitive(self):
        original = europepmc._resolve_module

        class ResolveStub:
            _rw = type("RetractionWatch", (), {"is_retracted": staticmethod(lambda doi: False), "is_retraction_notice": staticmethod(lambda doi: False)})()
            _normalize_doi_value = staticmethod(lambda value: str(value or "").strip())
            _title_key = staticmethod(resolve_service._title_key)

            @staticmethod
            def _get(url):
                return 200, b'''{"resultList":{"result":[{
                    "title":"Recovered work", "doi":"10.1097/brs.0000000000003325",
                    "pmid":"31770333", "pmcid":"PMC7208282", "pubYear":"2020"
                }]}}'''

        try:
            europepmc._resolve_module = lambda: ResolveStub
            result = europepmc._europepmc(
                None, "10.1097/BRS.0000000000003325", "Recovered work", 2020,
            )
        finally:
            europepmc._resolve_module = original

        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["identifiers"]["pmcid"], "PMC7208282")

    def test_coordinate_correction_retains_pubmed_identifiers(self):
        ref = {
            "raw_entry": "Doe J. CARD 2020. Nucleic Acids Res. 2020;48:D517-D525.",
            "title": "CARD 2020",
            "year": 2020,
            "ay_surname": "Doe",
            "source_type": "article",
            "source_kind": "article_like",
            "cited_coordinates": [
                {"kind": "container", "normalized_value": "Nucleic Acids Res"},
                {"kind": "volume", "normalized_value": "48"},
                {"kind": "article_page_range", "normalized_value": "D517-D525"},
            ],
        }
        candidate = {
            "status": "resolved",
            "matched_title": "CARD 2020",
            "matched_authors": ["Doe"],
            "matched_year": "2020",
            "matched_venue": "Nucleic Acids Res",
            "matched_volume": "48",
            "matched_page": "D517-D525",
            "pmid": "31665441",
            "article_ids": {
                "doi": "10.1093/nar/gkz935",
                "pmc": "PMC7145624",
            },
        }
        metadata_match = {
            "title_overlap": 1.0,
            "author_match": True,
            "year_match": True,
            "ordinal_conflict": False,
        }
        with mock.patch.object(resolve_service, "_pubmed_citation_match", return_value=candidate), \
             mock.patch.object(pubmed_coordinates, "_metadata_match_profile", return_value=metadata_match):
            result = _coordinate_correction(ref)

        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["identifiers"], {
            "doi": "10.1093/nar/gkz935",
            "pmid": "31665441",
            "pmcid": "PMC7145624",
        })
        self.assertEqual(result["resolved_identifier"], {
            "type": "doi",
            "value": "10.1093/nar/gkz935",
            "validated_via": "pubmed_citation_match",
        })
        effective = refdata._effective_fetch_ref(ref, result)
        self.assertEqual(effective["pmcid"], "PMC7145624")

    # The registry retraction check must not download the real CSV.
    @mock.patch.object(resolve_service._rw, "is_retracted", new=lambda _doi: False)
    def test_coordinate_correction_without_pmcid_projects_validated_doi(self):
        ref = {
            "title": "Recovered work",
            "doi": "10.9999/cited-wrong",
            "year": 2020,
            "ay_surname": "Doe",
            "authors": [{"family": "Doe"}],
            "source_type": "article",
            "source_kind": "article_like",
            "cited_coordinates": [
                {"kind": "container", "normalized_value": "Example Journal"},
                {"kind": "volume", "normalized_value": "12"},
                {"kind": "article_page_range", "normalized_value": "1-9"},
            ],
        }
        candidate = {
            "status": "resolved",
            "matched_title": "Recovered work",
            "matched_authors": ["Doe"],
            "matched_year": "2020",
            "matched_venue": "Example Journal",
            "matched_volume": "12",
            "matched_page": "1-9",
            "pmid": "12345678",
            "article_ids": {"doi": "10.1234/recovered.1"},
        }
        # Corroborated recovery (fcd201f7): every cited coordinate is compared
        # and matched, and the cited authors are compared with the record's.
        metadata_match = {
            "title_overlap": 1.0,
            "author_match": True,
            "year_match": True,
            "ordinal_conflict": False,
            "coordinate_comparisons": [
                {"kind": kind, "status": "match"}
                for kind in ("container", "volume", "article_page_range")
            ],
        }
        with mock.patch.object(resolve_service, "_pubmed_citation_match", return_value=candidate), \
             mock.patch.object(pubmed_coordinates, "_metadata_match_profile", return_value=metadata_match):
            correction = _coordinate_correction(ref)

        projected = resolve_service._project_recovered_content(
            {"status": "identifier_mismatch", "matched_title": "Wrong work"},
            correction, ref, [],
        )
        projected["identifier_error_recovered"] = True
        effective = refdata._effective_fetch_ref(ref, projected)
        self.assertEqual(effective["doi"], "10.1234/recovered.1")
        self.assertEqual(effective["pmid"], "12345678")
        self.assertNotIn("pmcid", effective)

    # The registry retraction check must not download the real CSV.
    @mock.patch.object(resolve_service._rw, "is_retracted", new=lambda _doi: False)
    def test_finalized_coordinate_recovery_keeps_validated_doi_outside_audit_view(self):
        ref = {
            "id": "ref-coordinate-recovery",
            "ref_number": 1,
            "raw_entry": "Doe. Recovered work. Example Journal. 2020;12:1-9.",
            "title": "Recovered work",
            "doi": "10.9999/cited-wrong",
            "year": 2020,
            "ay_surname": "Doe",
            "authors": [{"family": "Doe"}],
            "source_type": "article",
            "source_kind": "article_like",
        }
        correction = {
            "status": "resolved",
            "via": "pubmed_citation_match",
            "reason": "accepted coordinate correction",
            "matched_title": "Recovered work",
            "matched_authors": ["Doe"],
            "matched_year": "2020",
            "pmid": "12345678",
            "identifiers": {
                "doi": "10.1234/recovered.1",
                "pmid": "12345678",
            },
            "resolved_identifier": {
                "type": "doi",
                "value": "10.1234/recovered.1",
                "validated_via": "pubmed_citation_match",
            },
            "abstract": "Recovered abstract.",
            "retracted": False,
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "work_type": "article",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "title_overlap": 1.0,
                "author_match": True,
                "year_match": True,
                "ordinal_conflict": False,
            },
            "fulltext_links": [],
        }
        primary = {
            "status": "identifier_mismatch",
            "via": "doi.org",
            "reason": "DOI identifies another work",
            "matched_title": "Another work",
            "retracted": False,
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "work_type": "article",
            "fulltext_links": [],
        }
        with mock.patch.object(resolve_service, "_identifier_fallback_search", return_value=None), \
             mock.patch.object(pubmed_coordinates, "pubmed_coordinate_correction_search", return_value=correction), \
             mock.patch.object(resolve_service, "_issue_attestation_checks", return_value=[]), \
             mock.patch.object(resolve_service, "_attest_repository_record", side_effect=lambda _r, value, _a: value), \
             mock.patch.object(resolve_service, "_enrich_resolved_metadata", side_effect=lambda _r, value, _a, **_k: value), \
             mock.patch.object(resolve_service, "_get", seeded_doi_authority(
                 lambda *_a, **_k: (404, ""), {"10.1234/recovered.1"})):
            finalized = resolve_service._finalize_resolution(ref, primary, [dict(primary)])

        self.assertTrue(finalized["identifier_error_recovered"])
        self.assertEqual(finalized["resolved_identifier"]["value"], "10.1234/recovered.1")
        self.assertEqual(finalized["identifiers"]["doi"], "10.1234/recovered.1")
        self.assertNotIn(
            "identifiers", finalized["evidence_profile"]["identifier_fallback"],
        )
        self.assertNotIn("resolved_identifier", finalized["identifier_check"])
        effective = refdata._effective_fetch_ref(ref, finalized)
        self.assertEqual(effective["doi"], "10.1234/recovered.1")

    # The registry retraction check must not download the real CSV.
    @mock.patch.object(resolve_service._rw, "is_retracted", new=lambda _doi: False)
    def test_validated_doi_correction_reaches_europepmc_fulltext(self):
        cited = {
            "title": "Recovered work",
            "doi": "10.9999/cited-wrong",
            "authors": [{"family": "Doe"}],
        }
        correction = {
            "status": "resolved",
            "via": "crossref_metadata",
            "matched_title": "Recovered work",
            "matched_authors": ["Doe"],
            # Corroborated recovery (fcd201f7): bibliography compared and matched.
            "metadata_match": {
                "title_overlap": 1.0,
                "author_match": True,
                "coordinate_comparisons": [],
            },
            "resolved_identifier": {
                "type": "doi",
                "value": "10.1234/correct.123456",
                "validated_via": "crossref:unique_same_work_correction",
            },
            "identifiers": {
                "doi": "10.1234/CORRECT.123456",
                "pmid": "12345678",
                "pmcid": "PMC7654321",
            },
            "fulltext_links": [],
        }
        recovered = resolve_service._project_recovered_content(
            {"status": "not_found", "via": "doi.org"}, correction, cited, [],
        )
        recovered["identifier_error_recovered"] = True

        effective = refdata._effective_fetch_ref(cited, recovered)
        self.assertEqual(cited["doi"], "10.9999/cited-wrong")
        self.assertEqual(effective["doi"], "10.1234/correct.123456")
        self.assertEqual(effective["pmcid"], "PMC7654321")

        original = europepmc.work
        calls = []
        try:
            def fake_work(received_ref, **_kwargs):
                self.assertEqual(received_ref["doi"], "10.1234/correct.123456")
                self.assertEqual(received_ref["pmcid"], "PMC7654321")
                return {
                    "doi": "10.1234/correct.123456",
                    "pmcid": "PMC7654321",
                    "isOpenAccess": "Y",
                }

            europepmc.work = fake_work
            items = europepmc.direct_text_items(
                effective,
                get_fn=lambda url, **_kwargs: (
                    calls.append(url) or (
                        200,
                        b"<article><article-id pub-id-type='pmc'>PMC7654321</article-id>"
                        b"<body><p>Recovered full text.</p></body></article>",
                    )
                ),
                normalize_doi=lambda value: value,
            )
        finally:
            europepmc.work = original

        self.assertEqual(
            calls,
            ["https://www.ebi.ac.uk/europepmc/webservices/rest/PMC7654321/fullTextXML"],
        )
        self.assertEqual(items[0]["identity_context"]["identifiers"]["doi"], "10.1234/correct.123456")

    def test_unvalidated_or_conflicting_correction_keeps_cited_doi(self):
        cited = {"title": "Cited work", "doi": "10.9999/cited-wrong"}
        unvalidated = {
            "identifier_error_recovered": True,
            "resolved_identifier": {"type": "doi", "value": "10.1234/unvalidated"},
        }
        self.assertEqual(refdata._effective_fetch_ref(cited, unvalidated)["doi"], cited["doi"])

        conflicting = resolve_service._project_recovered_content(
            {"status": "not_found", "via": "doi.org"},
            {
                "status": "resolved",
                "resolved_identifier": {
                    "type": "doi", "value": "10.1234/correct.123456",
                    "validated_via": "crossref:unique_same_work_correction",
                },
                "identifiers": {"doi": "10.1234/a-different-work"},
            },
            cited, [],
        )
        conflicting["identifier_error_recovered"] = True
        self.assertNotIn("resolved_identifier", conflicting)
        self.assertEqual(refdata._effective_fetch_ref(cited, conflicting)["doi"], cited["doi"])

    def test_resolve_metadata_deduplicates_repeated_fulltext_url_before_persistence(self):
        pdf_url = "https://example.org/article.pdf"
        meta = europepmc._epmc_fulltext_meta({
            "isOpenAccess": "Y",
            "fullTextUrlList": {
                "fullTextUrl": [
                    {
                        "url": pdf_url,
                        "documentStyle": "pdf",
                        "availability": "Open access",
                        "site": "Europe_PMC",
                    },
                    {
                        "url": pdf_url,
                        "documentStyle": "pdf",
                        "availability": "Free",
                        "site": "DOI",
                    },
                    {
                        "url": "https://doi.org/10.1000/example",
                        "documentStyle": "doi",
                        "availability": "Open access",
                        "site": "DOI",
                    },
                ]
            },
        })

        self.assertEqual(
            [link["url"] for link in meta["fulltext_links"]],
            [pdf_url, "https://doi.org/10.1000/example"],
        )
        self.assertEqual(meta["fulltext_links"][0]["site"], "Europe_PMC")
        _validate_resolve_fulltext_payload(meta)

    def test_pmcid_is_normalized_and_invalid_ids_do_not_lookup(self):
        self.assertEqual(europepmc._normalize_pmcid("pmc123"), "PMC123")
        self.assertEqual(europepmc._normalize_pmcid("1120670"), "PMC1120670")
        self.assertEqual(
            europepmc._normalize_pmcid(
                "https://www.ncbi.nlm.nih.gov/pmc/articles/pmc123/"
            ),
            "PMC123",
        )
        self.assertEqual(
            europepmc._normalize_pmcid(
                "https://pmc.ncbi.nlm.nih.gov/articles/PMC1120670/"
            ),
            "PMC1120670",
        )
        calls = []
        result = europepmc.work(
            {"pmcid": "PMC-not-an-id"},
            get_fn=lambda url, **kwargs: calls.append(url),
            normalize_doi=lambda value: value,
        )
        self.assertIsNone(result)
        self.assertEqual(calls, [])

    def test_pmcid_query_rejects_a_different_hit(self):
        def fake_get(url, **kwargs):
            return 200, b'{"resultList":{"result":[{"pmcid":"PMC999"}]}}'

        self.assertIsNone(
            europepmc.work(
                {"pmcid": "pmc123"},
                get_fn=fake_get,
                normalize_doi=lambda value: value,
            )
        )

    def test_declared_pmid_or_doi_does_not_fall_through_to_first_hit(self):
        normalize_doi = lambda value: str(value or "").lower()
        results = [{"pmid": "2", "doi": "10.1/two"}]
        self.assertIsNone(europepmc._best_hit({"pmid": "1"}, results, normalize_doi))
        self.assertIsNone(europepmc._best_hit({"doi": "10.1/one"}, results, normalize_doi))

    def test_xml_source_carries_identity_context(self):
        original = europepmc.work
        try:
            europepmc.work = lambda ref, **kwargs: {
                "pmcid": "pmc123",
                "doi": "10.1000/example",
                "title": "Metadata title",
                "isOpenAccess": "Y",
            }

            def fake_get(url, **kwargs):
                return 200, (
                    b"<article><front><article-meta><article-id pub-id-type='pmc'>123</article-id>"
                    b"<article-id pub-id-type='doi'>10.1000/example</article-id>"
                    b"<title-group><article-title>XML title</article-title></title-group>"
                    b"</article-meta></front><body><p>Structured body text.</p></body></article>"
                )

            items = europepmc.direct_text_items(
                {"pmcid": "PMC123"},
                get_fn=fake_get,
                normalize_doi=lambda value: value,
            )
        finally:
            europepmc.work = original

        self.assertEqual(items[0]["extract_method"], "api_xml")
        self.assertEqual(items[0]["identity_context"]["identifiers"]["pmcid"], "PMC123")
        self.assertEqual(items[0]["identity_context"]["identifiers"]["doi"], "10.1000/example")
        self.assertEqual(items[0]["identity_context"]["title"], "XML title")
        self.assertIs(items[0]["identity_context"]["canonical_host"], True)

    def test_front_matter_only_xml_is_not_stored_as_full_text(self):
        meta = (
            b"<article><front><article-meta><article-id pub-id-type='pmc'>123</article-id>"
            b"<title-group><article-title>XML title</article-title></title-group>"
            b"<abstract><p>Only the abstract is held here.</p></abstract></article-meta></front>"
        )
        scanned = (
            b"<sec><p>This article is available as a scanned copy of the original print version.</p></sec>"
        )
        bodies = {
            "no body": meta + b"</article>",
            "empty body": meta + b"<body/></article>",
            "blank body": meta + b"<body>  <sec><title/></sec> </body></article>",
            "scanned copy": meta + b"<body>" + scanned + b"</body></article>",
            "real body": meta + b"<body><sec><p>Methods and results are reported in full.</p></sec></body></article>",
        }
        original = europepmc.work
        try:
            europepmc.work = lambda ref, **kwargs: {"pmcid": "PMC123", "isOpenAccess": "Y"}
            items = {
                name: europepmc.direct_text_items(
                    {"pmcid": "PMC123"},
                    get_fn=lambda url, _xml=xml, **kwargs: (200, _xml),
                    normalize_doi=lambda value: value,
                )
                for name, xml in bodies.items()
            }
        finally:
            europepmc.work = original

        for name in ("no body", "empty body", "blank body", "scanned copy"):
            self.assertEqual(items[name], [], name)
        self.assertEqual(len(items["real body"]), 1)
        self.assertIn("Methods and results", items["real body"][0]["text"])

    def test_xml_absence_and_pmc_mismatch_are_not_fabricated(self):
        original = europepmc.work
        try:
            europepmc.work = lambda ref, **kwargs: {
                "pmcid": "PMC123",
                "isOpenAccess": "Y",
            }

            absent = europepmc.direct_text_items(
                {"pmcid": "PMC123"},
                get_fn=lambda url, **kwargs: (_ for _ in ()).throw(RuntimeError("404")),
                normalize_doi=lambda value: value,
            )
            mismatch = europepmc.direct_text_items(
                {"pmcid": "PMC123"},
                get_fn=lambda url, **kwargs: (200, b"<article><article-id pub-id-type='pmc'>PMC999</article-id></article>"),
                normalize_doi=lambda value: value,
            )
        finally:
            europepmc.work = original

        self.assertEqual(absent, [])
        self.assertEqual(mismatch, [])

    def test_non_2xx_xml_responses_are_rejected_before_parsing(self):
        original = europepmc.work
        try:
            europepmc.work = lambda ref, **kwargs: {
                "pmcid": "PMC123",
                "isOpenAccess": "Y",
            }
            for status, body in (
                (404, b"<article><body><p>Not found payload</p></body></article>"),
                (403, b"<html><body>Forbidden</body></html>"),
            ):
                with self.subTest(status=status):
                    items = europepmc.direct_text_items(
                        {"pmcid": "PMC123"},
                        get_fn=lambda url, status=status, body=body, **kwargs: (status, body),
                        normalize_doi=lambda value: value,
                    )
                    self.assertEqual(items, [])
        finally:
            europepmc.work = original

    def test_pdf_extension_does_not_override_html_style_and_canonical_links_lead(self):
        original = europepmc.work
        try:
            europepmc.work = lambda ref, **kwargs: {
                "pmcid": "PMC123",
                "title": "A paper",
                "isOpenAccess": "Y",
                "fullTextUrlList": {
                    "fullTextUrl": [
                        {"url": "https://example.org/redirect.pdf", "documentStyle": "html"}
                    ]
                },
            }
            items = europepmc.candidate_items(
                {"pmcid": "PMC123"},
                get_fn=lambda *args, **kwargs: None,
                normalize_doi=lambda value: value,
                kind_from_url=lambda url: "pdf",
            )
        finally:
            europepmc.work = original

        self.assertEqual(items[0]["kind"], "pdf")
        self.assertEqual(items[1]["kind"], "landing")
        self.assertEqual(items[2]["url"], "https://example.org/redirect.pdf")
        self.assertEqual(items[2]["kind"], "landing")

    def test_resolve_result_retains_epmc_identifiers_for_fetch(self):
        original = europepmc._resolve_module

        class ResolveStub:
            _rw = type("RetractionWatch", (), {"is_retracted": staticmethod(lambda doi: False), "is_retraction_notice": staticmethod(lambda doi: False)})()
            _title_key = staticmethod(resolve_service._title_key)

            @staticmethod
            def _get(url):
                return 200, b'''{"resultList":{"result":[{
                    "title":"PNAS paper", "doi":"10.1073/pnas.1234567890",
                    "pmid":"12345678", "pmcid":"PMC7654321", "pubYear":"2024"
                }]}}'''

        try:
            europepmc._resolve_module = lambda: ResolveStub
            result = europepmc._europepmc(None, "10.1073/pnas.1234567890", "PNAS paper")
        finally:
            europepmc._resolve_module = original

        self.assertEqual(
            result["identifiers"],
            {"doi": "10.1073/pnas.1234567890", "pmid": "12345678", "pmcid": "PMC7654321"},
        )
        effective = refdata._effective_fetch_ref({"title": "PNAS paper"}, result)
        self.assertEqual(effective["doi"], "10.1073/pnas.1234567890")
        self.assertEqual(effective["pmid"], "12345678")
        self.assertEqual(effective["pmcid"], "PMC7654321")
        self.assertNotIn("resolution_basis", result)

    def test_title_only_result_is_metadata_search_and_requires_doi_validation(self):
        original = europepmc._resolve_module

        class ResolveStub:
            _rw = type("RetractionWatch", (), {"is_retracted": staticmethod(lambda doi: False), "is_retraction_notice": staticmethod(lambda doi: False)})()
            _normalize_doi_value = staticmethod(lambda value: str(value or "").lower())
            _title_match_score = staticmethod(lambda cited, matched: 1.0 if cited == matched else 0.0)
            _title_key = staticmethod(resolve_service._title_key)

            @staticmethod
            def _get(url):
                return 200, b'''{"resultList":{"result":[{
                    "title":"The cited paper", "doi":"10.1000/confirmed",
                    "pmid":"12345678", "pubYear":"2024"
                }]}}'''

        try:
            europepmc._resolve_module = lambda: ResolveStub
            result = europepmc._europepmc(None, None, "The cited paper", 2024)
        finally:
            europepmc._resolve_module = original

        self.assertEqual(result["resolution_basis"], "metadata_search")
        self.assertEqual(result["existence_confidence"], "medium")
        self.assertEqual(result["metadata_match"], {
            "title_overlap": 1.0,
            "matched_year": 2024,
        })

        crossref = resolve_service._resolver_registry()["crossref_metadata"]
        # 7579c6ba: the selected DOI needs the DOI.org authority preflight first.
        authority = seeded_doi_authority(lambda *_a, **_k: (404, ""), {"10.1000/confirmed"})
        with mock.patch.object(crossref, "resolve_doi", return_value={"status": "resolved"}), \
            mock.patch.object(resolve_service, "_get", authority), \
            mock.patch.object(resolve_service, "_doi_handle", return_value={"status": "not_found"}):
            attempts = []
            promoted = resolve_service._promote_validated_identifier(
                {"title": "The cited paper", "year": 2024}, result, attempts,
            )

        # DataCite is only asked when DOI.org names neither Crossref nor DataCite
        # as the registration agency (decision.py agency_unknown branch).
        def other_agency_authority(url, *_a, **_k):
            if str(url).startswith("https://doi.org/doiRA/"):
                return 200, json.dumps([{"DOI": "10.1000/confirmed", "RA": "mEDRA"}])
            return authority(url)

        with mock.patch.object(crossref, "resolve_doi", return_value={"status": "not_found"}), \
             mock.patch.object(resolve_service, "_get", other_agency_authority), \
             mock.patch.object(resolve_service, "_doi_handle", return_value={"status": "not_found"}), \
             mock.patch.object(datacite, "validate_doi", return_value={"status": "not_found"}) as validate_datacite:
            failed_attempts = []
            failed = resolve_service._promote_validated_identifier(
                {"title": "The cited paper", "year": 2024}, result, failed_attempts,
            )
        validate_datacite.assert_called_once_with("10.1000/confirmed")

        self.assertEqual(promoted["resolved_identifier"], {
            "type": "doi", "value": "10.1000/confirmed", "validated_via": "crossref",
        })
        self.assertEqual(promoted["resolution_basis"], "metadata_search")
        self.assertEqual(attempts[-1]["via"], "identifier_validation:crossref")
        self.assertNotIn("resolved_identifier", failed)
        self.assertEqual(
            [attempt["via"] for attempt in failed_attempts],
            [
                # 7579c6ba: DOI.org authority preflight replaces the post-Crossref handle probe.
                "identifier_authority:doi.org",
                "identifier_validation:crossref",
                "identifier_validation:datacite",
            ],
        )

    def test_title_only_mismatch_is_unverified_without_identifiers_or_links(self):
        original = europepmc._resolve_module

        class ResolveStub:
            _rw = type("RetractionWatch", (), {"is_retracted": staticmethod(lambda doi: False), "is_retraction_notice": staticmethod(lambda doi: False)})()
            _normalize_doi_value = staticmethod(lambda value: str(value or "").lower())
            _title_match_score = staticmethod(lambda cited, matched: 0.0)

            @staticmethod
            def _get(url):
                return 200, b'''{"resultList":{"result":[{
                    "title":"A different paper", "pmcid":"PMC999", "doi":"10.1000/wrong",
                    "pubYear":"2024", "isOpenAccess":"Y"
                }]}}'''

        try:
            europepmc._resolve_module = lambda: ResolveStub
            result = europepmc._europepmc(None, None, "The cited paper", 2024)
        finally:
            europepmc._resolve_module = original

        self.assertEqual(result["status"], "unverified")
        self.assertNotIn("identifiers", result)
        self.assertNotIn("fulltext_links", result)

    def test_pnas_doi_pmcid_yields_pmc_candidates_and_xml_without_publisher(self):
        resolve_result = {
            "status": "resolved",
            "identifiers": {"doi": "10.1073/pnas.1234567890", "pmcid": "PMC7654321"},
        }
        ref = refdata._effective_fetch_ref({"title": "PNAS paper"}, resolve_result)
        original = europepmc.work
        calls = []
        try:
            def fake_work(received_ref, **kwargs):
                self.assertEqual(received_ref["pmcid"], "PMC7654321")
                self.assertEqual(received_ref["doi"], "10.1073/pnas.1234567890")
                return {
                    "pmcid": "PMC7654321",
                    "pmid": "12345678",
                    "doi": "10.1073/pnas.1234567890",
                    "title": "PNAS paper",
                    "isOpenAccess": "Y",
                }

            europepmc.work = fake_work
            candidates = europepmc.candidate_items(
                ref, get_fn=lambda *args, **kwargs: self.fail("publisher lookup is not expected"),
                normalize_doi=lambda value: value, kind_from_url=lambda url: "landing",
            )
            text_items = europepmc.direct_text_items(
                ref,
                get_fn=lambda url, **kwargs: (
                    calls.append(url) or (200, b"<article><article-id pub-id-type='pmc'>PMC7654321</article-id><body><p>PNAS full text.</p></body></article>")
                ),
                normalize_doi=lambda value: value,
            )
        finally:
            europepmc.work = original

        self.assertEqual(
            [item["url"] for item in candidates[:2]],
            [
                "https://pmc.ncbi.nlm.nih.gov/articles/PMC7654321/pdf/",
                "https://pmc.ncbi.nlm.nih.gov/articles/PMC7654321/",
            ],
        )
        self.assertEqual(candidates[0]["identity_context"]["identifiers"]["pmid"], "12345678")
        self.assertIs(candidates[0]["identity_context"]["canonical_host"], True)
        self.assertEqual(calls, ["https://www.ebi.ac.uk/europepmc/webservices/rest/PMC7654321/fullTextXML"])
        self.assertEqual(text_items[0]["identity_context"]["identifiers"]["pmcid"], "PMC7654321")

    def test_title_search_prefers_richest_same_work_record(self):
        # Europe PMC can rank a bare AGRICOLA record (no DOI/PMCID/OA) ahead of the
        # open-access PMC record for the same paper; the OA record must win.
        import types
        resolve_mod = types.SimpleNamespace(_title_match_score=lambda a, b: 1.0 if a == b else 0.0)
        title = "Genomic analysis of Acinetobacter from raw meat"
        agr = {"source": "AGR", "title": title, "doi": None, "pmcid": None, "isOpenAccess": "N"}
        med = {"source": "MED", "title": title, "doi": "10.1016/j.heliyon.2024.e41487",
               "pmcid": "PMC11742621", "isOpenAccess": "Y", "inEPMC": "Y"}
        chosen = europepmc._prefer_richest_epmc_record([agr, med], title, resolve_mod)
        self.assertEqual(chosen["source"], "MED")
        self.assertEqual(europepmc._normalize_pmcid(chosen["pmcid"]), "PMC11742621")

    def test_title_search_prefers_confirmed_year_over_richer_undated_record(self):
        title = "The cited paper"
        cited = {"title": title, "pubYear": "2020"}
        undated = {"title": title, "pmcid": "PMC111", "isOpenAccess": "Y"}
        choose = europepmc._prefer_richest_epmc_record
        self.assertIs(choose([undated, cited], title, resolve_service, year=2020), cited)
        self.assertIs(choose([undated], title, resolve_service, year=2020), undated)

    def test_richest_record_never_a_different_work(self):
        # A richer record with a different title is not the cited work: never pick it.
        import types
        resolve_mod = types.SimpleNamespace(_title_match_score=lambda a, b: 1.0 if a == b else 0.0)
        title = "The cited paper"
        cited = {"source": "AGR", "title": title, "doi": None, "pmcid": None}
        richer_other = {"source": "PMC", "title": "An unrelated open-access paper",
                        "doi": "10.1/y", "pmcid": "PMC111", "isOpenAccess": "Y"}
        chosen = europepmc._prefer_richest_epmc_record([cited, richer_other], title, resolve_mod)
        self.assertEqual(chosen["title"], title)


if __name__ == "__main__":
    unittest.main()
