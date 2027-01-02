# tests/test_providers_institutional.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Institutional / grey-literature report resolver (core/resolve/providers/institutional.py).

A last-resort resolver for citations whose author is an organisation (WHO, FDA,
EMA, a national agency): such reports are not in the scholarly indexes and often
carry no link. It recovers the primary document by web search, but only when the
result is authoritative *by domain class*, institution-coherent (a token from the
citation's own organisational author recurs), and title-coherent. Nothing about
any specific institution is hardcoded. Recovered content is capped so it can
never green a claim. These tests are fully offline.
"""

import types
import unittest
import tempfile
import sqlite3
from unittest import mock

from tests._bootstrap import *  # noqa: F401,F403
from core.resolve.providers import institutional as I
from core.infra.db.repository import RunRepository
from core.resolve import transport_telemetry


def _html(*items):
    """A search-result list from (url, title) pairs."""
    return [{"url": u, "title": t} for u, t in items]


def _get(results):
    """A search seam that answers with ``results`` (the router's contract)."""
    def search(query, max_results=6):
        return results, {
            "outcome": "answered", "selected_backend": "tavily",
            "attempts": [{"backend": "tavily", "outcome": "answered",
                          "transport_outcome": "response", "http_status": 200}],
        }
    return search


def _refused(query, max_results=6):
    """A search seam where no backend answered (no key, rejected key, outage)."""
    return None, {"outcome": "no_answer", "selected_backend": None, "attempts": []}


WHO = {
    "raw_entry": "World Health Organization. WHO bacterial priority pathogens list, 2024. Geneva: WHO; 2024.",
    "title": "WHO bacterial priority pathogens list",
    "year": 2024,
}

UNCTAD_2021 = {
    "raw_entry": "UNCTAD, World Investment Report 2021: Investment in Sustainable Recovery (United Nations, 2021) 129-130.",
    "title": "World Investment Report 2021: Investment in Sustainable Recovery",
    "year": 2021,
}


class InstitutionalDetectionTests(unittest.TestCase):
    def test_organisational_author_is_detected(self):
        self.assertTrue(I.is_institutional_report(WHO))
        self.assertTrue(I.is_institutional_report({
            "raw_entry": "EMA. Assessment report: Comirnaty. Amsterdam; 2021.",
            "title": "Assessment report: Comirnaty", "year": 2021}))
        self.assertTrue(I.is_institutional_report({
            "raw_entry": "Food and Drug Administration. Guidance for industry: bioanalytical method validation. 2018.",
            "title": "Guidance for industry: bioanalytical method validation", "year": 2018}))

    def test_personal_authors_are_not_institutional(self):
        # Vancouver initials ("Smith JM") must not be read as an org acronym, even
        # when the title happens to contain an organisational word.
        self.assertFalse(I.is_institutional_report({
            "raw_entry": "Smith JM, Jones KL. The Institute report on climate resilience. Nature. 2020.",
            "title": "The Institute report on climate resilience", "year": 2020}))
        self.assertFalse(I.is_institutional_report({
            "raw_entry": "Devlin J, Chang M-W, Lee K, Toutanova K. BERT: pre-training of deep transformers. 2019.",
            "title": "BERT: pre-training of deep transformers", "year": 2019}))

    def test_organisational_keywords_match_whole_words(self):
        self.assertFalse(I.is_institutional_report({
            "raw_entry": "Explanations. A report on climate resilience. 2020.",
            "title": "A report on climate resilience", "year": 2020}))
        self.assertTrue(I.is_institutional_report({
            "raw_entry": "United Nations (UN). A report on climate resilience. 2020.",
            "title": "A report on climate resilience", "year": 2020}))
        self.assertFalse(I.is_institutional_report({
            "raw_entry": "Networks. A report on climate resilience. 2020.",
            "title": "A report on climate resilience", "year": 2020}))

    def test_identity_tokens_include_acronym_and_significant_words(self):
        tokens = I._identity_tokens(WHO, I._config())
        self.assertIn("who", tokens)
        self.assertIn("health", tokens)
        self.assertNotIn("whow", tokens)  # the parenthetical acronym must not pollute the derived one

    def test_url_reference_is_not_supported(self):
        self.assertFalse(I.supports(dict(WHO, url="https://who.int/x")))


class InstitutionalAuthorityTests(unittest.TestCase):
    def test_authoritative_by_tld_and_igo_pattern(self):
        cfg = I._config()
        self.assertTrue(I._is_authoritative("https://www.who.int/x", cfg))       # .int TLD
        self.assertTrue(I._is_authoritative("https://www.fda.gov/x", cfg))       # .gov TLD
        self.assertTrue(I._is_authoritative("https://assets.publishing.service.gov.uk/x", cfg))  # gov.uk label
        self.assertTrue(I._is_authoritative("https://commission.europa.eu/x", cfg))  # IGO pattern
        self.assertFalse(I._is_authoritative("https://blog.example.com/x", cfg))
        self.assertFalse(I._is_authoritative("https://www.thelancet.com/x", cfg))

    def test_config_drives_authority_not_hardcoding(self):
        # Authority is data: a domain absent from config is not authoritative until added.
        cfg = dict(I._config())
        cfg["authoritative_domain_patterns"] = list(cfg["authoritative_domain_patterns"])
        self.assertFalse(I._is_authoritative("https://www.example-agency.test/x",
                                             {"authoritative_tlds": [], "authoritative_domain_patterns": []}))
        self.assertTrue(I._is_authoritative("https://www.example-agency.test/x",
                                            {"authoritative_tlds": [], "authoritative_domain_patterns": ["example-agency.test"]}))


class InstitutionalDiscriminatorTests(unittest.TestCase):
    def test_recovers_authoritative_coherent_report(self):
        body = _html(
            ("https://www.thelancet.com/commentary", "A commentary on the WHO list"),
            ("https://www.who.int/publications/i/item/9789240093461",
             "WHO bacterial priority pathogens list, 2024"),
        )
        out = I.discover(WHO, search_fn=_get(body))
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["resolution_basis"], "institutional_web")
        self.assertEqual(out["identity_basis"], "web_search")
        self.assertEqual(out["existence_confidence"], "medium")  # never "high"
        self.assertEqual(out["fulltext_links"][0]["url"],
                         "https://www.who.int/publications/i/item/9789240093461")

    def test_host_coherent_result_beats_a_mirror_on_another_authoritative_domain(self):
        body = _html(
            ("https://www.cdc.gov/mirror", "WHO bacterial priority pathogens list mirror"),
            ("https://www.who.int/item/x", "WHO bacterial priority pathogens list 2024"),
        )
        out = I.discover(WHO, search_fn=_get(body))
        self.assertEqual(out["fulltext_links"][0]["url"], "https://www.who.int/item/x")

    def test_title_only_match_on_an_unlisted_government_host_is_rejected(self):
        # Any .gov/.edu page naming the cited body in its title used to resolve
        # the reference: cdc.gov is not the WHO. The reference stays unresolved
        # and is still chased by Fetch, not silently dropped.
        from core.app.phases.fetch_needs import _fetchable_need_items
        body = _html(("https://www.cdc.gov/x", "WHO bacterial priority pathogens list 2024"))
        out = I.discover(WHO, search_fn=_get(body))
        self.assertEqual(out["status"], "unverified")
        self.assertNotIn("fulltext_links", out)
        need = [{"ref_id": "ref#1"}]
        self.assertEqual(_fetchable_need_items(need, {"ref#1": out}), need)

    def test_title_only_match_on_a_listed_shared_domain_is_admitted(self):
        body = _html(("https://ec.europa.eu/x", "WHO bacterial priority pathogens list 2024"))
        self.assertEqual(I.discover(WHO, search_fn=_get(body))["status"], "resolved")

    def test_non_authoritative_host_is_rejected(self):
        body = _html(("https://blog.example.com/who", "WHO bacterial priority pathogens list"))
        self.assertEqual(I.discover(WHO, search_fn=_get(body))["status"], "unverified")

    def test_authoritative_but_incoherent_result_is_rejected(self):
        # A random .gov page that neither hosts nor names the cited institution.
        body = _html(("https://www.energy.gov/report", "Annual energy outlook"))
        self.assertEqual(I.discover(WHO, search_fn=_get(body))["status"], "unverified")

    def test_no_results_is_unverified_not_fabricated(self):
        out = I.discover(WHO, search_fn=_get([]))
        self.assertEqual(out["status"], "unverified")
        self.assertNotIn("fulltext_links", out)

    def test_unavailable_search_is_unresolved_not_a_missing_report(self):
        # No backend answering (no key configured, rejected key, outage) says
        # nothing about whether the report exists, so it must stay retryable
        # rather than become "no web results".
        out = I.discover(WHO, search_fn=_refused)
        self.assertEqual(out["status"], "unresolved")
        self.assertNotIn("fulltext_links", out)

    def test_search_failure_is_unresolved(self):
        def boom(query, max_results=6):
            raise OSError("connection reset")
        self.assertEqual(I.discover(WHO, search_fn=boom)["status"], "unresolved")

    def test_default_search_without_any_key_is_unresolved(self):
        # The production path goes through the router: with neither Tavily nor
        # Mojeek configured it must report unavailable, never an empty answer.
        with mock.patch.dict("os.environ", {"TAVILY_API_KEY": "", "MOJEEK_API_KEY": ""}):
            with mock.patch("core.search.transport._request",
                            side_effect=AssertionError("no request without a key")):
                out = I.discover(WHO)
        self.assertEqual(out["status"], "unresolved")
        self.assertIn("no Tavily or Mojeek key", out["reason"])

    def test_title_coherence_survives_institution_suffix(self):
        # Result titles routinely append the institution ("- European Commission");
        # directional containment must still accept the same report.
        ec = {"raw_entry": "European Commission. A European Green Deal. Brussels; 2019.",
              "title": "A European Green Deal", "year": 2019}
        body = _html(("https://commission.europa.eu/green-deal",
                      "The European Green Deal (2019) - European Commission"))
        self.assertEqual(I.discover(ec, search_fn=_get(body))["status"], "resolved")

    def test_generic_institutional_index_without_cited_year_is_rejected(self):
        body = _html((
            "https://media.un.org/avlibrary/en/asset/unctad-report",
            "UNCTAD / WORLD INVESTMENT REPORT | UN Audiovisual Library",
        ))
        out = I.discover(UNCTAD_2021, search_fn=_get(body))
        self.assertEqual(out["status"], "unverified")

    def test_wrong_report_year_is_rejected(self):
        body = _html((
            "https://media.un.org/avlibrary/en/asset/world-investment-report-2020",
            "UNCTAD World Investment Report 2020: Investment in Sustainable Recovery",
        ))
        out = I.discover(UNCTAD_2021, search_fn=_get(body))
        self.assertEqual(out["status"], "unverified")

    def test_exact_report_and_year_are_admitted(self):
        body = _html((
            "https://media.un.org/avlibrary/en/asset/world-investment-report-2021",
            "UNCTAD World Investment Report 2021: Investment in Sustainable Recovery",
        ))
        out = I.discover(UNCTAD_2021, search_fn=_get(body))
        self.assertEqual(out["status"], "resolved")

    def test_same_year_generic_and_related_titles_are_rejected(self):
        for title in (
            "UNCTAD / WORLD INVESTMENT REPORT 2021 | UN Audiovisual Library",
            "UNCTAD World Investment Report 2021: Emerging Investment Trends",
        ):
            with self.subTest(title=title):
                body = _html((
                    "https://media.un.org/avlibrary/en/asset/world-investment-report-2021",
                    title,
                ))
                out = I.discover(UNCTAD_2021, search_fn=_get(body))
                self.assertEqual(out["status"], "unverified")

    def test_provider_url_path_can_confirm_cited_year(self):
        body = _html((
            "https://media.un.org/avlibrary/en/asset/2021/world-investment-report",
            "UNCTAD World Investment Report: Investment in Sustainable Recovery",
        ))
        out = I.discover(UNCTAD_2021, search_fn=_get(body))
        self.assertEqual(out["status"], "resolved")

    def test_result_title_year_conflict_is_rejected_even_if_url_matches(self):
        body = _html((
            "https://media.un.org/avlibrary/en/asset/2021/world-investment-report",
            "UNCTAD World Investment Report 2020: Investment in Sustainable Recovery",
        ))
        out = I.discover(UNCTAD_2021, search_fn=_get(body))
        self.assertEqual(out["status"], "unverified")

    def test_query_parameter_year_is_not_provider_year_evidence(self):
        body = _html((
            "https://media.un.org/avlibrary/en/asset/world-investment-report?tracking=2021",
            "UNCTAD World Investment Report: Investment in Sustainable Recovery",
        ))
        out = I.discover(UNCTAD_2021, search_fn=_get(body))
        self.assertEqual(out["status"], "unverified")

    def test_embedded_year_like_document_ids_are_not_year_evidence(self):
        cases = (
            (
                "https://media.un.org/publications/en/item/i2021en",
                "UNCTAD World Investment Report: Investment in Sustainable Recovery",
            ),
            (
                "https://media.un.org/publications/en/item/world-investment-report",
                "UNCTAD World Investment Report ABC2021XYZ: Investment in Sustainable Recovery",
            ),
        )
        for url, title in cases:
            with self.subTest(url=url, title=title):
                out = I.discover(UNCTAD_2021, search_fn=_get(_html((url, title))))
                self.assertEqual(out["status"], "unverified")

    def test_raw_citation_year_is_used_when_parsed_year_is_missing(self):
        ref = {key: value for key, value in UNCTAD_2021.items() if key != "year"}
        body = _html((
            "https://media.un.org/avlibrary/en/asset/unctad-report",
            "UNCTAD / WORLD INVESTMENT REPORT | UN Audiovisual Library",
        ))
        out = I.discover(ref, search_fn=_get(body))
        self.assertEqual(out["status"], "unverified")

    def test_embedded_raw_identifier_is_not_used_as_missing_citation_year(self):
        ref = {
            "raw_entry": "UNCTAD. World Investment Report: Investment in Sustainable Recovery. Document ABC2021XYZ.",
            "title": "World Investment Report: Investment in Sustainable Recovery",
        }
        body = _html((
            "https://media.un.org/avlibrary/en/asset/world-investment-report",
            "UNCTAD / World Investment Report: Investment in Sustainable Recovery",
        ))
        out = I.discover(ref, search_fn=_get(body))
        self.assertEqual(out["status"], "resolved")

    def test_parsed_publication_year_precedes_historical_title_dates(self):
        ref = {
            "raw_entry": "World Health Organization. Economic Trends in Global Markets 1990-2020. Report published 2021.",
            "title": "Economic Trends in Global Markets 1990-2020",
            "year": 2021,
        }
        body = _html((
            "https://www.who.int/reports/2021/economic-trends-global-markets-1990-2020",
            "Economic Trends in Global Markets 1990-2020",
        ))
        out = I.discover(ref, search_fn=_get(body))
        self.assertEqual(out["status"], "resolved")

    def test_numeric_title_mismatch_is_rejected_despite_matching_publication_year(self):
        ref = {
            "raw_entry": "World Health Organization. Economic Trends in Global Markets 2010. Report published 2021.",
            "title": "Economic Trends in Global Markets 2010",
            "year": 2021,
        }
        body = _html((
            "https://www.who.int/reports/2021/economic-trends-global-markets-2009",
            "Economic Trends in Global Markets 2009",
        ))
        out = I.discover(ref, search_fn=_get(body))
        self.assertEqual(out["status"], "unverified")

    def test_conflicting_citation_dates_remain_ambiguous(self):
        ref = dict(UNCTAD_2021)
        ref["raw_entry"] = ref["raw_entry"].replace("(United Nations, 2021)", "(United Nations, 2020)")
        ref.pop("year")
        body = _html((
            "https://media.un.org/avlibrary/en/asset/world-investment-report-2021",
            "UNCTAD World Investment Report 2021: Investment in Sustainable Recovery",
        ))
        out = I.discover(ref, search_fn=_get(body))
        self.assertEqual(out["status"], "unverified")

    def test_missing_citation_year_requires_complete_title_evidence(self):
        ref = {
            "raw_entry": "UNCTAD. World Investment Report: Investment in Sustainable Recovery.",
            "title": "World Investment Report: Investment in Sustainable Recovery",
        }
        generic = _html((
            "https://media.un.org/avlibrary/en/asset/world-investment-report",
            "UNCTAD / World Investment Report Investment Index | UN Audiovisual Library",
        ))
        self.assertEqual(I.discover(ref, search_fn=_get(generic))["status"], "unverified")

        exact = _html((
            "https://media.un.org/avlibrary/en/asset/world-investment-report",
            "UNCTAD / World Investment Report: Investment in Sustainable Recovery",
        ))
        self.assertEqual(I.discover(ref, search_fn=_get(exact))["status"], "resolved")

    def test_persists_backend_and_actual_candidates_without_changing_selection(self):
        with tempfile.TemporaryDirectory() as run:
            repo = RunRepository.create(
                run, run_id="institutional-provenance", input_path="input.pdf",
                input_sha256="a" * 64, accuracy="standard", style=None,
                model_id=None, http_profile="default", challenge_mode="off",
                fixture_fingerprint="fixture",
            )
            try:
                with repo._write_transaction():
                    repo._conn.execute(
                        "INSERT INTO reference_entries (ref_id, ref_number, raw_entry) VALUES(?,?,?)",
                        ("ref-1", 1, "ref-1"),
                    )
                    repo._conn.execute(
                        "INSERT INTO operational_references (ref_id, ref_number, provenance_kind, parse_ref_id, note_id, answer_id, created_at) VALUES(?,?,?,?,?,?,?)",
                        ("ref-1", 1, "raw_parse", "ref-1", None, None, "2026-01-01T00:00:00+00:00"),
                    )
                selected = _html(
                    ("https://blog.example.com/who", "WHO bacterial priority pathogens list"),
                    ("https://www.who.int/item/x", "WHO bacterial priority pathogens list 2024"),
                )
                rejected = _html(("https://blog.example.com/who", "WHO bacterial priority pathogens list"))
                with transport_telemetry.bind_run(run, ref_id="ref-1"):
                    self.assertEqual(I.discover(WHO, search_fn=_get(selected))["status"], "resolved")
                    self.assertEqual(I.discover(WHO, search_fn=_get(rejected))["status"], "unverified")
                records = repo.list_institutional_search_provenance()
                self.assertEqual(len(records), 2)
                self.assertTrue(all(len(item["query_sha256"]) == 64 for item in records))
                self.assertTrue(all("query" not in item for item in records))
                self.assertEqual(records[0]["selected_backend"], "tavily")
                self.assertEqual(records[0]["candidates"], [
                    {"title": "WHO bacterial priority pathogens list", "url": "https://blog.example.com/who"},
                    {"title": "WHO bacterial priority pathogens list 2024", "url": "https://www.who.int/item/x"},
                ])
                self.assertEqual(records[1]["outcome"], "answered")
                self.assertEqual(records[1]["candidates"], [
                    {"title": "WHO bacterial priority pathogens list", "url": "https://blog.example.com/who"},
                ])
                self.assertTrue(all(item["attempts"] == [{
                    "backend": "tavily", "outcome": "answered",
                    "transport_outcome": "response", "http_status": 200,
                }] for item in records))
                with mock.patch.object(
                    RunRepository, "append_institutional_search_provenance",
                    side_effect=sqlite3.OperationalError("write failed"),
                ):
                    with transport_telemetry.bind_run(run, ref_id="ref-1"):
                        self.assertEqual(I.discover(WHO, search_fn=_get(selected))["status"], "resolved")
                self.assertEqual(
                    repo.list_resolve_transport_failures()[-1]["stage"],
                    "search_provenance",
                )
                with self.assertRaises(ValueError):
                    repo.append_institutional_search_provenance({
                        "search_id": "invalid-network-status",
                        "ref_id": "ref-1",
                        "query_sha256": "b" * 64,
                        "outcome": "refused",
                        "selected_backend": None,
                        "attempts": [{
                            "backend": "tavily", "outcome": "refused",
                            "transport_outcome": "network_error", "http_status": 200,
                        }],
                        "candidates": [],
                    })
            finally:
                repo.close()


class InstitutionalSearchRunDirTests(unittest.TestCase):
    """Reviewer S-04: keyed searches must see the run so credential use is recorded."""

    def test_search_router_receives_the_bound_run_dir(self):
        from core.search import router as search_router

        seen = []

        def fake(query, *, max_results=6, run_dir=None):
            seen.append(run_dir)
            return [], {"outcome": "answered", "selected_backend": None, "attempts": []}

        with tempfile.TemporaryDirectory() as run:
            repo = RunRepository.create(
                run, run_id="institutional-run-dir", input_path="input.pdf",
                input_sha256="a" * 64, accuracy="standard", style=None,
                model_id=None, http_profile="default", challenge_mode="off",
                fixture_fingerprint="fixture",
            )
            repo.close()
            with mock.patch.object(search_router, "search_with_provenance", fake):
                with transport_telemetry.bind_run(run, ref_id="ref-1"):
                    I._search_with_provenance("a report title", {"max_results": 3})
                I._search_with_provenance("a report title", {"max_results": 3})
        self.assertEqual(seen, [run, None])


class InstitutionalHonestyTests(unittest.TestCase):
    """A web-recovered institutional report can never be a fully-green claim."""

    def test_identity_basis_marks_web_search(self):
        import core.fetch.storage.fetch_store as fs
        self.assertTrue(fs._web_search_identity({"identity_basis": "web_search"}))
        # resolution_basis persists to the DB and back; the cap must hold on it too,
        # since identity_basis is an in-memory-only hint.
        self.assertTrue(fs._web_search_identity({"resolution_basis": "institutional_web"}))
        self.assertFalse(fs._web_search_identity({"identity_basis": "doi"}))
        self.assertFalse(fs._web_search_identity({"resolution_basis": "metadata_search"}))
        self.assertFalse(fs._web_search_identity({}))


if __name__ == "__main__":
    unittest.main()
