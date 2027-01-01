# tests/test_oa_location_providers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic, network-free tests for the OpenAlex/Unpaywall OA slices."""

import json
import os
import sqlite3
import urllib.parse
from unittest import mock

from tests._bootstrap import *  # noqa: F401,F403


class TestOALocationProviders(unittest.TestCase):
    REF = {"doi": "10.1234/example", "title": "A cited work"}

    @staticmethod
    def _kind(url):
        return "pdf" if url.endswith(".pdf") else "landing"

    @staticmethod
    def _openalex_record(doi="10.1234/example"):
        return {
            "id": "https://openalex.org/W123",
            "doi": f"https://doi.org/{doi}",
            "title": "A cited work",
            "publication_year": 2020,
            "has_fulltext": True,
            "open_access": {"oa_url": "https://repo.example/open.pdf"},
            "best_oa_location": {"pdf_url": "https://repo.example/best.pdf"},
            "primary_location": None,
            "locations": [],
        }

    def test_openalex_batch_record_reuses_exact_match_without_changing_candidates(self):
        from core.fetch.candidates import _provider_get_fn
        from core.fetch.storage.fetch_cache import FetchRunContext
        from core.resolve import providers as provider_registry
        from core.resolve.providers import openalex

        record = self._openalex_record("10.1234/EXAMPLE")
        session = openalex.new_batch_session(coalesce_delay=0)
        session.prime_many(
            [("ref-1", self.REF["doi"])],
            get_fn=lambda *_args, **_kwargs: (200, json.dumps({"results": [record]}).encode()),
            normalize_doi=lambda value: str(value or "").removeprefix("https://doi.org/"),
        )
        context = FetchRunContext()
        context.register_provider_record_lookup("openalex", session.matched_record)
        session.close()
        context.begin_fetch_phase()
        reused_get = _provider_get_fn(fetch_context=context)
        scalar_calls = []
        scalar_urls = []
        scalar_record = dict(record)

        self.assertEqual(
            openalex.work(
                self.REF,
                get_fn=reused_get,
                normalize_doi=lambda value: str(value or "").removeprefix("https://doi.org/"),
            ),
            scalar_record,
        )

        def scalar_get(url, **_kwargs):
            scalar_calls.append(True)
            scalar_urls.append(url)
            return 200, json.dumps({"results": [scalar_record]}).encode()

        class EmptyProvider:
            NAME = "empty"

            @staticmethod
            def candidate_items(**_kwargs):
                return []

        with mock.patch.object(
            provider_registry, "enabled_modules", return_value=[openalex, EmptyProvider]
        ), mock.patch.dict(
            os.environ, {"CITATION_VERIFIER_FETCH_PROVIDER_WORKERS": "2"}
        ):
            reused = provider_registry.candidate_items(
                self.REF, get_fn=reused_get,
                normalize_doi=lambda value: str(value or "").removeprefix("https://doi.org/"),
                kind_from_url=self._kind,
            )
        with mock.patch.object(
            provider_registry, "enabled_modules", return_value=[openalex, EmptyProvider]
        ), mock.patch.dict(
            os.environ, {"CITATION_VERIFIER_FETCH_PROVIDER_WORKERS": "2"}
        ):
            scalar = provider_registry.candidate_items(
                self.REF, get_fn=scalar_get,
                normalize_doi=lambda value: str(value or "").removeprefix("https://doi.org/"),
                kind_from_url=self._kind,
            )

        self.assertEqual(scalar_calls, [True])
        self.assertEqual(reused, scalar)
        self.assertEqual(reused[0]["identity_context"]["year"], 2020)
        self.assertEqual(scalar[0]["identity_context"]["year"], 2020)
        self.assertTrue({"id", "publication_year", "has_fulltext"}.issubset(
            set(openalex._BATCH_SELECT.split(","))
        ))
        self.assertIn(
            "publication_year",
            urllib.parse.parse_qs(urllib.parse.urlsplit(scalar_urls[0]).query)["select"][0],
        )

    def test_openalex_batch_lookup_rejects_mismatch_and_new_context(self):
        from core.fetch import candidates
        from core.fetch.candidates import _provider_get_fn
        from core.fetch.storage.fetch_cache import FetchRunContext
        from core.resolve.providers import openalex

        calls = []

        def scalar_get(*_args, **_kwargs):
            calls.append(True)
            return 200, json.dumps({"results": [self._openalex_record()]}).encode()

        scalar_get.provider_record_lookup = lambda _doi: self._openalex_record("10.1234/other")
        self.assertIsNotNone(openalex.work(
            self.REF, get_fn=scalar_get,
            normalize_doi=lambda value: str(value or "").removeprefix("https://doi.org/"),
        ))
        self.assertEqual(calls, [True])

        calls.clear()
        fresh_get = _provider_get_fn(fetch_context=FetchRunContext())
        with mock.patch.object(candidates, "_provider_get", side_effect=scalar_get):
            self.assertIsNotNone(openalex.work(
                self.REF, get_fn=fresh_get,
                normalize_doi=lambda value: str(value or "").removeprefix("https://doi.org/"),
            ))
        self.assertEqual(calls, [True])

    def test_openalex_batch_omitted_or_unavailable_falls_back_to_scalar(self):
        from core.fetch import candidates
        from core.fetch.candidates import _provider_get_fn
        from core.fetch.storage.fetch_cache import FetchRunContext
        from core.resolve.providers import openalex

        normalizer = lambda value: str(value or "").removeprefix("https://doi.org/")
        for payload in (b'{"results": []}', b'{"not_results": []}'):
            with self.subTest(payload=payload):
                session = openalex.new_batch_session(coalesce_delay=0)
                session.prime_many(
                    [("ref-1", self.REF["doi"])],
                    get_fn=lambda *_args, **_kwargs: (200, payload),
                    normalize_doi=normalizer,
                )
                context = FetchRunContext()
                context.register_provider_record_lookup("openalex", session.matched_record)
                calls = []

                def scalar_get(*_args, **_kwargs):
                    calls.append(True)
                    return 200, json.dumps({"results": [self._openalex_record()]}).encode()

                with mock.patch.object(candidates, "_provider_get", side_effect=scalar_get):
                    self.assertIsNotNone(openalex.work(
                        self.REF, get_fn=_provider_get_fn(fetch_context=context),
                        normalize_doi=normalizer,
                    ))
                self.assertEqual(calls, [True])

    def _assert_candidate_freezes_with_discovery_provenance(self, item):
        """Provider discovery metadata must survive outside identity context."""
        from core.infra.db.fetch_candidates import freeze_stage, read_candidate
        from core.infra.db.schema import SCHEMA_SQL

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT INTO operational_references(ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,created_at) VALUES('r1',1,'raw_parse','r1',NULL,NULL,'t')"
        )
        candidate = {**item, "queue_index": 0, "batch_index": 0}
        [candidate_id] = freeze_stage(
            conn, "r1", "published", {"doi": self.REF["doi"]}, [candidate]
        )
        self.assertEqual(read_candidate(conn, candidate_id), candidate)

        malformed = dict(candidate)
        malformed["identity_context"] = {
            **candidate["identity_context"], "location_source": "must_not_be_identity"
        }
        with self.assertRaises(ValueError):
            freeze_stage(conn, "r1", "published", {"doi": "10.1234/other"}, [malformed])

    def test_openalex_enumerates_locations_pdf_first_and_retains_context(self):
        from core.resolve.providers import openalex

        hit = {
            "id": "https://openalex.org/W1",
            "doi": "https://doi.org/10.1234/example",
            "title": "A cited work",
            "publication_year": 2020,
            "best_oa_location": {
                "pdf_url": "https://repo.example/blocked.pdf",
                "landing_page_url": "https://repo.example/blocked",
                "version": "publishedVersion",
            },
            "primary_location": {
                "pdf_url": "https://publisher.example/paper.pdf",
                "landing_page_url": "https://publisher.example/paper",
                "version": "publishedVersion",
            },
            "locations": [
                {"pdf_url": "https://repo.example/secondary.pdf", "version": "submittedVersion"},
                {"pdf_url": "https://repo.example/secondary.pdf"},
                {"landing_page_url": "https://repo.example/secondary"},
            ],
        }
        original = openalex.work
        try:
            openalex.work = lambda ref, **kwargs: hit
            items = openalex.candidate_items(
                self.REF, get_fn=lambda *a, **k: None,
                normalize_doi=lambda value: value.removeprefix("https://doi.org/"), kind_from_url=self._kind,
                email=None, environ={}
            )
        finally:
            openalex.work = original

        self.assertEqual([item["url"] for item in items], [
            "https://repo.example/blocked.pdf",
            "https://publisher.example/paper.pdf",
            "https://repo.example/secondary.pdf",
            "https://repo.example/blocked",
        ])
        self.assertEqual(items[2]["content_version"], "preprint")
        self.assertNotIn("fallback_stage", items[0])
        self.assertEqual(items[2]["fallback_stage"], "oa_alternate")
        self.assertEqual(items[0]["identity_context"]["provider_record_id"], hit["id"])
        self.assertEqual(items[0]["identity_context"]["identifiers"]["doi"], "10.1234/example")
        self.assertNotIn("location_source", items[0]["identity_context"])
        self.assertEqual(items[0]["discovery_reason"], "OpenAlex location source: best_oa_location")
        self.assertEqual(items[0]["provenance"], ["openalex"])
        self._assert_candidate_freezes_with_discovery_provenance(items[0])

    def test_openalex_is_bounded_and_empty_locations_are_safe(self):
        from core.resolve.providers import openalex

        locations = [{"pdf_url": f"https://repo.example/{i}.pdf"} for i in range(20)]
        original = openalex.work
        try:
            openalex.work = lambda ref, **kwargs: {"locations": locations}
            items = openalex.candidate_items(
                self.REF, get_fn=lambda *a, **k: None,
                normalize_doi=lambda value: value, kind_from_url=self._kind,
            )
        finally:
            openalex.work = original
        self.assertEqual(len(items), openalex.MAX_CANDIDATE_ITEMS)

    def test_openalex_open_access_oa_url_is_primary_and_survives_cap(self):
        """Regression for a8379e0: open_access.oa_url must be the FIRST
        candidate (as before the commit), not appended last where the
        MAX_CANDIDATE_ITEMS cap can discard it entirely."""
        from core.resolve.providers import openalex

        locations = [{"pdf_url": f"https://repo.example/{i}.pdf"} for i in range(20)]
        hit = {
            "id": "https://openalex.org/W1",
            "open_access": {"oa_url": "https://oa.example/best.pdf"},
            "locations": locations,
        }
        original = openalex.work
        try:
            openalex.work = lambda ref, **kwargs: hit
            items = openalex.candidate_items(
                self.REF, get_fn=lambda *a, **k: None,
                normalize_doi=lambda value: value, kind_from_url=self._kind,
            )
        finally:
            openalex.work = original

        self.assertEqual(len(items), openalex.MAX_CANDIDATE_ITEMS)
        self.assertEqual(items[0]["url"], "https://oa.example/best.pdf")
        self.assertNotIn("fallback_stage", items[0])
        self.assertNotIn("location_source", items[0]["identity_context"])
        self.assertEqual(items[0]["discovery_reason"], "OpenAlex location source: open_access")

    def test_openalex_official_arxiv_location_carries_url_derived_identifier(self):
        from core.resolve.providers import openalex

        original = openalex.work
        try:
            openalex.work = lambda ref, **kwargs: {
                "doi": "https://doi.org/10.1126/science.aay2645",
                "locations": [{"pdf_url": "https://arxiv.org/pdf/1903.03918"}],
            }
            items = openalex.candidate_items(
                self.REF, get_fn=lambda *a, **k: None,
                normalize_doi=lambda value: value.removeprefix("https://doi.org/"),
                kind_from_url=self._kind,
            )
        finally:
            openalex.work = original

        self.assertEqual(items[0]["identity_context"]["identifiers"], {
            "doi": "10.1126/science.aay2645", "arxiv_id": "1903.03918",
        })
        self.assertIsNone(openalex._official_arxiv_id(
            "https://arxiv.org.example/pdf/1903.03918"
        ))
        self.assertIsNone(openalex._official_arxiv_id(
            "ftp://arxiv.org/pdf/1903.03918"
        ))

    def test_unpaywall_enumerates_best_and_all_locations_deterministically(self):
        from core.resolve.providers import unpaywall

        best = {"url_for_pdf": "https://repo.example/best.pdf", "url": "https://repo.example/best", "version": "acceptedVersion"}
        all_locations = [
            best,
            {"url_for_pdf": "https://repo.example/secondary.pdf", "version": "publishedVersion"},
            {"url": "https://repo.example/secondary"},
            {"url_for_pdf": "https://repo.example/best.pdf"},
        ]
        calls = []
        def get_fn(*args, **kwargs):
            calls.append(args[0])
            return 200, __import__("json").dumps({
                "best_oa_location": best, "oa_locations": all_locations,
            }).encode()

        items = unpaywall.candidate_items(
            self.REF, email="reader@example.org", normalize_doi=lambda value: value,
            kind_from_url=self._kind, get_fn=get_fn,
        )

        self.assertEqual([item["url"] for item in items], [
            "https://repo.example/best.pdf",
            "https://repo.example/secondary.pdf",
            "https://repo.example/best",
            "https://repo.example/secondary",
        ])
        self.assertEqual(items[0]["content_version"], "accepted_manuscript")
        self.assertEqual(items[0]["identity_context"]["identifiers"]["doi"], self.REF["doi"])
        self.assertNotIn("location_source", items[0]["identity_context"])
        self.assertEqual(items[0]["discovery_reason"], "Unpaywall location source: best_oa_location")
        # The best location contributes a single primary candidate (its PDF).
        self.assertNotIn("fallback_stage", items[0])
        self.assertEqual(items[1]["fallback_stage"], "oa_alternate")
        # Because the best location has both a PDF and a landing page, its
        # landing is demoted to an alternate rather than paid for twice.
        self.assertEqual(items[2]["fallback_stage"], "oa_alternate")
        self.assertEqual(items[2]["discovery_reason"], "Unpaywall location source: best_oa_location")
        self.assertEqual(items[3]["fallback_stage"], "oa_alternate")
        self.assertEqual(len(calls), 1)
        self._assert_candidate_freezes_with_discovery_provenance(items[0])

    def test_unpaywall_best_location_pdf_only_contributes_single_primary_candidate(self):
        """Regression for a8379e0: when the best location has both a PDF and a
        landing page, only the PDF stays in the primary (stage-1) queue."""
        from core.resolve.providers import unpaywall

        best = {"url_for_pdf": "https://repo.example/best.pdf", "url": "https://repo.example/best-landing"}

        def get_fn(*args, **kwargs):
            return 200, __import__("json").dumps({
                "best_oa_location": best, "oa_locations": [],
            }).encode()

        items = unpaywall.candidate_items(
            self.REF, email="reader@example.org", normalize_doi=lambda value: value,
            kind_from_url=self._kind, get_fn=get_fn,
        )

        primary = [item for item in items if not item.get("fallback_stage")]
        alternates = [item for item in items if item.get("fallback_stage") == "oa_alternate"]
        self.assertEqual([item["url"] for item in primary], ["https://repo.example/best.pdf"])
        self.assertEqual([item["url"] for item in alternates], ["https://repo.example/best-landing"])

    def test_unpaywall_best_location_landing_only_is_still_primary(self):
        """When the best location has no PDF, its landing page remains the
        single primary candidate (pre-a8379e0 behaviour)."""
        from core.resolve.providers import unpaywall

        best = {"url": "https://repo.example/best-landing"}

        def get_fn(*args, **kwargs):
            return 200, __import__("json").dumps({
                "best_oa_location": best, "oa_locations": [],
            }).encode()

        items = unpaywall.candidate_items(
            self.REF, email="reader@example.org", normalize_doi=lambda value: value,
            kind_from_url=self._kind, get_fn=get_fn,
        )

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://repo.example/best-landing")
        self.assertNotIn("fallback_stage", items[0])

    def test_unpaywall_missing_email_does_not_call_network(self):
        from core.resolve.providers import unpaywall

        def fail(*args, **kwargs):
            raise AssertionError("network should not be called")

        self.assertEqual(unpaywall.candidate_items(
            self.REF, email=None, normalize_doi=lambda value: value,
            kind_from_url=self._kind, get_fn=fail,
        ), [])

    def test_unpaywall_global_pdf_priority_keeps_late_pdf_under_cap(self):
        from core.resolve.providers import unpaywall

        best = {"url": "https://repo.example/best-landing"}
        locations = [
            {"url": f"https://repo.example/early-{index}"}
            for index in range(9)
        ] + [{"url_for_pdf": "https://repo.example/late.pdf"}]
        payload = {"best_oa_location": best, "oa_locations": locations}

        def get_fn(*args, **kwargs):
            return 200, __import__("json").dumps(payload).encode()

        items = unpaywall.candidate_items(
            self.REF, email="reader@example.org", normalize_doi=lambda value: value,
            kind_from_url=self._kind, get_fn=get_fn,
        )

        self.assertEqual(len(items), unpaywall.MAX_CANDIDATE_ITEMS)
        self.assertEqual(items[0]["url"], "https://repo.example/late.pdf")
