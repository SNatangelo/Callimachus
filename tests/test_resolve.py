#!/usr/bin/env python3
# tests/test_resolve.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolve and book-catalog lookup tests."""
from tests._bootstrap import *  # noqa: F401,F403
from pathlib import Path

from unittest import mock
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from core.fetch import refdata
from core.fetch.transport import host_limiter
from core.resolve.providers import datacite
from tests._parse_fixtures import stored_references


@pytest.fixture(autouse=True)
def _offline_retraction_watch(monkeypatch):
    # Resolver unit tests supply provider evidence; CSV acquisition is tested
    # separately and must not depend on a pre-existing machine cache here.
    monkeypatch.setattr(resolve._rw, "load", lambda *_args, **_kwargs: set())


def test_neurips_proceedings_tail_matches_case_normalized_author_surname():
    from core.resolve.providers import neurips

    ref = {
        "title": "Attention is all you need",
        "year": 2017,
        "raw_entry": (
            "Vaswani A. Attention is all you need. In Advances in Neural "
            "Information Processing Systems, pages 5998-6008. 2017."
        ),
    }

    assert neurips._entry_matches(
        ref,
        "Attention Is All You Need",
        "Ashish Vaswani, Noam Shazeer",
        record_year=2017,
    )


class TestAclSingleFlight(unittest.TestCase):
    def setUp(self):
        self.acl = resolve._resolver_registry()["acl_search"]
        self._tree = self.acl._ACL_XML_TREE_CACHE
        self._records = dict(self.acl._ACL_ANTHOLOGY_CACHE)
        self.acl._ACL_XML_TREE_CACHE = None
        self.acl._ACL_ANTHOLOGY_CACHE = {}

    def tearDown(self):
        self.acl._ACL_XML_TREE_CACHE = self._tree
        self.acl._ACL_ANTHOLOGY_CACHE = self._records

    @staticmethod
    def _parallel(workers, call):
        start = threading.Barrier(workers)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(lambda: (start.wait(), call())[1]) for _ in range(workers)]
            return [future.result(timeout=5) for future in futures]

    @staticmethod
    def _gate_get(workers, result):
        condition = threading.Condition()
        calls = []

        def get(*_args, **_kwargs):
            with condition:
                calls.append(True)
                if len(calls) >= workers:
                    condition.notify_all()
                else:
                    condition.wait(timeout=0.1)
            return 200, result

        return get, calls

    def test_concurrent_tree_load_single_flights(self):
        body = json.dumps({"tree": [{"path": "data/xml/P17.xml"}]}).encode()
        get, calls = self._gate_get(6, body)
        paths = self._parallel(6, lambda: self.acl._acl_xml_paths(SimpleNamespace(_get=get)))

        self.assertEqual(len(calls), 1)
        self.assertTrue(all(result is paths[0] for result in paths))
        self.assertEqual(paths[0], ("data/xml/P17.xml",))

    def test_concurrent_same_xml_path_single_flights(self):
        body = b"<collection><paper><title>Paper</title><url>P17-1</url></paper></collection>"
        get, calls = self._gate_get(6, body)
        records = self._parallel(
            6,
            lambda: self.acl._acl_collection_records(
                SimpleNamespace(_get=get), "data/xml/P17.xml"
            ),
        )

        self.assertEqual(len(calls), 1)
        self.assertTrue(all(result is records[0] for result in records))
        self.assertIn("P17-1", records[0])

    def test_distinct_xml_paths_remain_parallel(self):
        calls_lock = threading.Lock()
        both_started = threading.Event()
        release = threading.Event()
        calls = []

        def get(url, **_kwargs):
            with calls_lock:
                calls.append(url)
                if len(calls) == 2:
                    both_started.set()
            release.wait(timeout=1)
            paper_id = "P17-1" if url.endswith("P17.xml") else "P18-1"
            return 200, (
                f"<collection><paper><title>Paper</title><url>{paper_id}</url></paper></collection>"
            ).encode()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(
                self.acl._acl_collection_records,
                SimpleNamespace(_get=get), "data/xml/P17.xml",
            )
            second = pool.submit(
                self.acl._acl_collection_records,
                SimpleNamespace(_get=get), "data/xml/P18.xml",
            )
            self.assertTrue(both_started.wait(timeout=0.3))
            release.set()
            self.assertIn("P17-1", first.result(timeout=5))
            self.assertIn("P18-1", second.result(timeout=5))
        self.assertEqual(len(calls), 2)

    def test_failed_leader_wakes_followers_without_caching_and_later_retries(self):
        condition = threading.Condition()
        calls = []

        def failing_get(*_args, **_kwargs):
            with condition:
                calls.append(True)
                if len(calls) >= 6:
                    condition.notify_all()
                else:
                    condition.wait(timeout=0.1)
            raise ValueError("malformed")

        start = threading.Barrier(6)
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(
                lambda: (start.wait(), self.acl._acl_collection_records(
                    SimpleNamespace(_get=failing_get), "data/xml/P17.xml"
                ))[1]
            ) for _ in range(6)]
            errors = [future.exception(timeout=5) for future in futures]

        self.assertEqual(len(calls), 1)
        self.assertTrue(all(isinstance(error, ValueError) for error in errors))
        self.assertNotIn("data/xml/P17.xml", self.acl._ACL_ANTHOLOGY_CACHE)
        records = self.acl._acl_collection_records(
            SimpleNamespace(_get=lambda *_args, **_kwargs: (
                200, b"<collection><paper><title>Paper</title><url>P17-1</url></paper></collection>"
            )),
            "data/xml/P17.xml",
        )
        self.assertIn("P17-1", records)

class TestResolve(unittest.TestCase):
    REF = {"id": "ref-x", "ref_number": 1, "doi": "10.1000/x",
           "pmid": None, "title": None, "url": None,
           "raw_entry": "Smith AB. Treatment effects. J Clin Med. 2018."}

    @staticmethod
    def _http_error(code, retry_after=None):
        hdrs = {"Retry-After": str(retry_after)} if retry_after is not None else {}
        return urllib.error.HTTPError("http://x", code, "err", hdrs, io.BytesIO(b""))

    @staticmethod
    def _ok(payload):
        body = json.dumps(payload)
        return lambda url, accept="application/json": (200, body)

    @staticmethod
    def _metadata_search_ok(crossref_payload):
        """Return provider-shaped empty results outside the Crossref candidate."""
        def get(url, accept="application/json"):
            if "api.openalex.org" in url:
                payload = {"results": []}
            elif "europepmc" in url:
                payload = {"resultList": {"result": []}}
            else:
                payload = crossref_payload
            return 200, json.dumps(payload)
        return get

    def _acl_module(self):
        return resolve._resolver_registry()["acl_search"]

    def setUp(self):
        self._saved_user_agent = os.environ.get("CITATION_VERIFIER_USER_AGENT")
        self._saved_semantic_key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
        self._saved_lens_key = os.environ.get("LENS_API_KEY")
        self._saved_get = resolve._get
        acl_module = self._acl_module()
        self._saved_acl_supports = acl_module.supports
        self._saved_acl_discover = acl_module.discover
        self._saved_acl_tree = acl_module._ACL_XML_TREE_CACHE
        self._saved_acl_cache = dict(acl_module._ACL_ANTHOLOGY_CACHE)
        os.environ.pop("SEMANTIC_SCHOLAR_API_KEY", None)
        os.environ.pop("LENS_API_KEY", None)

    def tearDown(self):
        resolve._get = self._saved_get
        acl_module = self._acl_module()
        acl_module.supports = self._saved_acl_supports
        acl_module.discover = self._saved_acl_discover
        acl_module._ACL_XML_TREE_CACHE = self._saved_acl_tree
        acl_module._ACL_ANTHOLOGY_CACHE = self._saved_acl_cache
        if self._saved_user_agent is None:
            os.environ.pop("CITATION_VERIFIER_USER_AGENT", None)
        else:
            os.environ["CITATION_VERIFIER_USER_AGENT"] = self._saved_user_agent
        if self._saved_semantic_key is None:
            os.environ.pop("SEMANTIC_SCHOLAR_API_KEY", None)
        else:
            os.environ["SEMANTIC_SCHOLAR_API_KEY"] = self._saved_semantic_key
        if self._saved_lens_key is None:
            os.environ.pop("LENS_API_KEY", None)
        else:
            os.environ["LENS_API_KEY"] = self._saved_lens_key
        resolve.set_contact(None)

    def test_declared_doi_whichra_precedes_retraction_watch_and_skips_crossref_on_negative(self):
        calls = []

        def load_retraction_watch(_mailto=""):
            calls.append("retraction_watch")
            return set()

        def get(url, accept="application/json"):
            del accept
            calls.append(url)
            if "doi.org/doiRA/" in url:
                return 200, json.dumps([{
                    "DOI": self.REF["doi"],
                    "status": "DOI does not exist",
                }])
            if "api.crossref.org/works/" in url:
                raise AssertionError("a DOI.org-negative declared DOI must skip exact Crossref lookup")
            raise AssertionError(f"unexpected Resolve request: {url}")

        saved_load = resolve._rw.load
        resolve._rw.load = load_retraction_watch
        resolve._get = get
        try:
            state = resolve._discover_resolution(dict(self.REF))
        finally:
            resolve._rw.load = saved_load

        self.assertIn("doi.org/doiRA/10.1000/x", calls[0])
        self.assertEqual(calls[1], "retraction_watch")
        self.assertEqual(state["result"]["status"], "not_found")
        self.assertEqual(state["result"]["via"], "doi.org")
        self.assertTrue(any(
            attempt.get("via") == "doi.org" and attempt.get("status") == "not_found"
            for attempt in state["attempts"]
        ))

    def test_doi_whichra_precedes_crossref_but_needs_bibliographic_metadata(self):
        calls = []
        payload = {"message": {
            "DOI": "10.48550/arXiv.2305.03589",
            "title": ["Treatment effects on clinical outcomes"],
            "author": [{"family": "Smith", "given": "A"}],
            "issued": {"date-parts": [[2018]]},
            "type": "journal-article",
        }}

        def get(url, accept="application/json"):
            calls.append(url)
            if "doi.org/doiRA/" in url:
                return 200, json.dumps([{"DOI": "10.48550/arXiv.2305.03589", "RA": "Crossref"}])
            if "api.crossref.org/works/10.48550/arXiv.2305.03589" in url:
                return 200, json.dumps(payload)
            if url.startswith("https://www.ebi.ac.uk/europepmc/webservices/rest/search?"):
                raise urllib.error.URLError("offline fixture: Europe PMC unreachable")
            raise AssertionError(url)

        resolve._get = get
        ref = dict(self.REF, doi="10.48550/arXiv.2305.03589",
                   title="Treatment effects on clinical outcomes", year=2018)
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref")
        self.assertIn("doi.org/doiRA/", calls[0])
        self.assertIn("api.crossref.org/works/", calls[1])

    def test_handle_response_without_bibliography_is_not_same_work_evidence(self):
        def get(url, accept="application/json"):
            if "doi.org/api/handles" in url:
                return 200, json.dumps({"responseCode": 200, "handle": self.REF["doi"]})
            raise AssertionError(url)

        resolve._get = get
        r = resolve._doi_handle(self.REF["doi"])
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "doi.org")
        self.assertIsNone(r.get("matched_title"))
        self.assertNotIn("resolved_identifier", r)

    def test_inconclusive_handle_precedes_crossref_metadata_without_doi_promotion(self):
        calls = []
        crossref_record = {"message": {
            "DOI": "10.1000/x",
            "title": ["Treatment effects"],
            "author": [{"family": "Smith", "given": "A"}],
            "issued": {"date-parts": [[2018]]},
            "type": "journal-article",
        }}

        def get(url, accept="application/json"):
            calls.append(url)
            if "api.crossref.org" in url:
                return 200, json.dumps(crossref_record)
            if "doi.org/api/handles" in url:
                return 200, json.dumps({"responseCode": 2})
            if url.startswith("https://www.ebi.ac.uk/europepmc/webservices/rest/search?"):
                raise urllib.error.URLError("offline fixture: Europe PMC unreachable")
            raise AssertionError(url)

        resolve._get = get
        saved_load = resolve._rw.load
        resolve._rw.load = lambda *_args: set()
        try:
            r = resolve.resolve(self.REF)
        finally:
            resolve._rw.load = saved_load
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref")
        self.assertNotIn("resolved_identifier", r)
        self.assertTrue(any(
            attempt.get("via") == "doi.org"
            and attempt.get("status") == "unresolved"
            for attempt in r["attempts"]
        ))
        handle_index = next(
            index for index, url in enumerate(calls)
            if "doi.org/api/handles/" in url
        )
        crossref_index = next(
            index for index, url in enumerate(calls)
            if "api.crossref.org/works/" in url
        )
        self.assertLess(handle_index, crossref_index)

    def test_429_is_rate_limited_not_fabrication(self):
        calls = {"n": 0}

        def get_429(url, accept="application/json"):
            calls["n"] += 1
            raise self._http_error(429, retry_after=0)

        resolve._get = get_429
        r = resolve.resolve(self.REF)
        self.assertEqual(r["status"], "unresolved")    # NEVER not_found
        self.assertIn("rate_limited", r["reason"])
        self.assertGreaterEqual(calls["n"], 2)         # made a polite retry

    def test_no_identifier_is_unverified_not_fabrication(self):
        # An entry with no DOI/PMID/URL is NEVER fabrication: it is "unverified".
        ref = {"id": "ref-b", "ref_number": 9, "doi": None, "pmid": None,
               "title": None, "url": None, "raw_entry": "Smith M. Medical handbook. Publisher, 2010."}
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "unverified")
        self.assertNotEqual(r["status"], "not_found")

    def test_article_without_doi_can_resolve_by_metadata_search(self):
        ref = {"id": "ref-m", "ref_number": 8, "doi": None, "pmid": None,
               "title": None, "url": None, "source_type": "article",
               "raw_entry": "Smith AB. Treatment effects on clinical outcomes. J Clin Med. 2018."}
        resolve._get = self._ok({"message": {"items": [{
            "title": ["Treatment effects on clinical outcomes"],
            "abstract": "An abstract.",
            "type": "journal-article",
        }]}})
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref_metadata")
        self.assertEqual(r["resolution_basis"], "metadata_search")

    def test_first_author_key_prefers_surname_when_entry_starts_surname_initials(self):
        self.assertEqual(resolve._first_author_key("Marcus MP, Santorini B, Marcinkiewicz MA."), "marcus")

    def test_first_author_key_closes_surname_initials_at_parenthesized_year(self):
        entries = (
            (
                "Rennie D (1995) Reporting randomized controlled trials. "
                "An experiment and a call for responses from readers. "
                "JAMA 273: 1054–1055.",
                "rennie",
            ),
            (
                "Morgan D S (2001b) A generic title with an author-date suffix. "
                "Journal 12: 34–35.",
                "morgan",
            ),
        )
        for entry, expected in entries:
            with self.subTest(entry=entry):
                self.assertEqual(resolve._first_author_key(entry), expected)

        self.assertIsNone(
            resolve._first_author_key(
                "A review mentions Smith J (1995) in a sentence and continues."
            )
        )

    def test_first_author_key_uses_surname_for_natural_order_names(self):
        self.assertEqual(
            resolve._first_author_key(
                "Sepp Hochreiter, Yoshua Bengio, Paolo Frasconi, and Jürgen Schmidhuber."
            ),
            "hochreiter",
        )
        self.assertEqual(
            resolve._first_author_key(
                "Zhongqiang Huang and Mary Harper. Self-training PCFG grammars with latent annotations across languages."
            ),
            "huang",
        )
        self.assertEqual(
            resolve._first_author_key(
                "Muhua Zhu, Yue Zhang, Wenliang Chen, Min Zhang, and Jingbo Zhu."
            ),
            "zhu",
        )
        self.assertEqual(
            resolve._first_author_key(
                "Mitchell P. Marcus, Beatrice Santorini, and Mary Ann Marcinkiewicz."
            ),
            "marcus",
        )

    def test_acl_search_resolves_old_style_acl_url_from_official_xml(self):
        acl_module = self._acl_module()
        acl_module._ACL_XML_TREE_CACHE = None
        acl_module._ACL_ANTHOLOGY_CACHE = {}
        ref = {
            "id": "ref-acl-old",
            "ref_number": 25,
            "year": 1993,
            "url": "https://aclanthology.org/J93-2004/",
            "raw_entry": (
                "Marcus MP, Santorini B, Marcinkiewicz MA. "
                "Building a Large Annotated Corpus of English: The Penn Treebank. "
                "Computational Linguistics. 1993."
            ),
        }
        tree = {"tree": [{"path": "data/xml/J93.xml"}]}
        xml = """<?xml version='1.0' encoding='UTF-8'?>
<collection id="J93">
  <volume id="2" type="journal">
    <meta>
      <booktitle>Computational Linguistics, Volume 19, Number 2, June 1993</booktitle>
      <year>1993</year>
      <journal-volume>19</journal-volume>
      <journal-issue>2</journal-issue>
    </meta>
    <paper id="4">
      <title>Building a Large Annotated Corpus of English: The Penn Treebank</title>
      <author><first>Mitchell P.</first><last>Marcus</last></author>
      <author><first>Beatrice</first><last>Santorini</last></author>
      <author><first>Mary Ann</first><last>Marcinkiewicz</last></author>
      <pages>313-330</pages>
      <url>J93-2004</url>
    </paper>
  </volume>
</collection>"""

        def get(url, accept="application/json"):
            if "api.github.com/repos/acl-org/acl-anthology/git/trees/master" in url:
                return 200, json.dumps(tree)
            if "raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/J93.xml" in url:
                return 200, xml
            raise AssertionError(url)

        resolve._get = get
        out = acl_module.discover(ref)
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "acl_search")
        self.assertEqual(out["matched_title"], "Building a Large Annotated Corpus of English: The Penn Treebank")
        self.assertIsNone(out["abstract"])
        self.assertIs(out["fulltext_exists"], True)
        self.assertEqual(out["oa_status"], "open")
        self.assertEqual(out["resolution_basis"], "acl_id")
        self.assertEqual(out["resolved_identifier"]["type"], "acl_id")
        self.assertEqual(out["resolved_identifier"]["value"], "J93-2004")
        self.assertTrue(
            any(link.get("url") == "https://aclanthology.org/J93-2004.pdf" for link in out["fulltext_links"])
        )

    def test_resolve_prefers_acl_direct_url(self):
        acl_module = self._acl_module()
        acl_module._ACL_XML_TREE_CACHE = None
        acl_module._ACL_ANTHOLOGY_CACHE = {}
        ref = {
            "id": "ref-acl-direct",
            "ref_number": 25,
            "year": 1993,
            "url": "https://aclanthology.org/J93-2004/",
            "raw_entry": (
                "Marcus MP, Santorini B, Marcinkiewicz MA. "
                "Building a Large Annotated Corpus of English: The Penn Treebank. "
                "Computational Linguistics. 1993."
            ),
        }
        tree = {"tree": [{"path": "data/xml/J93.xml"}]}
        xml = """<?xml version='1.0' encoding='UTF-8'?>
<collection id="J93">
  <volume id="2" type="journal">
    <meta>
      <booktitle>Computational Linguistics, Volume 19, Number 2, June 1993</booktitle>
      <year>1993</year>
      <journal-volume>19</journal-volume>
      <journal-issue>2</journal-issue>
    </meta>
    <paper id="4">
      <title>Building a Large Annotated Corpus of English: The Penn Treebank</title>
      <author><first>Mitchell P.</first><last>Marcus</last></author>
      <author><first>Beatrice</first><last>Santorini</last></author>
      <author><first>Mary Ann</first><last>Marcinkiewicz</last></author>
      <pages>313-330</pages>
      <url>J93-2004</url>
    </paper>
  </volume>
</collection>"""

        def get(url, accept="application/json"):
            if "api.github.com/repos/acl-org/acl-anthology/git/trees/master" in url:
                return 200, json.dumps(tree)
            if "raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/J93.xml" in url:
                return 200, xml
            if url.startswith("https://www.ebi.ac.uk/europepmc/webservices/rest/search?"):
                raise urllib.error.URLError("offline fixture: Europe PMC unreachable")
            raise AssertionError(url)

        resolve._get = get
        out = resolve.resolve(ref)
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "acl_search")
        self.assertEqual(out["matched_title"], "Building a Large Annotated Corpus of English: The Penn Treebank")

    def test_acl_search_resolves_title_match_from_year_scoped_xml(self):
        acl_module = self._acl_module()
        acl_module._ACL_XML_TREE_CACHE = None
        acl_module._ACL_ANTHOLOGY_CACHE = {}
        ref = {
            "id": "ref-acl-title",
            "ref_number": 1,
            "year": 2017,
            "title": "Attention Is All You Need",
            "raw_entry": (
                "Vaswani A, Shazeer N, Parmar N, Uszkoreit J, Jones L, Gomez AN, "
                "Kaiser L, Polosukhin I. Attention Is All You Need. ACL. 2017."
            ),
        }
        tree = {"tree": [{"path": "data/xml/P17.xml"}]}
        xml = """<?xml version='1.0' encoding='UTF-8'?>
<collection id="P17">
  <paper id="1045">
    <title>Attention Is All You Need</title>
    <author><first>Ashish</first><last>Vaswani</last></author>
    <author><first>Noam</first><last>Shazeer</last></author>
    <author><first>Niki</first><last>Parmar</last></author>
    <pages>599-608</pages>
    <url>P17-1045</url>
    <doi>10.18653/v1/P17-1045</doi>
    <abstract>Transformer abstract.</abstract>
  </paper>
</collection>"""

        def get(url, accept="application/json"):
            if "api.github.com/repos/acl-org/acl-anthology/git/trees/master" in url:
                return 200, json.dumps(tree)
            if "raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/P17.xml" in url:
                return 200, xml
            raise AssertionError(url)

        resolve._get = get
        out = acl_module.discover(ref)
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "acl_search")
        self.assertEqual(out["matched_title"], "Attention Is All You Need")
        self.assertEqual(out["doi"], "10.18653/v1/P17-1045")
        self.assertEqual(out["abstract"], "Transformer abstract.")
        self.assertTrue(
            any(link.get("url") == "https://aclanthology.org/P17-1045.pdf" for link in out["fulltext_links"])
        )

    def test_crossref_resolution_without_abstract_is_enriched_from_europepmc(self):
        ref = {
            "id": "ref-epmc-enrich",
            "ref_number": 8,
            "doi": "10.1000/x",
            "pmid": "12345",
            "title": "Treatment effects",
            "url": None,
            "source_type": "article",
            "raw_entry": "Smith AB. Treatment effects. J Clin Med. 2018. doi:10.1000/x",
        }

        def get(url, accept="application/json"):
            if "api.crossref.org" in url:
                return 200, json.dumps({"message": {
                    "title": ["Treatment effects"],
                    "type": "journal-article",
                }})
            if "europepmc" in url:
                return 200, json.dumps({
                    "resultList": {"result": [{
                        "title": "Treatment effects",
                        "pmcid": "PMC1",
                        "pmid": "12345",
                        "doi": "10.1000/x",
                        "abstractText": "Europe PMC abstract.",
                        "isOpenAccess": "Y",
                        "fullTextUrlList": {"fullTextUrl": [
                            {"url": "https://europepmc.org/articles/PMC1/pdf", "availability": "Open access", "documentStyle": "pdf"}
                        ]},
                    }]}
                })
            raise AssertionError(url)

        resolve._get = get
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref")
        self.assertEqual(r["abstract"], "Europe PMC abstract.")
        self.assertEqual(r["oa_status"], "open")
        self.assertEqual(r["identifiers"]["pmcid"], "PMC1")
        self.assertFalse(
            any("https://europepmc.org/articles/PMC1/pdf" == (link.get("url") or "")
                for link in r["fulltext_links"])
        )
        self.assertTrue(
            any("https://europepmc.org/articles/PMC1/pdf" == (link.get("url") or "")
                for link in r.get("auxiliary_fulltext_links", []))
        )
        self.assertTrue(any(a.get("via") == "europepmc" and a.get("enrichment_only") for a in r["attempts"]))

    def test_effective_fetch_ref_ignores_conflicting_resolved_attempt_identifiers(self):
        effective = refdata._effective_fetch_ref(
            {"title": "Selected work"},
            {
                "status": "resolved",
                "identifiers": {"doi": "10.1000/selected", "pmcid": "PMC111"},
                "attempts": [{
                    "status": "resolved", "via": "other_provider",
                    "identifiers": {"doi": "10.1000/conflict", "pmcid": "PMC999"},
                }],
            },
        )
        self.assertEqual(effective["doi"], "10.1000/selected")
        self.assertEqual(effective["pmcid"], "PMC111")

    def test_primary_europepmc_resolution_serializes_verified_identifiers(self):
        ref = {
            "id": "ref-epmc-primary", "ref_number": 10, "doi": None,
            "pmid": "777", "title": "Europe PMC primary", "url": None,
            "source_type": "article", "raw_entry": "Europe PMC primary.",
        }

        def get(url, accept="application/json"):
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": [{
                    "title": "Europe PMC primary", "pmid": "777",
                    "pmcid": "PMC777", "doi": "10.1000/epmc-primary",
                    "isOpenAccess": "Y",
                }]}})
            raise AssertionError(url)

        resolve._get = get
        result = resolve.resolve(ref)
        self.assertEqual(result["via"], "europepmc")
        self.assertEqual(
            result["identifiers"],
            {"doi": "10.1000/epmc-primary", "pmid": "777", "pmcid": "PMC777"},
        )

    def test_ref10_exact_title_year_epmc_title_match_propagates_pmcid(self):
        ref = {
            "id": "ref10", "ref_number": 10, "doi": None,
            "pmid": None, "title": "Exact title for ref ten", "year": 2024,
            "url": None, "source_type": "article", "ay_surname": "doe",
            "raw_entry": "Doe J. Exact title for ref ten. 2024.",
        }

        def get(url, accept="application/json"):
            if url.startswith("https://doi.org/api/handles/"):
                return 200, json.dumps({"responseCode": 1, "handle": "10.1000/ref10"})
            if url.startswith("https://doi.org/doiRA/"):
                return 200, json.dumps([{"DOI": "10.1000/ref10", "RA": "Crossref"}])
            if "api.crossref.org" in url:
                return 200, json.dumps({"message": {
                    "title": [ref["title"]], "DOI": "10.1000/ref10",
                    "type": "journal-article", "author": [{"family": "Doe"}],
                    "published-print": {"date-parts": [[2024]]},
                }})
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": [{
                    "title": ref["title"], "pubYear": "2024", "pmcid": "PMC1010",
                    "doi": "10.1000/ref10", "isOpenAccess": "Y",
                    "authorString": "Doe J",
                    "fullTextUrlList": {"fullTextUrl": [{
                        "url": "https://europepmc.org/articles/PMC1010/pdf",
                        "availability": "Open access", "documentStyle": "pdf",
                    }]},
                }]}})
            raise AssertionError(url)

        resolve._get = get
        result = resolve.resolve(ref)
        self.assertEqual(result["via"], "europepmc")
        self.assertEqual(result["identifiers"]["pmcid"], "PMC1010")
        self.assertTrue(any("PMC1010" in link["url"] for link in result["fulltext_links"]))

    def test_parsed_identifiers_remain_prioritized_over_resolve_identifiers(self):
        effective = refdata._effective_fetch_ref(
            {"doi": "10.1000/parsed", "pmid": "111", "pmcid": "PMC111"},
            {"status": "resolved", "identifiers": {"doi": "10.1000/selected", "pmid": "222", "pmcid": "PMC222"}},
        )
        self.assertEqual(effective["doi"], "10.1000/parsed")
        self.assertEqual(effective["pmid"], "111")
        self.assertEqual(effective["pmcid"], "PMC111")

    def test_crossref_resolution_can_be_enriched_from_pubmed_pmc(self):
        ref = {
            "id": "ref-pubmed-enrich",
            "ref_number": 9,
            "doi": "10.1000/pmc",
            "pmid": None,
            "title": "A biomedical paper",
            "url": None,
            "source_type": "article",
            "raw_entry": "Doe J. A biomedical paper. J Med. 2018. doi:10.1000/pmc",
        }

        def get(url, accept="application/json"):
            if "api.crossref.org" in url:
                return 200, json.dumps({"message": {
                    "title": ["A biomedical paper"],
                    "type": "journal-article",
                }})
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": []}})
            if "esearch.fcgi" in url:
                return 200, json.dumps({
                    "esearchresult": {"idlist": ["55555"]}
                })
            if "efetch.fcgi" in url:
                return 200, """<?xml version='1.0'?>
                    <PubmedArticleSet>
                      <PubmedArticle>
                        <MedlineCitation>
                          <PMID>55555</PMID>
                          <Article>
                            <ArticleTitle>A biomedical paper</ArticleTitle>
                            <Abstract><AbstractText>PubMed abstract.</AbstractText></Abstract>
                          </Article>
                        </MedlineCitation>
                        <PubmedData>
                          <ArticleIdList>
                            <ArticleId IdType='pubmed'>55555</ArticleId>
                            <ArticleId IdType='doi'>10.1000/pmc</ArticleId>
                          </ArticleIdList>
                        </PubmedData>
                      </PubmedArticle>
                    </PubmedArticleSet>"""
            if "pmc/utils/idconv" in url:
                return 200, json.dumps({
                    "records": [{"pmid": 55555, "pmcid": "PMC55555"}]
                })
            raise AssertionError(url)

        resolve._get = get
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref")
        self.assertEqual(r["abstract"], "PubMed abstract.")
        self.assertEqual(r["oa_status"], "open")
        self.assertIs(r["fulltext_exists"], True)
        self.assertEqual(r["fulltext_exists_refined_by"], "pubmed_pmc")
        self.assertEqual(r["identifiers"]["pmid"], "55555")
        self.assertEqual(r["identifiers"]["pmcid"], "PMC55555")
        self.assertFalse(
            any(link.get("url") == "https://pmc.ncbi.nlm.nih.gov/articles/PMC55555/pdf/"
                for link in r["fulltext_links"])
        )
        self.assertTrue(
            any(link.get("url") == "https://pmc.ncbi.nlm.nih.gov/articles/PMC55555/pdf/"
                for link in r.get("auxiliary_fulltext_links", []))
        )
        pubmed_attempt = next(a for a in r["attempts"] if a.get("via") == "pubmed")
        self.assertTrue(pubmed_attempt["enrichment_only"])
        self.assertEqual(pubmed_attempt["status"], "resolved")

    def test_pubmed_enrichment_without_pmc_only_adds_abstract(self):
        ref = {
            "id": "ref-pubmed-abstract",
            "ref_number": 10,
            "doi": "10.1000/pubmedabs",
            "pmid": None,
            "title": "Another biomedical paper",
            "url": None,
            "source_type": "article",
            "raw_entry": "Doe J. Another biomedical paper. J Med. 2018. doi:10.1000/pubmedabs",
        }

        def get(url, accept="application/json"):
            if "api.crossref.org" in url:
                return 200, json.dumps({"message": {
                    "title": ["Another biomedical paper"],
                    "type": "journal-article",
                }})
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": []}})
            if "esearch.fcgi" in url:
                return 200, json.dumps({
                    "esearchresult": {"idlist": ["66666"]}
                })
            if "efetch.fcgi" in url:
                return 200, """<?xml version='1.0'?>
                    <PubmedArticleSet>
                      <PubmedArticle>
                        <MedlineCitation>
                          <PMID>66666</PMID>
                          <Article>
                            <ArticleTitle>Another biomedical paper</ArticleTitle>
                            <Abstract><AbstractText>PubMed-only abstract.</AbstractText></Abstract>
                          </Article>
                        </MedlineCitation>
                        <PubmedData>
                          <ArticleIdList>
                            <ArticleId IdType='pubmed'>66666</ArticleId>
                            <ArticleId IdType='doi'>10.1000/pubmedabs</ArticleId>
                          </ArticleIdList>
                        </PubmedData>
                      </PubmedArticle>
                    </PubmedArticleSet>"""
            if "pmc/utils/idconv" in url:
                return 200, json.dumps({
                    "records": [{"pmid": 66666, "status": "error", "errmsg": "Identifier not found in PMC"}]
                })
            raise AssertionError(url)

        resolve._get = get
        r = resolve.resolve(ref)
        self.assertEqual(r["abstract"], "PubMed-only abstract.")
        self.assertEqual(r["fulltext_links"], [])
        self.assertEqual(r["fulltext_exists"], "unknown")
        self.assertEqual(r["oa_status"], "unknown")

    def test_pubmed_enrichment_records_negative_pmid_lookup(self):
        ref = {
            "id": "ref-pubmed-no-pmid",
            "ref_number": 10,
            "doi": "10.1000/no-pmid",
            "pmid": None,
            "title": "A paper without a PubMed match",
            "url": None,
            "source_type": "article",
            "raw_entry": "Doe J. A paper without a PubMed match. doi:10.1000/no-pmid",
        }

        def get(url, accept="application/json"):
            if "api.crossref.org" in url:
                return 200, json.dumps({"message": {
                    "title": [ref["title"]],
                    "type": "journal-article",
                }})
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": []}})
            if "esearch.fcgi" in url:
                return 200, json.dumps({"esearchresult": {"idlist": []}})
            raise AssertionError(url)

        resolve._get = get
        result = resolve.resolve(ref)

        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["via"], "crossref")
        pubmed_attempt = next(a for a in result["attempts"] if a.get("via") == "pubmed")
        self.assertTrue(pubmed_attempt["enrichment_only"])
        self.assertEqual(pubmed_attempt["status"], "not_found")
        self.assertEqual(pubmed_attempt["reason"], "no PMID found for DOI")

    def test_pubmed_enrichment_records_metadata_failure(self):
        ref = {
            "id": "ref-pubmed-metadata-unavailable",
            "ref_number": 10,
            "doi": "10.1000/no-pubmed-metadata",
            "pmid": None,
            "title": "A paper with unavailable PubMed metadata",
            "url": None,
            "source_type": "article",
            "raw_entry": "Doe J. A paper with unavailable PubMed metadata. doi:10.1000/no-pubmed-metadata",
        }

        def get(url, accept="application/json"):
            if "api.crossref.org" in url:
                return 200, json.dumps({"message": {
                    "title": [ref["title"]],
                    "type": "journal-article",
                }})
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": []}})
            if "esearch.fcgi" in url:
                return 200, json.dumps({"esearchresult": {"idlist": ["12345"]}})
            if "efetch.fcgi" in url:
                return 200, "<PubmedArticleSet />"
            raise AssertionError(url)

        resolve._get = get
        result = resolve.resolve(ref)

        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["via"], "crossref")
        pubmed_attempt = next(a for a in result["attempts"] if a.get("via") == "pubmed")
        self.assertTrue(pubmed_attempt["enrichment_only"])
        self.assertEqual(pubmed_attempt["status"], "unresolved")
        self.assertEqual(pubmed_attempt["reason"], "PubMed metadata unavailable")

    def test_crossref_resolution_without_abstract_is_enriched_from_openalex(self):
        ref = {
            "id": "ref-openalex-enrich",
            "ref_number": 11,
            "doi": "10.2307/1884852",
            "pmid": None,
            "title": "A behavioral model of rational choice",
            "url": None,
            "source_type": "article",
            "raw_entry": ("Simon HA. A behavioral model of rational choice. "
                          "Quarterly Journal of Economics 1955;69:99–118. "
                          "doi:10.2307/1884852"),
        }

        def get(url, accept="application/json"):
            if "api.crossref.org" in url:
                return 200, json.dumps({"message": {
                    "title": ["A behavioral model of rational choice"],
                    "type": "journal-article",
                }})
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": []}})
            if "api.openalex.org/works" in url:
                return 200, json.dumps({
                    "results": [{
                        "title": "A behavioral model of rational choice",
                        "abstract_inverted_index": {
                            "This": [0],
                            "article": [1],
                            "explains": [2],
                            "bounded": [3],
                            "rationality": [4],
                        },
                        "open_access": {
                            "oa_status": "open",
                            "oa_url": "https://repository.example.org/simon1955.pdf",
                        },
                    }]
                })
            raise AssertionError(url)

        resolve._get = get
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref")
        self.assertEqual(r["abstract"], "This article explains bounded rationality")
        self.assertFalse(
            any((link.get("url") or "").endswith("simon1955.pdf") for link in r["fulltext_links"])
        )
        self.assertTrue(
            any((link.get("url") or "").endswith("simon1955.pdf")
                and link.get("discovered_via") == "openalex"
                for link in r.get("auxiliary_fulltext_links", []))
        )
        self.assertTrue(any(a.get("via") == "openalex" and a.get("enrichment_only") for a in r["attempts"]))

    def test_crossref_resolution_can_fall_back_to_semantic_scholar_enrichment(self):
        ref = {
            "id": "ref-s2-enrich",
            "ref_number": 12,
            "doi": "10.1000/s2enrich",
            "pmid": None,
            "title": "A fallback-enriched paper",
            "url": None,
            "source_type": "article",
            "raw_entry": "Doe J. A fallback-enriched paper. J Test. 2018. doi:10.1000/s2enrich",
        }
        registry = resolve._resolver_registry()
        openalex_module = registry["openalex_search"]
        s2_module = registry["semantic_scholar_search"]
        lens_module = registry["lens_search"]
        saved_openalex_enrich = openalex_module.enrich
        saved_s2_enrich = s2_module.enrich
        saved_lens_enrich = lens_module.enrich

        def get(url, accept="application/json"):
            if "api.crossref.org" in url:
                return 200, json.dumps({"message": {
                    "title": ["A fallback-enriched paper"],
                    "type": "journal-article",
                }})
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": []}})
            raise AssertionError(url)

        try:
            resolve._get = get
            openalex_module.enrich = lambda _ref: {"status": "unverified", "via": "openalex", "reason": "no match"}
            s2_module.enrich = lambda _ref: {
                "status": "resolved",
                "via": "semantic_scholar",
                "matched_title": "A fallback-enriched paper",
                "abstract": "Semantic Scholar abstract.",
                "reason": None,
                "fulltext_links": [{"url": "https://semantic.example/paper.pdf", "content_type": "pdf"}],
            }
            lens_module.enrich = lambda _ref: None
            r = resolve.resolve(ref)
        finally:
            openalex_module.enrich = saved_openalex_enrich
            s2_module.enrich = saved_s2_enrich
            lens_module.enrich = saved_lens_enrich

        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref")
        self.assertEqual(r["abstract"], "Semantic Scholar abstract.")
        self.assertTrue(
            any(
                (link.get("url") or "").endswith("paper.pdf")
                and link.get("discovered_via") == "semantic_scholar"
                for link in r.get("auxiliary_fulltext_links", [])
            )
        )
        self.assertTrue(any(a.get("via") == "semantic_scholar" and a.get("enrichment_only") for a in r["attempts"]))

    def test_crossref_resolution_can_fall_back_to_lens_enrichment(self):
        ref = {
            "id": "ref-lens-enrich",
            "ref_number": 13,
            "doi": "10.1000/lensenrich",
            "pmid": None,
            "title": "A lens-enriched paper",
            "url": None,
            "source_type": "article",
            "raw_entry": "Doe J. A lens-enriched paper. J Test. 2019. doi:10.1000/lensenrich",
        }
        registry = resolve._resolver_registry()
        openalex_module = registry["openalex_search"]
        s2_module = registry["semantic_scholar_search"]
        lens_module = registry["lens_search"]
        saved_openalex_enrich = openalex_module.enrich
        saved_s2_enrich = s2_module.enrich
        saved_lens_enrich = lens_module.enrich

        def get(url, accept="application/json"):
            if "api.crossref.org" in url:
                return 200, json.dumps({"message": {
                    "title": ["A lens-enriched paper"],
                    "type": "journal-article",
                }})
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": []}})
            raise AssertionError(url)

        try:
            resolve._get = get
            openalex_module.enrich = lambda _ref: {"status": "unverified", "via": "openalex", "reason": "no match"}
            s2_module.enrich = lambda _ref: {"status": "unverified", "via": "semantic_scholar", "reason": "no match"}
            lens_module.enrich = lambda _ref: {
                "status": "resolved",
                "via": "lens",
                "matched_title": "A lens-enriched paper",
                "abstract": "Lens abstract.",
                "reason": None,
                "fulltext_links": [{"url": "https://lens.example/paper.pdf", "content_type": "pdf"}],
            }
            r = resolve.resolve(ref)
        finally:
            openalex_module.enrich = saved_openalex_enrich
            s2_module.enrich = saved_s2_enrich
            lens_module.enrich = saved_lens_enrich

        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref")
        self.assertEqual(r["abstract"], "Lens abstract.")
        self.assertTrue(
            any(
                (link.get("url") or "").endswith("paper.pdf")
                and link.get("discovered_via") == "lens"
                for link in r.get("auxiliary_fulltext_links", [])
            )
        )
        self.assertTrue(any(a.get("via") == "lens" and a.get("enrichment_only") for a in r["attempts"]))

    def test_crossref_metadata_doi_promotion_still_enables_openalex_enrichment(self):
        ref = {
            "id": "ref-openalex-promoted-doi",
            "ref_number": 11,
            "doi": None,
            "pmid": None,
            "title": "Deep residual learning for im- age recognition",
            "url": None,
            "year": 2016,
            "source_type": "article",
            "source_kind": "article_like",
            "raw_entry": (
                "Kaiming He, Xiangyu Zhang, Shaoqing Ren, and Jian Sun. "
                "Deep residual learning for im- age recognition. "
                "In Proceedings of the IEEE Conference on Computer Vision and Pattern Recognition, "
                "pages 770-778, 2016."
            ),
        }

        def get(url, accept="application/json"):
            if url.startswith("https://doi.org/api/handles/"):
                return 200, json.dumps({"responseCode": 1, "handle": "10.1109/CVPR.2016.90"})
            if url.startswith("https://doi.org/doiRA/"):
                return 200, json.dumps([{"DOI": "10.1109/CVPR.2016.90", "RA": "Crossref"}])
            if "api.crossref.org/works?" in url:
                return 200, json.dumps({"message": {"items": [{
                    "title": ["Deep Residual Learning for Image Recognition"],
                    "type": "proceedings-article",
                    "DOI": "10.1109/CVPR.2016.90",
                }]}})
            if "api.crossref.org/works/10.1109/CVPR.2016.90" in url:
                return 200, json.dumps({"message": {
                    "title": ["Deep Residual Learning for Image Recognition"],
                    "type": "proceedings-article",
                    "DOI": "10.1109/CVPR.2016.90",
                }})
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": []}})
            if "api.openalex.org/works" in url:
                self.assertIn("doi%3A10.1109%2FCVPR.2016.90", url)
                return 200, json.dumps({
                    "results": [{
                        "title": "Deep Residual Learning for Image Recognition",
                        "abstract_inverted_index": {
                            "Residual": [0],
                            "networks": [1],
                            "transform": [2],
                            "vision": [3],
                        },
                        "open_access": {
                            "oa_status": "green",
                            "oa_url": "https://openaccess.thecvf.com/content_cvpr_2016/papers/He_Deep_Residual_Learning_CVPR_2016_paper.pdf",
                        },
                    }]
                })
            raise AssertionError(url)

        orig_get = resolve._get
        orig_try = resolve._try_resolvers_with_fallback
        acl_module = self._acl_module()
        orig_acl = acl_module.discover
        registry = resolve._resolver_registry()
        s2_module = registry["semantic_scholar_search"]
        lens_module = registry["lens_search"]
        orig_s2 = (s2_module.supports, s2_module.discover)
        orig_lens = (lens_module.supports, lens_module.discover)
        resolve._get = get
        resolve._try_resolvers_with_fallback = lambda *args, **kwargs: None
        acl_module.discover = lambda ref: None
        s2_module.supports = lambda ref: True
        s2_module.discover = lambda ref: None
        lens_module.supports = lambda ref: True
        lens_module.discover = lambda ref: None
        try:
            r = resolve.resolve(ref)
        finally:
            resolve._get = orig_get
            resolve._try_resolvers_with_fallback = orig_try
            acl_module.discover = orig_acl
            s2_module.supports, s2_module.discover = orig_s2
            lens_module.supports, lens_module.discover = orig_lens
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref_metadata")
        self.assertEqual(r["resolution_basis"], "metadata_search")
        self.assertEqual(r["resolved_identifier"]["type"], "doi")
        self.assertEqual(r["resolved_identifier"]["value"], "10.1109/CVPR.2016.90")
        self.assertEqual(r["abstract"], "Residual networks transform vision")
        self.assertTrue(
            any(
                (link.get("url") or "").endswith("He_Deep_Residual_Learning_CVPR_2016_paper.pdf")
                and link.get("discovered_via") == "openalex"
                for link in r.get("auxiliary_fulltext_links", [])
            )
        )
        self.assertTrue(any(a.get("via") == "openalex" and a.get("enrichment_only") for a in r["attempts"]))

    def test_openalex_enrichment_recovers_idsia_preprint_from_raw_source_name(self):
        ref = {
            "id": "ref-lstm-enrich",
            "ref_number": 13,
            "doi": None,
            "pmid": None,
            "title": "Long short-term memory",
            "url": None,
            "year": 1997,
            "source_type": "article",
            "source_kind": "article_like",
            "raw_entry": (
                "Sepp Hochreiter and Jürgen Schmidhuber. Long short-term memory. "
                "Neural computation, 9(8):1735-1780, 1997."
            ),
        }

        def get(url, accept="application/json"):
            if "api.crossref.org/works?" in url:
                return 200, json.dumps({"message": {"items": [{
                    "title": ["Long Short-Term Memory"],
                    "type": "journal-article",
                    "DOI": "10.1162/neco.1997.9.8.1735",
                    "author": [
                        {"family": "Hochreiter"},
                        {"family": "Schmidhuber"},
                    ],
                    "issued": {"date-parts": [[1997]]},
                    "container-title": ["Neural Computation"],
                    "link": [{
                        "URL": "https://www.mitpressjournals.org/doi/pdf/10.1162/neco.1997.9.8.1735",
                        "content-type": "unspecified",
                    }],
                }]}}).encode("utf-8")
            if "api.crossref.org/works/10.1162/neco.1997.9.8.1735" in url:
                return 200, json.dumps({"message": {
                    "title": ["Long Short-Term Memory"],
                    "type": "journal-article",
                    "DOI": "10.1162/neco.1997.9.8.1735",
                    "author": [
                        {"family": "Hochreiter"},
                        {"family": "Schmidhuber"},
                    ],
                    "issued": {"date-parts": [[1997]]},
                    "container-title": ["Neural Computation"],
                    "link": [{
                        "URL": "https://www.mitpressjournals.org/doi/pdf/10.1162/neco.1997.9.8.1735",
                        "content-type": "unspecified",
                    }],
                }}).encode("utf-8")
            if "europepmc" in url:
                return 200, json.dumps({"resultList": {"result": []}}).encode("utf-8")
            if "api.openalex.org/works" in url:
                return 200, json.dumps({
                    "results": [{
                        "title": "Long Short-Term Memory",
                        "abstract_inverted_index": None,
                        "open_access": {"oa_status": "closed", "oa_url": None},
                        "locations": [{
                            "raw_source_name": "ftp://ftp.idsia.ch/pub/juergen/lstm.ps.gz",
                            "version": "submittedVersion",
                        }],
                    }]
                }).encode("utf-8")
            raise AssertionError(url)

        orig_get = resolve._get
        orig_try = resolve._try_resolvers_with_fallback
        acl_module = self._acl_module()
        orig_acl = acl_module.discover
        registry = resolve._resolver_registry()
        s2_module = registry["semantic_scholar_search"]
        lens_module = registry["lens_search"]
        orig_s2 = (s2_module.supports, s2_module.discover)
        orig_lens = (lens_module.supports, lens_module.discover)
        resolve._get = get
        resolve._try_resolvers_with_fallback = lambda *args, **kwargs: None
        acl_module.discover = lambda ref: None
        s2_module.supports = lambda ref: True
        s2_module.discover = lambda ref: None
        lens_module.supports = lambda ref: True
        lens_module.discover = lambda ref: None
        try:
            r = resolve.resolve(ref)
        finally:
            resolve._get = orig_get
            resolve._try_resolvers_with_fallback = orig_try
            acl_module.discover = orig_acl
            s2_module.supports, s2_module.discover = orig_s2
            lens_module.supports, lens_module.discover = orig_lens
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "crossref_metadata")
        self.assertTrue(
            any(
                (link.get("url") or "").endswith("/lstm.pdf")
                and link.get("discovered_via") == "openalex"
                and link.get("content_version") == "preprint"
                for link in r.get("auxiliary_fulltext_links", [])
            )
        )

    def test_high_index_article_without_recognized_journal_is_not_fabrication(self):
        ref = {"id": "ref-risk", "ref_number": 8, "doi": None, "pmid": None,
               "title": None, "url": None, "source_type": "article",
               "source_kind": "article_like", "indexability": "high", "year": 2018,
               "raw_entry": "Smith AB. Treatment effects on clinical outcomes. J Clin Med. 2018.",
               "cited_coordinates": [{
                   "kind": "container", "raw_value": "J Clin Med",
                   "normalized_value": "J Clin Med", "rule_id": "test",
                   "extractor_version": "cited-coordinates/v2",
                   "spans": [{"raw_start": 49, "raw_end": 59}],
               }]}
        resolve._get = self._metadata_search_ok({"message": {"items": [{
            "title": ["A different clinical topic"],
            "author": [{"family": "Jones"}],
            "issued": {"date-parts": [[2017]]},
            "container-title": ["J Clin Med"],
            "ISSN": ["2077-0383"],
            "type": "journal-article",
        }]}})
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "unverified")
        self.assertEqual(r["reference_status_tag"], "unverified")
        self.assertEqual(r["fabrication_risk"], "unknown")
        self.assertEqual(r["existence_confidence"], "low")
        self.assertEqual(r["evidence_profile"]["synthetic_reference_risk"]["band"], "high")
        self.assertIn(
            "plausible_candidate_bibliographically_incoherent",
            r["evidence_profile"]["synthetic_reference_risk"]["signals"],
        )

    def test_unknown_source_does_not_claim_weak_catalog_coverage(self):
        for source_kind in (None, "unknown", ""):
            with self.subTest(source_kind=source_kind):
                tag, risk, reason = resolve._reference_status_tag(
                    {"year": 2011}, "unverified",
                    {"source_kind": source_kind, "indexability": "low",
                     "minimum_checks_completed": False}, {},
                )
                self.assertEqual((tag, risk), ("unverified", "unknown"))
                self.assertEqual(reason, "not enough completed evidence to assign a stronger tag")

    def test_medium_index_article_unverified_is_low_indexability(self):
        ref = {
            "id": "ref-medium-index", "ref_number": 8, "doi": None, "pmid": None,
            "title": None, "url": None, "source_type": "article",
            "source_kind": "article_like", "indexability": "medium", "year": 2018,
            "raw_entry": "Smith AB. Treatment effects on clinical outcomes. J Clin Med. 2018.",
        }
        resolve._get = self._ok({"message": {"items": [{
            "title": ["A different clinical topic"],
            "author": [{"family": "Jones"}],
            "issued": {"date-parts": [[2017]]},
            "container-title": ["Other Journal"],
            "type": "journal-article",
        }]}})
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "unverified")
        self.assertEqual(r["reference_status_tag"], "unverified_low_indexability")
        self.assertEqual(r["fabrication_risk"], "low")

    def test_pre_index_unverified_article_is_low_indexability(self):
        tag, risk, _ = resolve._reference_status_tag(
            {"year": 1999}, "unverified", {"indexability": "high"}, {}
        )
        self.assertEqual((tag, risk), ("unverified_low_indexability", "low"))

    def test_oup_reference_work_doi_remains_low_indexability(self):
        tag, risk, _ = resolve._reference_status_tag(
            {"doi": "10.1093/acref/9780195301731.013.1234"},
            "identifier_mismatch",
            {},
            {"identifier_fallback": {"status": "not_found"}},
        )
        self.assertEqual((tag, risk), ("unverified_low_indexability", "low"))

    def test_unbound_doi_mismatch_remains_unknown(self):
        tag, risk, _ = resolve._reference_status_tag(
            {"doi": "10.1234/invalid"},
            "identifier_mismatch",
            {
                "synthetic_reference_risk": {"band": "none"},
                "bibliographic_adjudication": {"outcome": "refuted"},
            },
            {"identifier_fallback": {"status": "not_found"}},
        )
        self.assertEqual((tag, risk), ("identifier_error_unresolved", "unknown"))

    def test_low_index_book_shape_does_not_trigger_synthetic_article_risk(self):
        ref = {"id": "ref-bookish", "ref_number": 12, "doi": None, "pmid": None,
               "title": None, "url": None, "source_type": "book",
               "source_kind": "book_like", "indexability": "low", "year": 2018,
               "raw_entry": "Smith AB. Treatment effects in practice. Oxford University Press. 2018."}
        def empty_catalogs(url, accept="application/json"):
            if "openlibrary.org" in url:
                payload = {"docs": []}
            elif "googleapis.com/books" in url:
                payload = {"items": []}
            else:
                return self._metadata_search_ok({"message": {"items": []}})(url, accept)
            return 200, json.dumps(payload)

        resolve._get = empty_catalogs
        r = resolve.resolve(ref)
        self.assertNotEqual(r["reference_status_tag"], "suspected_fabricated")
        self.assertEqual(r["evidence_profile"]["synthetic_reference_risk"]["band"], "none")

    def test_incomplete_checks_do_not_score_synthetic_risk(self):
        ref = {"id": "ref-net", "ref_number": 13, "doi": None, "pmid": None,
               "title": None, "url": None, "source_type": "article",
               "source_kind": "article_like", "indexability": "high", "year": 2018,
               "raw_entry": "Smith AB. Treatment effects on clinical outcomes. J Clin Med. 2018."}

        def down(url, accept="application/json"):
            raise urllib.error.URLError("offline")

        resolve._get = down
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "unresolved")
        synth = r["evidence_profile"]["synthetic_reference_risk"]
        self.assertIsNone(synth["score"])
        self.assertEqual(synth["band"], "not_scored")
        self.assertEqual(synth["reason"], "checks_incomplete")

    def test_borderline_metadata_pattern_is_not_fabrication_without_refutation(self):
        ref = {"id": "ref-borderline", "ref_number": 8, "doi": None, "pmid": None,
               "title": None, "url": None, "source_type": "article",
               "source_kind": "article_like", "indexability": "high", "year": 2021,
               "raw_entry": ("Research Journal of Business and Management. (2021). "
                             "Support systems for whistleblowers in Ethiopia: "
                             "Challenges and opportunities. Research Journal of "
                             "Business and Management, 15(2), 45-60.")}
        resolve._get = self._metadata_search_ok({"message": {"items": [{
            "title": ["Decision Making Support Systems"],
            "author": [{"family": "Forgionne"}],
            "issued": {"date-parts": [[2003]]},
            "container-title": ["Decision-Making Support Systems"],
            "type": "journal-article",
        }]}})
        r = resolve.resolve(ref)
        self.assertEqual(r["reference_status_tag"], "weak_metadata_match")
        self.assertEqual(r["fabrication_risk"], "low")
        self.assertEqual(
            r["evidence_profile"]["bibliographic_adjudication"]["outcome"],
            "not_corroborated",
        )

    def test_resolved_borderline_metadata_can_stay_weak_without_intermediate_tag(self):
        ref = {"id": "ref-borderline-resolved", "ref_number": 9, "doi": None, "pmid": None,
               "title": None, "url": None, "source_type": "article",
               "source_kind": "article_like", "indexability": "high", "year": 2019,
               "raw_entry": ("Brennan N., & Kelly J. Whistleblowing in the public sector: "
                             "A systematic review of the literature. Public Money & Management. 2019.")}
        resolve._get = self._metadata_search_ok({"message": {"items": [{
            "title": ["Whistleblowing in the Public Sector: A Systematic Literature Review"],
            "author": [{"family": "Kang"}],
            "issued": {"date-parts": [[2023]]},
            "container-title": ["Review of Public Personnel Administration"],
            "abstract": "An abstract.",
            "type": "journal-article",
        }]}})
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["reference_status_tag"], "weak_metadata_match")
        self.assertEqual(r["fabrication_risk"], "low")
        self.assertIsNone(r["abstract"])
        self.assertEqual(r["fulltext_links"], [])
        self.assertEqual(r.get("auxiliary_fulltext_links") or [], [])
        self.assertEqual(r["identity_state"], "unverified")
        self.assertEqual(r["identity"]["scheme"], "none")
        self.assertEqual(r["identity"]["value"], "")
        self.assertNotIn("resolved_identifier", r)
        self.assertNotIn("identifiers", r)
        adjudication = r["evidence_profile"]["bibliographic_adjudication"]
        self.assertEqual(adjudication["outcome"], "not_corroborated")
        self.assertEqual(adjudication["identity_status"], "not_identified")

    def test_unreachable_pubmed_keeps_pmid_check_incomplete(self):
        ref = {"id": "ref-p-unreachable", "ref_number": 4, "doi": None,
               "pmid": "999999999", "title": None, "url": None,
               "raw_entry": "Ghost A. Nonexistent. 2050."}
        resolve._get = self._ok({"resultList": {"result": []}})
        resolve.pubmed_exists = lambda pmid: "unknown"

        r = resolve.resolve(ref)

        self.assertEqual(r["status"], "unverified")
        self.assertFalse(r["evidence_profile"]["minimum_checks_completed"])
        self.assertEqual(
            r["evidence_profile"]["bibliographic_adjudication"]["outcome"],
            "checks_incomplete",
        )

    def test_identifier_mismatch_with_metadata_fallback_is_not_fabrication(self):
        def get(url, accept="application/json"):
            if "query.bibliographic" in url:
                return 200, json.dumps({"message": {"items": [{
                    "title": ["Treatment effects on clinical outcomes"],
                    "author": [{"family": "Smith"}],
                    "issued": {"date-parts": [[2018]]},
                    "container-title": ["J Clin Med"],
                    "type": "journal-article",
                }]}})
            return 200, json.dumps({"message": {
                "title": ["Quantum chromodynamics of gluon plasma"],
                "type": "journal-article",
            }})

        resolve._get = get
        ref = dict(self.REF, raw_entry=(
            "Smith AB. Treatment effects on clinical outcomes. J Clin Med. 2018."
        ))
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "identifier_mismatch")
        self.assertEqual(r["reference_status_tag"], "identifier_error_weak_metadata")
        self.assertNotEqual(r["reference_status_tag"], "suspected_fabricated")
        self.assertEqual(r["identifier_check"]["fallback_status"], "resolved")

    def test_title_search_mismatch_without_an_identifier_is_not_an_identifier_error(self):
        # No DOI, no PMID, no ISBN: the resolution came from searching on the title,
        # so a title that does not match is a bad search result — there is no
        # identifier for it to contradict.  Calling it identifier_mismatch spends a
        # fabrication warning, and the fallback search behind it, on a reference that
        # never claimed an identifier.  Seven of the nine such verdicts in the corpus
        # are book title searches exactly like this one.
        ref = {
            "id": "ref-noid", "ref_number": 9, "doi": None, "pmid": None, "isbn": None,
            "title": None, "url": None, "source_type": "book",
            "raw_entry": "Nolly G. Leadership preparation for social justice. 2011.",
        }
        called = []
        with mock.patch.object(
                resolve, "_resolve_book",
                return_value={"status": "resolved", "via": "openlibrary",
                              "matched_title": ("Ornithology of the Western Palearctic "
                                                "wetland habitats"),
                              "abstract": "A field guide to birds."}), \
             mock.patch.object(resolve, "_resolver_registry", return_value={}), \
             mock.patch.object(resolve, "_googlebooks", return_value={
                 "status": "unverified", "via": "googlebooks", "reason": "no match",
             }), \
             mock.patch.object(resolve, "_identifier_fallback_search",
                               side_effect=lambda r: called.append(r) or None):
            r = resolve.resolve(ref)

        self.assertEqual(r["status"], "unverified")
        self.assertNotEqual(r["reference_status_tag"], "suspected_fabricated")
        self.assertEqual(r["fabrication_risk"], "low")
        # The matched work is not the cited one, so its abstract must not travel on.
        self.assertIsNone(r["abstract"])
        # And no fallback search is spent looking for an identifier error.
        self.assertEqual(called, [])

    def test_title_mismatch_with_a_declared_identifier_stays_an_identifier_error(self):
        # Negative control for the guard above: when the citation DID declare a DOI,
        # a title mismatch still means that DOI points at another work, and must
        # still be reported as a hard identifier error.
        resolve._get = self._ok(
            {"message": {"title": ["Quantum chromodynamics of gluon plasma"]}})
        r = resolve.resolve(self.REF)
        self.assertEqual(r["status"], "identifier_mismatch")
        self.assertEqual(r["title_flag"], "mismatch")

    def test_title_match_resolves_clean(self):
        crossref_get = self._ok({"message": {"title": ["Treatment effects on clinical outcomes"]}})

        def get(url, accept="application/json"):
            if url.startswith("https://doi.org/api/handles/"):
                return 200, json.dumps({"responseCode": 1, "handle": self.REF["doi"]})
            if url.startswith("https://doi.org/doiRA/"):
                return 200, json.dumps([{"DOI": self.REF["doi"], "RA": "Crossref"}])
            if "api.crossref.org/works/" in url:
                return 200, json.dumps({"message": {
                    "DOI": self.REF["doi"],
                    "title": ["Treatment effects on clinical outcomes"],
                    "author": [{"family": "Smith", "given": "A"}],
                    "issued": {"date-parts": [[2018]]},
                    "type": "journal-article",
                }})
            return crossref_get(url, accept=accept)

        resolve._get = get
        r = resolve.resolve(self.REF)
        self.assertEqual(r["status"], "resolved")
        self.assertIsNone(r["title_flag"])
        synth = r["evidence_profile"]["synthetic_reference_risk"]
        self.assertEqual(synth["score"], 0)
        self.assertEqual(synth["band"], "none")
        self.assertEqual(synth["reason"], "strong_identifier_corroborated")

    def test_resolve_promotes_fulltext_links_to_top_level_output(self):
        resolve._get = self._ok({"message": {
            "title": ["Treatment effects on clinical outcomes"],
            "type": "journal-article",
            "link": [{"URL": "https://example.org/paper.pdf",
                      "content-type": "application/pdf",
                      "intended-application": "similarity-checking"}],
            "license": [{"URL": "https://example.org/license"}],
        }})
        r = resolve.resolve(self.REF)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["fulltext_links"][0]["url"], "https://example.org/paper.pdf")

    def _run_with_hard_doi_error(self, fallback, ref=None, positive_dois=()):
        """Resolve REF with an exact WhichRA negative and a title fallback."""
        target = (
            dict(ref)
            if ref is not None
            else dict(self.REF, title="Treatment effects on clinical outcomes")
        )
        cr = resolve._crossref_resolver_module()
        saved = (cr.resolve_doi, resolve._identifier_fallback_search, resolve._get)
        cr.resolve_doi = lambda doi, **_kwargs: {
            "status": "not_found", "reason": "404", "via": "crossref",
        }
        positive_dois = {str(doi).casefold() for doi in positive_dois}
        fallback_dois = {str(fallback.get("doi") or "").casefold()}
        fallback_identifier = fallback.get("resolved_identifier")
        if isinstance(fallback_identifier, dict):
            fallback_dois.add(str(fallback_identifier.get("value") or "").casefold())
        candidate_identifiers = fallback.get("candidate_identifiers")
        if isinstance(candidate_identifiers, dict):
            fallback_dois.add(str(candidate_identifiers.get("doi") or "").casefold())
        allowed_dois = positive_dois | fallback_dois | {
            str(target.get("doi") or "").casefold(),
        }
        allowed_dois.discard("")
        resolve._identifier_fallback_search = lambda ref: fallback

        def get(url, accept="application/json"):
            del accept
            parsed = urllib.parse.urlsplit(url)
            path = urllib.parse.unquote(parsed.path)
            if parsed.hostname == "doi.org" and path.startswith("/doiRA/"):
                requested = path.removeprefix("/doiRA/")
                requested_key = requested.casefold()
                if requested_key not in allowed_dois:
                    raise AssertionError(f"unexpected DOI authority request: {url}")
                if requested_key in positive_dois:
                    record = {"DOI": requested, "RA": "Crossref"}
                else:
                    record = {"DOI": requested, "status": "DOI does not exist"}
                return 200, json.dumps([record])
            raise AssertionError(f"unexpected Resolve request: {url}")

        resolve._get = get
        try:
            return resolve.resolve(target)
        finally:
            (cr.resolve_doi, resolve._identifier_fallback_search,
             resolve._get) = saved

    def test_hard_doi_error_recovers_content_from_coherent_title_match(self):
        # A mangled DOI (Crossref + resolver both miss) still names a real work:
        # a coherent independent title match (author+year+title agree) hands back
        # its links/abstract, but the reference stays flagged, never clean-resolved.
        ref = dict(self.REF, title="Treatment effects on clinical outcomes",
                   first_author="Smith", authors=["Smith, A. B."], year=2018,
                   raw_entry="Smith AB. Treatment effects on clinical outcomes. 2018. doi:10.1000/x")
        r = self._run_with_hard_doi_error({
            "status": "resolved", "via": "crossref_metadata",
            "matched_title": "Treatment effects on clinical outcomes",
            "matched_authors": ["Smith"],
            "matched_author_records": [{"family": "Smith", "given": "Alice Beatrice"}],
            "metadata_match": {"author_match": True, "year_match": True,
                               "title_overlap": 1.0, "score": 0.85},
            "abstract": "We studied treatment effects.",
            "fulltext_links": [{"url": "https://example.org/recovered.pdf", "content_type": "pdf"}],
            "fulltext_exists": True, "oa_status": "open",
        }, ref=ref)
        self.assertEqual(r["status"], "not_found")               # never promoted to resolved
        self.assertEqual(r["reference_status_tag"], "verified_with_identifier_error")
        self.assertNotEqual(r["reference_status_tag"], "suspected_fabricated")
        self.assertEqual(r["fulltext_links"][0]["url"], "https://example.org/recovered.pdf")
        self.assertEqual(r["fulltext_exists"], True)
        self.assertEqual(r["abstract"], "We studied treatment effects.")
        fallback_attempt = next(
            attempt for attempt in r["attempts"]
            if attempt.get("attempt_kind") == "identifier_fallback"
        )
        self.assertEqual(fallback_attempt["provider_via"], "crossref_metadata")
        self.assertEqual(fallback_attempt["via"], "crossref_metadata")

    def test_hard_doi_error_uses_openalex_after_crossref_search_finds_no_candidate(self):
        ref = {
            "id": "ref-openalex-repair", "ref_number": 17,
            "doi": "10.1000/invalid-citation-doi", "pmid": None, "isbn": None,
            "title": "Treatment effects on clinical outcomes",
            "first_author": "Smith", "authors": ["Smith, A."], "year": 2018, "url": None,
            "source_type": "article", "source_kind": "article_like",
            "raw_entry": (
                "Smith A. Treatment effects on clinical outcomes. "
                "J Clin Med. 2018."
            ),
        }
        openalex_calls = []
        crossref_search_calls = []
        alternate_doi_checks = []

        def get(url, accept="application/json"):
            parsed = urllib.parse.urlsplit(url)
            path = urllib.parse.unquote(parsed.path)
            if parsed.hostname == "doi.org" and path.startswith("/doiRA/"):
                requested = path.removeprefix("/doiRA/")
                if requested == "10.1234/actual-work.2018":
                    record = {"DOI": requested, "RA": "Crossref"}
                elif requested == ref["doi"]:
                    record = {"DOI": requested, "status": "DOI does not exist"}
                else:
                    raise AssertionError(f"unexpected DOI authority request: {url}")
                return 200, json.dumps([record])
            if "api.crossref.org/works/" in url:
                if "10.1234/actual-work.2018" in url:
                    alternate_doi_checks.append(url)
                    return 200, json.dumps({"message": {
                        "DOI": "10.1234/actual-work.2018",
                        "title": ["Treatment effects on clinical outcomes"],
                        "author": [{"family": "Smith", "given": "Alice"}],
                        "issued": {"date-parts": [[2018]]},
                        "type": "journal-article",
                        "updated-by": [
                            {"type": "retraction", "DOI": "10.9999/retraction-record", "source": "publisher"},
                        ],
                    }})
                raise urllib.error.HTTPError(url, 404, "not found", {}, io.BytesIO(b""))
            if "api.crossref.org/works?" in url:
                crossref_search_calls.append(url)
                return 200, json.dumps({"message": {"items": [], "total-results": 0}})
            if "api.openalex.org/works?" in url:
                openalex_calls.append(url)
                return 200, json.dumps({"results": [{
                    "id": "https://openalex.org/W1234567890",
                    "doi": "https://doi.org/10.1234/actual-work.2018",
                    "title": "Treatment effects on clinical outcomes",
                    "publication_year": 2018,
                    "type": "article",
                    "authorships": [{"author": {"display_name": "Alice Smith"}}],
                    "abstract_inverted_index": None,
                    "open_access": {"oa_status": "gold", "oa_url": None},
                    "best_oa_location": {
                        "pdf_url": "https://journal.example/article.pdf",
                        "version": "publishedVersion",
                    },
                }]})
            raise AssertionError(f"unexpected Resolve request: {url}")

        resolve._get = get
        result = resolve.resolve(ref)

        self.assertGreaterEqual(len(crossref_search_calls), 2)
        self.assertTrue(openalex_calls, "repair must continue to the independent OpenAlex search")
        self.assertTrue(alternate_doi_checks, "the selected OpenAlex DOI must be validated independently")
        self.assertEqual(result["status"], "not_found")
        self.assertEqual(result["identifier_check"]["status"], "not_found")
        self.assertTrue(result["identifier_error_recovered"])
        self.assertIs(result["retracted"], True)
        self.assertEqual(result["reference_status_tag"], "verified_with_identifier_error")
        self.assertEqual(
            result["evidence_profile"]["bibliographic_adjudication"]["identity_status"],
            "identified_with_errors",
        )
        self.assertEqual(result["matched_title"], "Treatment effects on clinical outcomes")
        self.assertEqual(ref["doi"], "10.1000/invalid-citation-doi")
        self.assertEqual(
            result["resolved_identifier"],
            {"type": "doi", "value": "10.1234/actual-work.2018", "validated_via": "crossref"},
        )
        recovered_pdf = next(
            link for link in result["fulltext_links"]
            if link["url"] == "https://journal.example/article.pdf"
        )
        self.assertEqual(
            recovered_pdf["identity_context"]["provider_record_id"],
            "https://openalex.org/W1234567890",
        )
        fallback_attempt = next(
            attempt for attempt in result["attempts"]
            if attempt.get("attempt_kind") == "identifier_fallback"
            and attempt.get("provider_via") == "openalex_search"
        )
        self.assertEqual(fallback_attempt["status"], "resolved")
        self.assertEqual(fallback_attempt.get("doi"), "https://doi.org/10.1234/actual-work.2018")
        self.assertTrue(any(
            attempt.get("via") == "doi.org"
            and attempt.get("status") == "not_found"
            and attempt.get("identifiers", {}).get("doi") == ref["doi"]
            for attempt in result["attempts"]
        ))

        from tempfile import TemporaryDirectory
        from core.infra.db.repository import RunRepository

        with TemporaryDirectory() as run_dir:
            repo = RunRepository.create(
                run_dir, run_id="strict-id-repair", input_path="citation.pdf",
                input_sha256="a" * 64, accuracy="standard", style=None,
                model_id=None, http_profile="default", challenge_mode="off",
                fixture_fingerprint="strict-id-repair",
            )
            try:
                repo.replace_parse_payload(claims=[], references=stored_references([ref]), citations=[])
                repo.upsert_resolve_result(ref["id"], result)
                stored = repo.get_resolve_result(ref["id"])
                self.assertIsNotNone(stored)
                self.assertIs(stored.retracted, True)
                fallback = stored.evidence_profile["identifier_fallback"]
                self.assertEqual(fallback["via"], "openalex_search")
                self.assertIs(fallback["retracted"], True)
                self.assertNotIn("doi", fallback)
                self.assertNotIn("fulltext_availability", fallback)
                self.assertTrue(any(
                    attempt.get("provider_via") == "openalex_search"
                    and attempt.get("doi") == "https://doi.org/10.1234/actual-work.2018"
                    for attempt in stored.attempts
                ))
            finally:
                repo.close()

    def test_hard_doi_crossref_repair_preserves_url_and_bypasses_normal_support_gate(self):
        ref = {
            "id": "ref-crossref-url-repair", "ref_number": 18,
            "doi": "10.1000/invalid-url-citation-doi", "pmid": None, "isbn": None,
            "title": "Treatment effects on clinical outcomes",
            "first_author": "Smith", "authors": ["Smith, A."], "year": 2018,
            "url": "https://journal.example/article/18",
            "source_type": "article", "source_kind": "article_like",
            "raw_entry": (
                "Smith A. Treatment effects on clinical outcomes. "
                "J Clin Med. 2018."
            ),
        }
        corrected = {
            "DOI": "10.1234/crossref-corrected.2018",
            "title": ["Treatment effects on clinical outcomes"],
            "author": [{"family": "Smith", "given": "Alice"}],
            "issued": {"date-parts": [[2018]]},
            "container-title": ["Journal of Clinical Medicine"],
            "type": "journal-article",
        }
        crossref_search_calls = []

        def get(url, accept="application/json"):
            if "api.crossref.org/works/" in url:
                if "10.1234/crossref-corrected.2018" in url:
                    return 200, json.dumps({"message": corrected})
                raise urllib.error.HTTPError(url, 404, "not found", {}, io.BytesIO(b""))
            if "doi.org/api/handles/" in url:
                return 200, json.dumps({"responseCode": 100})
            if "api.crossref.org/works?" in url:
                crossref_search_calls.append(url)
                return 200, json.dumps({"message": {"items": [corrected], "total-results": 1}})
            raise AssertionError(f"unexpected Resolve request: {url}")

        resolve._get = get
        result = resolve.resolve(ref)

        self.assertTrue(crossref_search_calls)
        self.assertEqual(ref["url"], "https://journal.example/article/18")
        self.assertEqual(ref["doi"], "10.1000/invalid-url-citation-doi")
        self.assertTrue(result.get("identifier_error_recovered"))
        self.assertEqual(result["identifier_check"]["status"], "not_found")
        self.assertEqual(result["reference_status_tag"], "verified_with_identifier_error")
        self.assertTrue(any(
            attempt.get("attempt_kind") == "identifier_fallback"
            and attempt.get("provider_via") == "crossref_metadata"
            for attempt in result["attempts"]
        ))

    def test_hard_doi_repair_rejects_selected_crossref_record_with_refuted_doi(self):
        declared_doi = "10.1000/refuted-same-work"
        exact_crossref_validation_calls = []
        ref = {
            "id": "ref-same-refuted-doi", "ref_number": 19,
            "doi": declared_doi, "pmid": None, "isbn": None,
            "title": "Treatment effects on clinical outcomes",
            "first_author": "Smith", "year": 2018, "url": None,
            "source_type": "article", "source_kind": "article_like",
            "raw_entry": "Smith AB. Treatment effects on clinical outcomes. J Clin Med. 2018.",
        }
        same_work = {
            "DOI": declared_doi,
            "title": ["Treatment effects on clinical outcomes"],
            "author": [{"family": "Smith", "given": "Alice"}],
            "issued": {"date-parts": [[2018]]},
            "container-title": ["Journal of Clinical Medicine"],
            "type": "journal-article",
            "link": [{"URL": "https://journal.example/refuted.pdf",
                      "content-type": "application/pdf"}],
        }

        def get(url, accept="application/json"):
            if "doi.org/doiRA/" in url:
                return 200, json.dumps([{"DOI": declared_doi, "RA": "Unknown"}])
            if "api.crossref.org/works/" in url:
                exact_crossref_validation_calls.append(url)
                raise urllib.error.HTTPError(url, 404, "not found", {}, io.BytesIO(b""))
            if "doi.org/api/handles/" in url:
                return 200, json.dumps({
                    "responseCode": 100, "handle": declared_doi,
                })
            if "api.crossref.org/works?" in url:
                return 200, json.dumps({"message": {"items": [same_work], "total-results": 1}})
            if "api.openalex.org/works?" in url:
                return 200, json.dumps({"results": []})
            raise AssertionError(f"unexpected Resolve request: {url}")

        resolve._get = get
        result = resolve.resolve(ref)

        original_handle_attempt = next(
            attempt for attempt in result["attempts"]
            if attempt.get("record_id") == resolve._doi_handle_url(declared_doi)
            and attempt.get("identifiers", {}).get("doi") == declared_doi
        )
        self.assertEqual(original_handle_attempt["status"], "not_found")
        self.assertIn("Handle responseCode 100", original_handle_attempt["reason"])
        self.assertEqual(original_handle_attempt["identifiers"]["doi"], declared_doi)
        original_whichra_attempt = next(
            attempt for attempt in result["attempts"]
            if attempt.get("record_id")
            == resolve._doi_registration_agency_url(declared_doi)
            and attempt.get("identifiers", {}).get("doi") == declared_doi
        )
        self.assertEqual(original_whichra_attempt["status"], "unresolved")
        self.assertIs(original_whichra_attempt.get("enrichment_only"), True)
        self.assertEqual(exact_crossref_validation_calls, [])
        self.assertEqual(result["status"], "not_found")
        self.assertFalse(result.get("identifier_error_recovered"))
        self.assertNotIn("resolved_identifier", result)
        self.assertEqual(result["fulltext_links"], [])
        fallback = result["evidence_profile"]["identifier_fallback"]
        self.assertEqual(fallback["via"], "crossref_metadata")
        self.assertEqual(fallback["status"], "unverified")

    def test_hard_doi_repair_rejects_openalex_dataset_for_journal_article(self):
        ref = {
            "id": "ref-dataset-substitution", "ref_number": 20,
            "doi": "10.1000/invalid-dataset-citation", "pmid": None, "isbn": None,
            "title": "Treatment effects on clinical outcomes",
            "first_author": "Smith", "year": 2018, "url": None,
            "source_type": "article", "source_kind": "article_like",
            "source_type_confidence": "high",
            "source_type_evidence": ["journal_volume_issue_pages"],
            "raw_entry": "Smith AB. Treatment effects on clinical outcomes. J Clin Med. 2018;12(3):10-15.",
        }
        alternate_doi_validation = []

        def get(url, accept="application/json"):
            if "api.crossref.org/works/" in url:
                if "10.1234/dataset-record.2018" in url:
                    alternate_doi_validation.append(url)
                    return 200, json.dumps({"message": {
                        "DOI": "10.1234/dataset-record.2018",
                        "title": ["Treatment effects on clinical outcomes"],
                        "author": [{"family": "Smith", "given": "Alice"}],
                        "issued": {"date-parts": [[2018]]},
                        "type": "dataset",
                    }})
                raise urllib.error.HTTPError(url, 404, "not found", {}, io.BytesIO(b""))
            if "doi.org/api/handles/" in url:
                return 200, json.dumps({"responseCode": 100})
            if "api.crossref.org/works?" in url:
                return 200, json.dumps({"message": {"items": [], "total-results": 0}})
            if "api.openalex.org/works?" in url:
                return 200, json.dumps({"results": [{
                    "id": "https://openalex.org/Wdataset2018",
                    "doi": "https://doi.org/10.1234/dataset-record.2018",
                    "title": "Treatment effects on clinical outcomes",
                    "publication_year": 2018,
                    "type": "dataset",
                    "authorships": [{"author": {"display_name": "Alice Smith"}}],
                    "abstract_inverted_index": None,
                    "open_access": {"oa_status": "gold", "oa_url": None},
                    "best_oa_location": {
                        "pdf_url": "https://data.example/dataset.pdf",
                        "version": "publishedVersion",
                    },
                }]})
            raise AssertionError(f"unexpected Resolve request: {url}")

        resolve._get = get
        result = resolve.resolve(ref)

        openalex_attempt = next(
            attempt for attempt in result["attempts"]
            if attempt.get("attempt_kind") == "identifier_fallback"
            and attempt.get("provider_via") == "openalex_search"
        )
        self.assertEqual(openalex_attempt["status"], "resolved")
        self.assertEqual(openalex_attempt["work_type"], "dataset")
        self.assertFalse(alternate_doi_validation)
        self.assertEqual(result["status"], "not_found")
        self.assertFalse(result.get("identifier_error_recovered"))
        self.assertEqual(result["fulltext_links"], [])
        fallback = result["evidence_profile"]["identifier_fallback"]
        self.assertEqual(fallback["via"], "openalex_search")
        self.assertEqual(fallback["status"], "unverified")
        self.assertNotIn("doi", fallback)

    def test_crossref_corrected_identifier_stays_in_attempt_not_fallback_profile(self):
        fallback = {
            "status": "resolved", "via": "crossref_metadata",
            "reason": "unique Crossref same-work correction candidate",
            "matched_title": "Treatment effects on clinical outcomes",
            "matched_authors": ["Smith", "Jones"],
            "metadata_match": {
                "author_match": True, "year_match": True,
                "title_overlap": 1.0, "score": 0.95,
            },
            "abstract": "We studied treatment effects.",
            "fulltext_links": [], "fulltext_exists": "unknown",
            "oa_status": "unknown", "work_type": "article",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium", "retracted": False,
            "resolved_identifier": {
                "type": "doi", "value": "10.1234/complete.123456789",
                "validated_via": "crossref:unique_same_work_correction",
            },
        }

        r = self._run_with_hard_doi_error(
            fallback, positive_dois=("10.1234/complete.123456789",),
        )

        fallback_attempt = next(
            attempt for attempt in r["attempts"]
            if attempt.get("attempt_kind") == "identifier_fallback"
        )
        self.assertEqual(
            fallback_attempt["resolved_identifier"],
            fallback["resolved_identifier"],
        )
        evidence_fallback = r["evidence_profile"]["identifier_fallback"]
        self.assertEqual(evidence_fallback["matched_authors"], ["Smith", "Jones"])
        self.assertNotIn(
            "resolved_identifier", evidence_fallback,
        )

    def test_hard_doi_error_recovers_content_from_corroborated_quoted_short_title(self):
        ref = {
            "id": "short-title", "ref_number": 7,
            "raw_entry": 'Heneks, Grace. "What Race Problem?" 2020. doi:10.2307/27105880',
            "title": "What Race Problem?", "authors": ["Heneks, Grace"],
            "first_author": "Heneks", "year": 2020, "doi": "10.2307/27105880",
            "pmid": None, "isbn": None, "url": None,
            "source_type": "article", "source_kind": "article_like",
        }
        for year in (2020, 2021):
            with self.subTest(selected_year=year):
                r = self._run_with_hard_doi_error({
                    "status": "resolved", "via": "crossref_metadata",
                    "matched_title": "What Race Problem?", "matched_authors": ["Heneks"],
                    "matched_author_records": [{"family": "Heneks", "given": "Grace"}],
                    "metadata_match": {
                        "author_match": True, "cited_first_author": "heneks", "matched_first_author": "heneks",
                        "year_match": year == 2020, "matched_year": year,
                        "title_overlap": 1.0, "score": 0.85,
                    },
                    "abstract": "The article examines race and history.",
                    "fulltext_links": [{"url": "https://example.org/short-title.pdf", "content_type": "pdf"}],
                    "fulltext_exists": True, "oa_status": "unknown",
                }, ref=ref)
                self.assertEqual(r["status"], "not_found")
                self.assertEqual(r.get("identifier_error_recovered") is True, year == 2020)
                self.assertEqual(r["reference_status_tag"] == "verified_with_identifier_error", year == 2020)
                self.assertNotEqual(r["reference_status_tag"], "suspected_fabricated")
                if year == 2020:
                    self.assertEqual(r["abstract"], "The article examines race and history.")
                    self.assertEqual(r["fulltext_links"][0]["url"], "https://example.org/short-title.pdf")
                else:
                    self.assertIsNone(r["abstract"])
                    self.assertFalse(r["fulltext_links"])

    def test_hard_doi_error_does_not_recover_content_from_incoherent_match(self):
        # The title fallback resolved, but the other identifiers do not agree
        # (author mismatch): borrow nothing, so a different work's content can
        # never be injected under the cited reference.
        r = self._run_with_hard_doi_error({
            "status": "resolved", "via": "crossref_metadata",
            "matched_title": "Treatment effects on clinical outcomes",
            "metadata_match": {"author_match": False, "year_match": True,
                               "title_overlap": 1.0, "score": 0.6},
            "abstract": "A different group's paper.",
            "fulltext_links": [{"url": "https://example.org/other.pdf", "content_type": "pdf"}],
            "fulltext_exists": True, "oa_status": "open",
        })
        self.assertEqual(r["status"], "not_found")
        self.assertFalse(r.get("fulltext_links"))
        self.assertIsNone(r["abstract"])

    def test_pmid_absent_on_pubmed_is_not_found(self):
        # PMID: EPMC empty -> PubMed check -> absent -> fabrication.
        ref = {"id": "ref-p", "ref_number": 3, "doi": None, "pmid": "999999999",
               "title": None, "url": None, "raw_entry": "Ghost A. Nonexistent. 2050."}
        resolve._get = self._ok({"resultList": {"result": []}})
        resolve.pubmed_exists = lambda pmid: "absent"
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "not_found")

    def test_pmid_exists_but_not_in_epmc_is_resolved(self):
        ref = {"id": "ref-q", "ref_number": 4, "doi": None, "pmid": "12345",
               "title": None, "url": None, "raw_entry": "Real A. Indexed elsewhere. 2010."}
        resolve._get = self._ok({"resultList": {"result": []}})
        resolve.pubmed_exists = lambda pmid: "exists"
        r = resolve.resolve(ref)
        self.assertEqual(r["status"], "resolved")     # exists: confirmed on PubMed

    def test_mailto_in_user_agent(self):
        resolve.set_contact("me@uni.edu")
        self.assertIn("mailto:me@uni.edu", resolve._UA)
        resolve.set_contact(None)
        self.assertNotIn("mailto", resolve._UA)

    def test_default_user_agent_uses_versioned_callimachus_identity(self):
        from core.fetch.transport import http_headers
        os.environ.pop("CITATION_VERIFIER_USER_AGENT", None)
        resolve.set_contact(None)
        self.assertEqual(resolve._UA, http_headers.DEFAULT_BROWSER_USER_AGENT)
        version_path = Path(__file__).resolve().parents[1] / "VERSION"
        version = version_path.read_text(encoding="utf-8").strip()
        self.assertEqual(
            resolve._UA,
            f"Mozilla/5.0 (compatible; Callimachus/{version}; +https://callimachus.science)",
        )

    def test_user_agent_can_be_overridden_by_env(self):
        os.environ["CITATION_VERIFIER_USER_AGENT"] = "MyBrowser/1.0"
        resolve.set_contact(None)
        self.assertEqual(resolve._UA, "MyBrowser/1.0")
        resolve.set_contact("me@uni.edu")
        self.assertEqual(resolve._UA, "MyBrowser/1.0 (mailto:me@uni.edu)")

class TestOpenLibraryResolver(unittest.TestCase):
    """Unit tests for _openlibrary() via mocked HTTP."""

    _BOOK_REF = {
        "id": "ref-book01", "ref_number": 5,
        "raw_entry": 'Kuhn, T.S. "The Structure of Scientific Revolutions." '
                     "University of Chicago Press. 1962. ISBN: 978-0-226-45808-3",
        "doi": None, "pmid": None,
        "isbn": "978-0-226-45808-3",
        "title": None, "source_type": "book",
    }

    def setUp(self):
        self._saved_gbooks = os.environ.get("GOOGLE_BOOKS_API_KEY")

    def tearDown(self):
        if self._saved_gbooks is None:
            os.environ.pop("GOOGLE_BOOKS_API_KEY", None)
        else:
            os.environ["GOOGLE_BOOKS_API_KEY"] = self._saved_gbooks

    def _patch_get(self, payload: dict):
        """Return a context manager that patches resolve._get to return payload JSON."""
        from core.resolve import service as resolve_mod
        import json as _json

        orig = resolve_mod._get
        def fake_get(url, accept="application/json"):
            return 200, _json.dumps(payload)

        class _CM:
            def __enter__(self_):
                resolve_mod._get = fake_get
                return self_
            def __exit__(self_, *a):
                resolve_mod._get = orig

        return _CM()

    def test_isbn_found_resolves(self):
        from core.resolve.service import _openlibrary
        payload = {
            "ISBN:9780226458083": {
                "title": "The Structure of Scientific Revolutions",
                "authors": [{"name": "Thomas S. Kuhn"}],
            }
        }
        with self._patch_get(payload):
            r = _openlibrary(self._BOOK_REF)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "openlibrary")
        self.assertEqual(r["work_type"], "book")
        self.assertIn("Kuhn", r["matched_authors"][0])

    def _patch_get_by_url(self, fn):
        """Patch resolve._get with a url-aware function returning (200, json-str)."""
        from core.resolve import service as resolve_mod
        import json as _json

        orig = resolve_mod._get
        def fake_get(url, accept="application/json"):
            return 200, _json.dumps(fn(url))

        class _CM:
            def __enter__(self_):
                resolve_mod._get = fake_get
                return self_
            def __exit__(self_, *a):
                resolve_mod._get = orig
        return _CM()

    def test_openlibrary_isbn_absent_is_neutral(self):
        """_openlibrary alone never decides not_found â€” returns the neutral _book_absent."""
        from core.resolve.service import _openlibrary
        with self._patch_get({}):
            r = _openlibrary(self._BOOK_REF)
        self.assertEqual(r["status"], "_book_absent")

    def test_isbn_absent_both_catalogs_is_not_found(self):
        """Well-formed ISBN absent from BOTH OpenLibrary and Google Books â†’ not_found."""
        from core.resolve.service import _resolve_book
        # Empty dict: OL has no 'ISBN:...' key, GB has no 'items'. Both absent.
        with self._patch_get({}):
            r = _resolve_book(self._BOOK_REF)
        self.assertEqual(r["status"], "not_found")
        self.assertEqual(r["existence_corroboration"], "searched_not_found")

    def test_googlebooks_fallback_resolves(self):
        """OpenLibrary misses but Google Books finds it â†’ resolved, corroborated."""
        from core.resolve.service import _resolve_book

        def by_url(url):
            if "googleapis.com" in url:
                return {"items": [{"volumeInfo": {
                    "title": "The Structure of Scientific Revolutions",
                    "authors": ["Thomas S. Kuhn"]}}]}
            return {}   # OpenLibrary: ISBN absent
        with self._patch_get_by_url(by_url):
            r = _resolve_book(self._BOOK_REF)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "googlebooks")
        self.assertEqual(r["existence_corroboration"], "corroborated")

    def test_googlebooks_uses_api_key_when_present(self):
        from core.resolve.service import _googlebooks
        seen = {}

        def by_url(url):
            seen["url"] = url
            return {"items": [{"volumeInfo": {
                "title": "The Structure of Scientific Revolutions",
                "authors": ["Thomas S. Kuhn"]}}]}

        os.environ["GOOGLE_BOOKS_API_KEY"] = "test-key"
        with self._patch_get_by_url(by_url):
            r = _googlebooks(self._BOOK_REF)
        self.assertEqual(r["status"], "resolved")
        self.assertIn("key=test-key", seen["url"])

    def test_book_title_extraction_skips_author_prefix(self):
        from core.resolve.service import _extract_book_title
        ref = dict(self._BOOK_REF, isbn=None,
                   raw_entry=("Epstein JM., Axtell Robert, Project 2050. "
                              "Growing artificial societies : social science from the bottom up. "
                              "The MIT Press; 1996."))
        self.assertEqual(
            _extract_book_title(ref),
            "Growing artificial societies : social science from the bottom up")

    def test_no_isbn_title_search_resolved(self):
        from core.resolve.service import _resolve_book
        ref = dict(self._BOOK_REF, isbn=None,
                   title="The Structure of Scientific Revolutions")
        payload = {
            "docs": [{"title": "The Structure of Scientific Revolutions",
                       "author_name": ["Thomas S. Kuhn"]}]
        }
        with self._patch_get(payload):
            r = _resolve_book(ref)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["existence_corroboration"], "corroborated")

    def test_strict_bluebook_book_route_selects_later_compatible_catalog_candidate(self):
        """No-ISBN personal books never accept the catalog's first title hit."""
        from core.resolve.service import _resolve_book
        ref = {
            "id": "book-route", "isbn": None, "year": 2018,
            "source_type": "unknown", "source_kind": "book_like",
            "title": "The Invention of the Passport",
            "raw_entry": "John C. Torpey, The Invention of the Passport 9 (2018).",
        }
        payload = {"docs": [
            {"title": "The Invention of the Passport", "author_name": ["Jane Roe", "John C. Torpey"],
             "first_publish_year": 2018},
            {"title": "The Invention of the Passport", "author_name": ["John C. Torpey"],
             "first_publish_year": 2018},
        ]}
        seen = {}
        def by_url(url):
            seen["url"] = url
            return payload
        with self._patch_get_by_url(by_url):
            result = _resolve_book(ref)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["via"], "openlibrary")
        self.assertEqual(result["matched_authors"], ["John C. Torpey"])
        self.assertIn("limit=10", seen["url"])

    def test_strict_bluebook_book_route_rejects_incompatible_catalog_candidates(self):
        from core.resolve.service import _resolve_book
        ref = {
            "id": "book-route-reject", "isbn": None, "year": 2018,
            "source_type": "unknown", "source_kind": "book_like",
            "title": "The Invention of the Passport",
            "raw_entry": "John C. Torpey, The Invention of the Passport 9 (2018).",
        }
        candidates = (
            {"title": "The Invention of the Passport", "author_name": ["Jane Roe"],
             "first_publish_year": 2018},
            {"title": "The Invention of the Passport", "author_name": ["Jane Roe", "John C. Torpey"],
             "first_publish_year": 2017},
            {"title": "The Invention of the Passport", "first_publish_year": 2018},
        )
        with self._patch_get({"docs": list(candidates)}):
            result = _resolve_book(ref)
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["existence_corroboration"], "searched_not_found")

    def test_strict_bluebook_book_route_ignores_openlibrary_first_publish_year(self):
        from core.resolve.service import _resolve_book
        ref = {
            "id": "book-route-year", "isbn": None, "year": 2018,
            "source_type": "unknown", "source_kind": "book_like",
            "title": "The Invention of the Passport",
            "raw_entry": "John C. Torpey, The Invention of the Passport 9 (2018).",
        }
        with self._patch_get({"docs": [{
                "title": "The Invention of the Passport",
                "author_name": ["John C. Torpey"],
                "first_publish_year": 1990,
        }]}):
            result = _resolve_book(ref)
        self.assertEqual(result["status"], "resolved")

    def test_strict_bluebook_book_route_preserves_title_token_boundaries(self):
        from core.resolve.books import _catalog_candidate_matches
        route = {"title": "The Rapist", "first_author_surname": "Doe"}
        self.assertFalse(_catalog_candidate_matches(
            route, {"year": 2018}, "Therapist", ["Jane Doe"]))

    def test_strict_bluebook_book_route_rejects_google_edition_year_conflict(self):
        from core.resolve.service import _googlebooks
        ref = {
            "id": "book-route-google-year", "isbn": None, "year": 2018,
            "source_type": "unknown", "source_kind": "book_like",
            "title": "The Invention of the Passport",
            "raw_entry": "John C. Torpey, The Invention of the Passport 9 (2018).",
        }
        payload = {"items": [{"volumeInfo": {
            "title": "The Invention of the Passport",
            "authors": ["John C. Torpey"], "publishedDate": "2017",
        }}]}
        with self._patch_get(payload):
            result = _googlebooks(ref)
        self.assertEqual(result["status"], "_book_absent")

    def test_title_only_book_search_selects_later_matching_author(self):
        from core.resolve.service import _openlibrary
        seen = {}

        def by_url(url):
            seen["url"] = url
            return {"docs": [
                {"title": "A Legacy Book", "author_name": ["John Roe"]},
                {"title": "A Legacy Book", "author_name": ["Jane Doe"]},
            ]}

        ref = dict(self._BOOK_REF, isbn=None, title="A Legacy Book",
                   raw_entry="Jane Doe. A Legacy Book. 2018.", source_kind="book_like")
        with self._patch_get_by_url(by_url):
            result = _openlibrary(ref)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["matched_authors"], ["Jane Doe"])
        self.assertIn("limit=10", seen["url"])

    def test_title_only_book_search_rejects_exact_title_with_wrong_first_author(self):
        from core.resolve.service import _openlibrary
        ref = dict(self._BOOK_REF, isbn=None, title="A Legacy Book",
                   raw_entry="Jane Doe. A Legacy Book. 2018.", source_kind="book_like")
        with self._patch_get({"docs": [
                {"title": "A Legacy Book", "author_name": ["John Roe"]},
        ]}):
            result = _openlibrary(ref)
        self.assertEqual(result["status"], "_book_absent")
        self.assertIn("compatible title/author", result["reason"])

    def test_google_title_only_book_requires_matching_author_for_description(self):
        from core.resolve.service import _googlebooks
        ref = dict(self._BOOK_REF, isbn=None, title="A Legacy Book",
                   raw_entry="Jane Doe. A Legacy Book. 2018.", source_kind="book_like")
        payload = {"items": [
            {"volumeInfo": {
                "title": "A Legacy Book", "authors": ["John Roe"],
                "description": "Wrong book description.",
            }},
            {"volumeInfo": {
                "title": "A Legacy Book", "authors": ["Jane Doe"],
                "description": "Correct book description.",
            }},
        ]}
        with self._patch_get(payload):
            result = _googlebooks(ref)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["matched_authors"], ["Jane Doe"])
        self.assertEqual(result["abstract"], "Correct book description.")

    def test_title_only_book_without_cited_author_fails_closed(self):
        from core.resolve.service import _googlebooks
        ref = dict(self._BOOK_REF, isbn=None, title="A Legacy Book",
                   raw_entry="A Legacy Book. 2018.", source_kind="book_like")
        with self._patch_get({"items": [{"volumeInfo": {
                "title": "A Legacy Book", "authors": ["Jane Doe"],
                "description": "Must not be admitted.",
        }}]}):
            result = _googlebooks(ref)
        self.assertEqual(result["status"], "unverified")
        self.assertIn("cited first author", result["reason"])

    def test_title_only_absent_both_is_searched_not_found(self):
        """Title-only book absent from both catalogs â†’ unverified (NOT red) + orange flag."""
        from core.resolve.service import _resolve_book
        ref = dict(self._BOOK_REF, isbn=None,
                   title="Some Obscure Book Nobody Knows About")
        # OL returns {"docs":[]} (absent), GB returns {} (no items, absent).
        with self._patch_get({"docs": []}):
            r = _resolve_book(ref)
        self.assertEqual(r["status"], "unverified")
        self.assertEqual(r["existence_corroboration"], "searched_not_found")

    def test_no_query_is_corroboration_none(self):
        """No ISBN and no usable title â†’ unverified with existence_corroboration='none'."""
        from core.resolve.service import _resolve_book
        ref = dict(self._BOOK_REF, isbn=None, title=None, raw_entry="")
        with self._patch_get({}):
            r = _resolve_book(ref)
        self.assertEqual(r["status"], "unverified")
        self.assertEqual(r["existence_corroboration"], "none")

    def test_transient_catalog_failure_is_unresolved(self):
        """A network failure on a catalog must NOT be read as absence."""
        from core.resolve import service as resolve_mod
        from core.resolve.service import _resolve_book
        orig = resolve_mod._get
        def boom(url, accept="application/json"):
            raise urllib.error.URLError("network down")
        resolve_mod._get = boom
        try:
            r = _resolve_book(self._BOOK_REF)
            self.assertEqual(r["status"], "unresolved")
        finally:
            resolve_mod._get = orig

    def test_openlibrary_absent_google_transient_remains_unresolved(self):
        from core.resolve import books as books_mod
        from core.resolve import service as resolve_mod
        with mock.patch.object(books_mod, "_openlibrary", return_value={
                "status": "_book_absent", "via": "openlibrary",
                "reason": "no title match on OpenLibrary",
        }), mock.patch.object(books_mod, "_googlebooks", return_value={
                "status": "unresolved", "via": "googlebooks", "reason": "HTTP 503",
        }):
            result = resolve_mod._resolve_book(self._BOOK_REF)
        self.assertEqual(result["status"], "unresolved")
        self.assertNotIn("existence_corroboration", result)
        self.assertIn("OL=no title match", result["reason"])
        self.assertIn("GB=HTTP 503", result["reason"])

    def test_google_absent_openlibrary_transient_remains_unresolved(self):
        from core.resolve import books as books_mod
        from core.resolve import service as resolve_mod
        with mock.patch.object(books_mod, "_openlibrary", return_value={
                "status": "unresolved", "via": "openlibrary", "reason": "HTTP 503",
        }), mock.patch.object(books_mod, "_googlebooks", return_value={
                "status": "_book_absent", "via": "googlebooks",
                "reason": "no title match on Google Books",
        }):
            result = resolve_mod._resolve_book(self._BOOK_REF)
        self.assertEqual(result["status"], "unresolved")
        self.assertNotIn("existence_corroboration", result)
        self.assertIn("OL=HTTP 503", result["reason"])
        self.assertIn("GB=no title match", result["reason"])

    def test_resolve_routes_to_openlibrary_for_book_source_type(self):
        """Full resolve() with source_type='book' and no DOI/PMID goes to OpenLibrary."""
        from core.resolve import service as resolve_mod
        orig = resolve_mod._get
        payload = {
            "docs": [{"title": "The Structure of Scientific Revolutions",
                       "author_name": ["Thomas S. Kuhn"]}]
        }
        def fake_get(url, accept="application/json"):
            return 200, json.dumps(payload)
        resolve_mod._get = fake_get
        try:
            ref = dict(self._BOOK_REF, isbn=None)
            result = resolve_mod.resolve(ref)
            self.assertEqual(result["via"], "openlibrary")
            self.assertIn(result["status"], ("resolved", "identifier_mismatch"))
        finally:
            resolve_mod._get = orig

    def test_resolve_reaches_the_book_gate_for_book_like_source_kind(self):
        """A Bluebook date-anchored book citation (edition marker, no ISBN) is typed
        source_type='unknown'/source_kind='book_like' by the reader -- see
        bluebook.py's `_BOOK_SHAPED_DATE_CLASSIFICATION`. Without that signal the
        gate in `_resolve_impl` (isbn or source_type == 'book') never calls
        `_resolve_book` for it; asserting the call is what pins the gate open."""
        ref = {
            "id": "ref-book-like", "ref_number": 128, "doi": None, "pmid": None,
            "isbn": None, "url": None,
            "title": "The Invention of the Passport",
            "raw_entry": "John C. Torpey, The Invention of the Passport 9 (2d ed. 2018).",
            "source_type": "unknown", "source_kind": "book_like",
        }
        crossref_stub = mock.Mock()
        crossref_stub.discover.return_value = {
            "status": "not_found", "via": "crossref_metadata",
            "reason": "no title match"}
        with mock.patch.object(
                resolve, "_resolve_book",
                return_value={"status": "resolved", "via": "openlibrary",
                              "matched_title": "The Invention of the Passport"}) as book_mock, \
             mock.patch.object(resolve, "_resolver_registry", return_value={}), \
             mock.patch.object(resolve, "_crossref_resolver_module",
                               return_value=crossref_stub), \
             mock.patch.object(resolve, "_identifier_fallback_search",
                               return_value=None), \
             mock.patch.object(resolve, "_europepmc", return_value={
                 "status": "unverified", "via": "europepmc", "reason": "no title match",
             }):
            r = resolve.resolve(ref)
        book_mock.assert_called_once()
        self.assertEqual(r["via"], "openlibrary")

    def test_book_resolution_without_description_is_enriched_from_googlebooks(self):
        from core.resolve import service as resolve_mod
        orig = resolve_mod._get

        def fake_get(url, accept="application/json"):
            if "openlibrary.org/search.json" in url:
                return 200, json.dumps({
                    "docs": [{"title": "The Structure of Scientific Revolutions",
                              "author_name": ["Thomas S. Kuhn"]}]
                })
            if "googleapis.com/books/v1/volumes" in url:
                return 200, json.dumps({
                    "items": [{
                        "volumeInfo": {
                            "title": "The Structure of Scientific Revolutions",
                            "authors": ["Thomas S. Kuhn"],
                            "description": "Google Books description.",
                            "publisher": "University of Chicago Press",
                            "publishedDate": "2017-03-15",
                            "edition": "4",
                            "language": "en",
                        },
                        "accessInfo": {"viewability": "PARTIAL"},
                    }]
                })
            raise AssertionError(url)

        resolve_mod._get = fake_get
        try:
            ref = dict(self._BOOK_REF, isbn=None)
            result = resolve_mod.resolve(ref)
            self.assertEqual(result["via"], "openlibrary")
            self.assertEqual(result["abstract"], "Google Books description.")
            self.assertEqual(result["book_availability"], "partial")
            googlebooks_attempt = next(
                a for a in result["attempts"]
                if a.get("via") == "googlebooks" and a.get("enrichment_only")
            )
            self.assertEqual(googlebooks_attempt["book_availability"], "partial")
            self.assertEqual(googlebooks_attempt["availability_note"], result["availability_note"])
            self.assertEqual(result["matched_authors"], ["Thomas S. Kuhn"])
            for field in ("matched_author_records", "matched_publisher", "matched_edition", "publication_date", "matched_url", "matched_language"):
                self.assertNotIn(field, googlebooks_attempt)
        finally:
            resolve_mod._get = orig

    def test_book_not_routed_to_europepmc(self):
        """source_type='book' with no DOI/PMID does NOT call EuropePMC."""
        from core.resolve import service as resolve_mod
        calls = []
        orig = resolve_mod._get
        def recording_get(url, accept="application/json"):
            calls.append(url)
            if "openlibrary" in url:
                return 200, json.dumps({"docs": []})
            return 200, json.dumps({})
        resolve_mod._get = recording_get
        try:
            ref = dict(self._BOOK_REF, isbn=None, title=None)
            resolve_mod.resolve(ref)
            self.assertFalse(any("europepmc" in u for u in calls),
                             "EuropePMC should not be called for pure book references")
        finally:
            resolve_mod._get = orig

class TestConferenceRefinement(unittest.TestCase):
    """B2: a Crossref conference/proceedings hit whose full-text existence is unknown is
    cross-checked against Europe PMC (authoritative for the 'meeting abstract' pubType)."""

    CONF_REF = {"id": "ref-conf", "ref_number": 7, "doi": "10.1/conf",
                "pmid": None, "isbn": None, "title": None, "url": None,
                "raw_entry": "Jones A. Novel biomarker discovery in sepsis. "
                             "Proc Annu Meet. 2021. doi:10.1/conf"}

    def tearDown(self):
        resolve.set_contact(None)

    def _patch(self, by_url):
        from core.resolve import service as resolve_mod
        resolve_mod._get = lambda url, accept="application/json": (200, json.dumps(by_url(url)))

    def test_conference_unknown_refined_to_abstract_only(self):
        def by_url(url):
            if "crossref" in url:
                return {"message": {"title": ["Novel biomarker discovery in sepsis"],
                                    "type": "proceedings-article"}}
            if "europepmc" in url:
                return {"resultList": {"result": [{
                    "title": "Novel biomarker discovery in sepsis",
                    "doi": "10.1/conf",
                    "pubTypeList": {"pubType": ["Meeting Abstract"]}}]}}
            return {}
        orig = resolve._get
        self._patch(by_url)
        try:
            r = resolve.resolve(self.CONF_REF)
        finally:
            resolve._get = orig
        self.assertEqual(r["status"], "resolved")
        self.assertIs(r["fulltext_exists"], False)            # abstract is the ceiling now
        self.assertEqual(r["fulltext_exists_refined_by"], "europepmc")

    def test_journal_article_enrichment_does_not_refine_fulltext_without_signal(self):
        called = {"epmc": False}

        def by_url(url):
            if "crossref" in url:
                return {"message": {"title": ["Novel biomarker discovery in sepsis"],
                                    "type": "journal-article"}}
            if "europepmc" in url:
                called["epmc"] = True
                return {"resultList": {"result": []}}
            return {}
        orig = resolve._get
        self._patch(by_url)
        try:
            r = resolve.resolve(self.CONF_REF)
        finally:
            resolve._get = orig
        self.assertEqual(r["fulltext_exists"], "unknown")     # not overridden
        self.assertTrue(called["epmc"], "journal-article may trigger abstract enrichment")
        self.assertNotIn("fulltext_exists_refined_by", r)

class TestBookAvailability(unittest.TestCase):
    """B1: catalog 'viewability' is captured as an advisory full|partial|none hint."""

    BOOK_REF = {"id": "ref-bk", "ref_number": 5,
                "raw_entry": "Kuhn T. The Structure of Scientific Revolutions. 1962.",
                "doi": None, "pmid": None, "isbn": "978-0-226-45808-3",
                "title": None, "source_type": "book"}

    def _patch(self, payload_or_fn):
        from core.resolve import service as resolve_mod
        fn = payload_or_fn if callable(payload_or_fn) else (lambda url: payload_or_fn)
        resolve_mod._get = lambda url, accept="application/json": (200, json.dumps(fn(url)))

    def test_openlibrary_ebook_availability_full(self):
        from core.resolve.service import _openlibrary
        orig = resolve._get
        self._patch({"ISBN:9780226458083": {
            "title": "The Structure of Scientific Revolutions",
            "authors": [{"name": "Thomas S. Kuhn"}],
            "ebooks": [{"availability": "full"}]}})
        try:
            r = _openlibrary(self.BOOK_REF)
        finally:
            resolve._get = orig
        self.assertEqual(r["book_availability"], "full")
        self.assertIsNotNone(r["availability_note"])

    def test_googlebooks_viewability_partial(self):
        from core.resolve.service import _resolve_book
        orig = resolve._get

        def by_url(url):
            if "googleapis.com" in url:
                return {"items": [{
                    "volumeInfo": {"title": "The Structure of Scientific Revolutions",
                                   "authors": ["Thomas S. Kuhn"]},
                    "accessInfo": {"viewability": "PARTIAL", "publicDomain": False}}]}
            return {}   # OpenLibrary: ISBN absent -> Google Books resolves
        self._patch(by_url)
        try:
            r = _resolve_book(self.BOOK_REF)
        finally:
            resolve._get = orig
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "googlebooks")
        self.assertEqual(r["book_availability"], "partial")

    def test_availability_unknown_has_no_note(self):
        from core.resolve.service import _openlibrary
        orig = resolve._get
        self._patch({"ISBN:9780226458083": {
            "title": "The Structure of Scientific Revolutions",
            "authors": [{"name": "Thomas S. Kuhn"}]}})   # no ebooks/preview info
        try:
            r = _openlibrary(self.BOOK_REF)
        finally:
            resolve._get = orig
        self.assertEqual(r["book_availability"], "unknown")
        self.assertIsNone(r["availability_note"])

class TestPreviewSnippet(unittest.TestCase):
    """Unit tests for core/fetch/fallbacks/preview.py â€” Google Books network mocked.

    Key-gated opt-in tier: confirm verbatim book passages against preview snippets.
    The two gates that carry the verification value: existence (any hit) and
    attribution (the matched volume IS the cited book)."""

    _REF = {
        "id": "ref-prev01", "ref_number": 7,
        "raw_entry": 'Austen, J. "Pride and Prejudice." T. Egerton. 1813. '
                     "ISBN: 978-0-141-43951-8",
        "doi": None, "pmid": None, "isbn": "978-0-141-43951-8",
        "title": "Pride and Prejudice", "source_type": "book",
    }
    _PASSAGE = ("It is a truth universally acknowledged, that a single man in "
                "possession of a good fortune, must be in want of a wife")

    def _make_run(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "sources"), exist_ok=True)
        return d

    def _patch_search(self, items):
        """Patch preview._get to return a volumes payload (items may be a callable
        of the request url, to vary by query)."""
        import core.fetch.fallbacks.preview as preview_mod

        orig = preview_mod._get
        def fake_get(url):
            data = items(url) if callable(items) else items
            return 200, json.dumps({"items": data}).encode("utf-8")

        class _CM:
            def __enter__(self_):
                preview_mod._get = fake_get
                return self_
            def __exit__(self_, *a):
                preview_mod._get = orig
        return _CM()

    def _volume(self, *, title, authors, snippet, isbn=None):
        vi = {"title": title, "authors": authors}
        if isbn:
            vi["industryIdentifiers"] = [{"type": "ISBN_13", "identifier": isbn}]
        return {"volumeInfo": vi, "searchInfo": {"textSnippet": snippet},
                "accessInfo": {"viewability": "PARTIAL"}}

    def test_skipped_without_key(self):
        from core.fetch.fallbacks.preview import provision_preview
        run = self._make_run()
        try:
            with mock.patch.dict(os.environ):
                os.environ.pop("GOOGLE_BOOKS_API_KEY", None)
                r = provision_preview(self._REF, run, [self._PASSAGE], api_key=None)
            self.assertEqual(r["status"], "skipped")
            self.assertIn("opt-in", r["reason"])
        finally:
            import shutil
            shutil.rmtree(run)

    def test_attributed_passage_stored(self):
        """ISBN-matching volume whose snippet carries the phrase â†’ stored as source."""
        from core.fetch.fallbacks.preview import provision_preview
        run = self._make_run()
        items = [self._volume(
            title="Pride and Prejudice", authors=["Jane Austen"],
            isbn="9780141439518",
            snippet="... <b>It is a truth universally acknowledged</b>, that a single "
                    "man in possession of a good fortune, must be in want of a wife. "
                    "However little known the feelings")]
        try:
            with self._patch_search(items):
                r = provision_preview(self._REF, run, [self._PASSAGE], api_key="K")
            self.assertEqual(r["status"], "stored")
            self.assertEqual(r["match_signal"], "isbn")
            self.assertTrue(r["passages"][0]["attributed"])
            # A source .txt was registered at tier web / origin googlebooks.
            man = sources.load_manifest(run)
            e = man["entries"][0]
            self.assertEqual((e["tier"], e["origin"]), ("web", "googlebooks"))
            with open(os.path.join(run, "sources", e["stored_as"]),
                      encoding="utf-8") as fh:
                text = fh.read()
            # Final grounding validates the verbatim passage against this text.
            self.assertIn("want of a wife", text)
        finally:
            import shutil
            shutil.rmtree(run)

    def test_phrase_in_other_book_not_attributed(self):
        """The phrase is found, but only in an UNRELATED volume (no isbn, different
        author/title) â†’ not attributable to the cited book â†’ not stored."""
        from core.fetch.fallbacks.preview import provision_preview
        run = self._make_run()
        items = [self._volume(
            title="40 Days with Jane Austen", authors=["Rachel Mann"],
            snippet="Day 1 <b>It is a truth universally acknowledged</b>, that a "
                    "single man in possession of a good fortune, must be in want of a wife")]
        try:
            with self._patch_search(items):
                r = provision_preview(self._REF, run, [self._PASSAGE], api_key="K")
            self.assertEqual(r["status"], "not_found")
            self.assertTrue(r["passages"][0]["found"])        # phrase exists somewhere
            self.assertFalse(r["passages"][0]["attributed"])  # but not in the cited book
            self.assertEqual(sources.load_manifest(run)["entries"], [])
        finally:
            import shutil
            shutil.rmtree(run)

    def test_corroborated_volume_but_snippet_lacks_passage(self):
        """Study-guide hit: volume corroborates (right title/author) but the snippet
        only DESCRIBES the book without quoting the phrase â†’ must not count."""
        from core.fetch.fallbacks.preview import provision_preview
        run = self._make_run()
        items = [self._volume(
            title="Pride and Prejudice", authors=["Jane Austen"], isbn="9780141439518",
            snippet="Pride and Prejudice (1813) tells the story of Elizabeth Bennet "
                    "and her relationship with the proud Mr Darcy.")]
        try:
            with self._patch_search(items):
                r = provision_preview(self._REF, run, [self._PASSAGE], api_key="K")
            self.assertEqual(r["status"], "not_found")
            self.assertFalse(r["passages"][0]["attributed"])
        finally:
            import shutil
            shutil.rmtree(run)

    def test_negative_control_no_hits(self):
        """A fabricated passage returns zero volumes â†’ not_found, found=False."""
        from core.fetch.fallbacks.preview import provision_preview
        run = self._make_run()
        try:
            with self._patch_search([]):
                r = provision_preview(self._REF, run,
                                      ["this exact sentence is not in any book at all"],
                                      api_key="K")
            self.assertEqual(r["status"], "not_found")
            self.assertFalse(r["passages"][0]["found"])
        finally:
            import shutil
            shutil.rmtree(run)

    def test_no_passages(self):
        from core.fetch.fallbacks.preview import provision_preview
        run = self._make_run()
        try:
            r = provision_preview(self._REF, run, [], api_key="K")
            self.assertEqual(r["status"], "no_passages")
        finally:
            import shutil
            shutil.rmtree(run)


class TestOpenAlexSearch(unittest.TestCase):
    """OpenAlex resolver module: title-based resolution via OpenAlex."""

    def setUp(self):
        self._saved_get = resolve._get

    def tearDown(self):
        resolve._get = self._saved_get

    _REF = {
        "id": "ref-oa", "ref_number": 5, "doi": None, "pmid": None,
        "isbn": None, "url": None, "source_type": "article", "year": 2017,
        "raw_entry": (
            "Vaswani A, Shazeer N, Parmar N, et al. "
            "Attention is all you need. NeurIPS. 2017."
        ),
        "title": "Attention is all you need",
    }

    def _oa_response(self, title, doi=None, year=2017, oa_url=None):
        rec = {
            "title": title,
            "doi": f"https://doi.org/{doi}" if doi else None,
            "publication_year": year,
            "authorships": [{"author": {"display_name": "Ashish Vaswani"}}],
            "abstract_inverted_index": None,
            "open_access": {"oa_status": "open", "oa_url": oa_url},
        }
        return json.dumps({"results": [rec]}).encode()

    def _discover(self, ref):
        return resolve._resolver_registry()["openalex_search"].discover(ref)

    def test_resolved_on_title_match(self):
        def get(url, accept="application/json"):
            if "api.openalex.org" in url:
                return 200, self._oa_response(
                    "Attention Is All You Need",
                    doi="10.48550/arXiv.1706.03762",
                    oa_url="https://arxiv.org/pdf/1706.03762",
                )
            raise AssertionError(f"unexpected URL: {url}")
        resolve._get = get
        r = self._discover(self._REF)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "openalex_search")
        doi_link = next(lk for lk in r["fulltext_links"] if lk["content_type"] == "doi")
        self.assertIn("10.48550", doi_link["url"])

    def test_openalex_search_recovers_idsia_pdf_from_raw_source_name(self):
        ref = dict(
            self._REF,
            year=2001,
            title="Gradient flow",
            raw_entry=(
                "Sepp Hochreiter, Yoshua Bengio, Paolo Frasconi, and Jürgen Schmidhuber. "
                "Gradient flow in recurrent nets: the difficulty of learning long-term "
                "dependencies, 2001."
            ),
        )

        def get(url, accept="application/json"):
            if "api.openalex.org" in url:
                return 200, json.dumps({
                    "results": [{
                        "title": (
                            "Gradient Flow in Recurrent Nets: the Difficulty of "
                            "Learning Long-Term Dependencies"
                        ),
                        "doi": None,
                        "publication_year": 2001,
                        "authorships": [{"author": {"display_name": "Sepp Hochreiter"}}],
                        "abstract_inverted_index": None,
                        "open_access": {"oa_status": "closed", "oa_url": None},
                        "locations": [
                            {
                                "raw_source_name": "ftp://ftp.idsia.ch/pub/juergen/ch7.ps.gz",
                                "version": "submittedVersion",
                            },
                            {
                                "raw_source_name": "ftp://ftp.idsia.ch/pub/juergen/gradientflow.pdf",
                                "version": "submittedVersion",
                            },
                        ],
                    }]
                }).encode("utf-8")
            raise AssertionError(f"unexpected URL: {url}")

        resolve._get = get
        r = self._discover(ref)
        self.assertEqual(r["status"], "resolved")
        self.assertTrue(r["fulltext_exists"])
        self.assertIn(
            {
                "url": "https://sferics.idsia.ch/pub/juergen/gradientflow.pdf",
                "content_type": "pdf",
                "content_version": "preprint",
            },
            r["fulltext_links"],
        )

    def test_unverified_on_low_overlap(self):
        def get(url, accept="application/json"):
            if "api.openalex.org" in url:
                return 200, self._oa_response("Completely different paper about astronomy")
            raise AssertionError(f"unexpected URL: {url}")
        resolve._get = get
        r = self._discover(self._REF)
        self.assertEqual(r["status"], "unverified")

    def test_unverified_on_year_mismatch(self):
        # Title overlap is good but below 0.85 (partial match), so the year-mismatch
        # guard should reject. Overlap >= 0.85 intentionally bypasses year check
        # (preprint vs published version).
        ref = dict(self._REF,
                   year=2016,
                   raw_entry="Doe J. Neural attention translation. EMNLP. 2016.",
                   title="Neural attention translation")

        def get(url, accept="application/json"):
            if "api.openalex.org" in url:
                return 200, self._oa_response(
                    "Neural Attention for Translation Tasks", year=2019)
            raise AssertionError(f"unexpected URL: {url}")
        resolve._get = get
        r = self._discover(ref)
        self.assertEqual(r["status"], "unverified")
        self.assertIn("year mismatch", r["reason"])

    def test_unresolved_on_http_error(self):
        def get(url, accept="application/json"):
            raise urllib.error.HTTPError(url, 503, "unavailable", {}, io.BytesIO(b""))
        resolve._get = get
        r = self._discover(self._REF)
        self.assertEqual(r["status"], "unresolved")
        self.assertIn("HTTP 503", r["reason"])

    def test_rate_limit_not_fabrication(self):
        def get(url, accept="application/json"):
            raise urllib.error.HTTPError(url, 429, "rate limit", {}, io.BytesIO(b""))
        resolve._get = get
        r = self._discover(self._REF)
        self.assertEqual(r["status"], "unresolved")
        self.assertIn("NOT fabrication", r["reason"])

    def test_no_title_returns_unverified(self):
        ref = dict(self._REF, title=None, raw_entry="")
        r = self._discover(ref)
        self.assertEqual(r["status"], "unverified")
        self.assertIn("no usable title", r["reason"])

    def test_comma_in_title_does_not_break_filter(self):
        # OpenAlex parses commas as filter separators; a title with commas must
        # not be split into bogus filter clauses.
        ref = dict(
            self._REF,
            title="Attention, memory, and reasoning",
            raw_entry="Vaswani A. Attention, memory, and reasoning. NeurIPS. 2017.",
        )
        captured = {}

        def get(url, accept="application/json"):
            captured["url"] = url
            return 200, self._oa_response("Attention, memory, and reasoning",
                                          doi="10.1000/x")
        resolve._get = get
        self._discover(ref)
        from urllib.parse import urlparse, parse_qs
        filt = parse_qs(urlparse(captured["url"]).query)["filter"][0]
        # The whole title survives as a single title.search clause (commas gone).
        self.assertIn("title.search:Attention memory and reasoning", filt)
        self.assertNotIn("Attention,", filt)

    def test_question_mark_in_title_is_not_sent_as_filter_syntax(self):
        ref = dict(
            self._REF,
            title="Can machines think? A review",
            raw_entry="Turing A. Can machines think? A review. 2017.",
        )
        original_ref = dict(ref)
        captured = {}

        def get(url, accept="application/json"):
            captured["url"] = url
            return 200, self._oa_response(
                "Can machines think? A review",
                doi="10.1000/question",
            )

        resolve._get = get
        self._discover(ref)
        from urllib.parse import parse_qs, urlparse
        filt = parse_qs(urlparse(captured["url"]).query)["filter"][0]
        self.assertIn("title.search:Can machines think A review", filt)
        self.assertNotIn("?", filt)
        self.assertEqual(ref, original_ref)

    def test_openalex_comma_inverted_author_names_keep_family_role_safe(self):
        from core.resolve.matching.profiles import _metadata_match_profile
        from core.resolve.providers._openalex import work_result

        title = "Applied graph learning systems"
        raw_entry = (
            "@inproceedings{r, author = {Rae-Min Stone}, "
            "booktitle = {NeurIPS}, title = {Applied graph learning systems}, "
            "year = {2024},}"
        )
        cases = (
            ("Rae-Min Stone", "Stone", "Stone", True, None),
            ("Stone, Rae-Min", "Stone", "Stone", True, None),
            ("Stone, R.", "Stone", "Stone", True, None),
            ("Stone, Rae M.", "Stone", "Stone", True, None),
            ("de la Cruz, María-Elena", "de la Cruz", "de la Cruz", True, None),
            (
                "Müller-Lüdenscheidt, Ana",
                "Müller-Lüdenscheidt",
                "Müller-Lüdenscheidt",
                True,
                None,
            ),
            # A matching given-name token must not stand in for the cited family.
            ("Smythe, Jordan", "Jordan", "Smythe", False, None),
            ("Smythe, Jane", "Stone", "Smythe", False, None),
            # Ambiguous suffix, multi-comma, and organizational forms are not
            # personal-name evidence for a family field.
            ("Smith, Jr., Alex", "Smith", None, False, None),
            ("Smith Jr., Alex", "Smith", None, False, None),
            ("Smith, Alex Jr.", "Smith", None, False, None),
            ("Smith, Junior", "Smith", None, False, None),
            ("Smith, Senior", "Smith", None, False, None),
            ("Taylor, Inc", "Taylor", None, False, None),
            ("Taylor, LLC", "Taylor", None, False, None),
            ("Acme, GmbH", "Acme", None, False, None),
            ("John Stone, Editor", "John", None, False, None),
            ("John Stone, Co-Editor", "John", None, False, None),
            ("John Stone, Co‑Editor", "John", None, False, None),
            ("John Stone, Junior", "John", None, False, None),
            ("John Stone, Translator", "John", None, False, None),
            (", Rae-Min", "Stone", None, False, None),
            ("Stone, ", "Stone", None, False, None),
            ("Stone,, Rae-Min", "Stone", None, False, None),
            (
                "Department of Physics, University of Example",
                "Physics",
                None,
                False,
                None,
            ),
            ("Stone, Rae-Min", "Stone", None, False, "institution"),
        )
        for (
            display_name,
            cited_family,
            expected_family,
            expected_match,
            author_type,
        ) in cases:
            with self.subTest(display_name=display_name, cited_family=cited_family):
                author = {"display_name": display_name}
                if author_type is not None:
                    author["type"] = author_type
                record = {
                    "title": title,
                    "publication_year": 2024,
                    "authorships": [{"author": author}],
                    "primary_location": {
                        "source": {
                            "display_name": (
                                "International Conference on Machine Learning"
                            ),
                            "type": "conference",
                        },
                    },
                }
                ref = {
                    "title": title,
                    "first_author": cited_family,
                    "year": 2024,
                    "venue": "NeurIPS",
                    "raw_entry": raw_entry,
                }
                projected = work_result._to_crossref_like(record)
                expected_authors = (
                    [] if expected_family is None else [{"family": expected_family}]
                )
                self.assertEqual(projected["author"], expected_authors)
                profile = _metadata_match_profile(
                    ref, projected, record["title"]
                )
                self.assertEqual(profile["author_match"], expected_match)
                self.assertEqual(profile["title_overlap"], 1.0)
                self.assertTrue(profile["year_match"])
                self.assertEqual(
                    profile["matched_venue"],
                    "International Conference on Machine Learning",
                )
                self.assertEqual(profile["venue_overlap"], 0.25)
                self.assertEqual(
                    work_result._matched_bibliography(record)["matched_authors"],
                    [" ".join(display_name.split())],
                )
                self.assertEqual(
                    record["authorships"][0]["author"]["display_name"],
                    display_name,
                )


class TestResolveResultHelpers(unittest.TestCase):
    """_result_title_overlap / _result_has_fulltext: read overlap and fulltext
    presence from a resolver result. Regression guard for the step-4 OpenAlex
    override, which must read title overlap from the nested ``metadata_match``
    (not a top-level key) and treat "application/pdf" (Crossref MIME), "pdf"
    (OpenAlex), and "text/plain" as usable fulltext links."""

    def test_title_overlap_read_from_metadata_match(self):
        res = {"status": "resolved", "metadata_match": {"title_overlap": 0.73}}
        self.assertEqual(resolve._result_title_overlap(res), 0.73)

    def test_title_overlap_absent_is_zero(self):
        # No top-level title_overlap key exists on resolver results — the old code
        # read result.get("title_overlap") and silently got 0 for every result.
        self.assertEqual(resolve._result_title_overlap({"status": "resolved"}), 0.0)
        self.assertEqual(resolve._result_title_overlap(None), 0.0)

    def test_title_overlap_non_numeric_is_zero(self):
        res = {"metadata_match": {"title_overlap": None}}
        self.assertEqual(resolve._result_title_overlap(res), 0.0)

    def test_has_fulltext_accepts_openalex_pdf_tag(self):
        res = {"fulltext_links": [{"url": "x", "content_type": "pdf"}]}
        self.assertTrue(resolve._result_has_fulltext(res))

    def test_has_fulltext_accepts_crossref_mime(self):
        res = {"fulltext_links": [{"url": "x", "content_type": "application/pdf"}]}
        self.assertTrue(resolve._result_has_fulltext(res))

    def test_has_fulltext_accepts_text_plain(self):
        res = {"fulltext_links": [{"url": "x", "content_type": "text/plain"}]}
        self.assertTrue(resolve._result_has_fulltext(res))

    def test_has_fulltext_false_for_doi_only(self):
        res = {"fulltext_links": [{"url": "x", "content_type": "doi"}]}
        self.assertFalse(resolve._result_has_fulltext(res))
        self.assertFalse(resolve._result_has_fulltext({}))
        self.assertFalse(resolve._result_has_fulltext(None))

    def test_promote_validated_identifier_checks_whichra_and_handle_before_exact_crossref(self):
        result = {
            "status": "resolved",
            "via": "crossref_metadata",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "matched_title": "Attention is all you need",
            "metadata_match": {"title_overlap": 0.95, "score": 0.95},
            "fulltext_links": [{"url": "https://doi.org/10.1000/test", "content_type": "doi"}],
        }
        attempts = []
        crossref_module = resolve._resolver_registry()["crossref_metadata"]
        saved_resolve_doi = getattr(crossref_module, "resolve_doi", None)
        saved_get = resolve._get
        call_order = []
        crossref_module.resolve_doi = lambda doi, **_kwargs: (
            call_order.append("crossref") or {"status": "not_found", "reason": "404"}
        )

        def get(url, accept="application/json"):
            del accept
            parsed = urllib.parse.urlsplit(url)
            path = urllib.parse.unquote(parsed.path)
            if parsed.hostname == "doi.org" and path == "/doiRA/10.1000/test":
                call_order.append("agency")
                return 200, json.dumps([{"DOI": "10.1000/test", "RA": "Unknown"}])
            if parsed.hostname == "doi.org" and path == "/api/handles/10.1000/test":
                call_order.append("handle")
                return 200, json.dumps({
                    "responseCode": 1, "handle": "10.1000/test",
                })
            raise AssertionError(f"unexpected DOI authority request: {url}")

        resolve._get = get
        try:
            with mock.patch.object(
                datacite, "validate_doi", return_value={"status": "not_found"}
            ) as validate_datacite:
                out = resolve._promote_validated_identifier({}, result, attempts)
        finally:
            crossref_module.resolve_doi = saved_resolve_doi
            resolve._get = saved_get
        validate_datacite.assert_called_once_with("10.1000/test")
        self.assertEqual(call_order, ["agency", "handle", "crossref"])
        self.assertEqual(out["resolution_basis"], "metadata_search")
        self.assertNotIn("resolved_identifier", out)
        self.assertEqual(
            [attempt.get("via") for attempt in attempts],
            [
                "identifier_authority:doi.org",
                "identifier_authority:doi.org",
                "identifier_validation:crossref",
                "identifier_validation:datacite",
            ],
        )
        self.assertEqual(attempts[0]["identifiers"]["doi"], "10.1000/test")
        self.assertEqual(attempts[1]["identifiers"]["doi"], "10.1000/test")
        self.assertEqual(attempts[0]["record_id"], resolve._doi_registration_agency_url("10.1000/test"))
        self.assertIs(attempts[0].get("enrichment_only"), True)
        self.assertEqual(attempts[1]["record_id"], resolve._doi_handle_url("10.1000/test"))
        self.assertEqual(attempts[1]["provider_via"], "doi.org")
        self.assertEqual(attempts[2]["identifier_value"], "10.1000/test")

    def test_promote_validated_identifier_reuses_completed_exact_metadata_validation(self):
        result = {
            "status": "resolved",
            "via": "crossref_metadata",
            "resolution_basis": "metadata_search",
            "matched_title": "Attention is all you need",
            "metadata_match": {"title_overlap": 0.95, "score": 0.95},
            "fulltext_links": [{"url": "https://doi.org/10.1000/test", "content_type": "doi"}],
        }
        attempts = []
        crossref_module = resolve._resolver_registry()["crossref_metadata"]
        saved_resolve_doi = getattr(crossref_module, "resolve_doi", None)
        saved_get = resolve._get
        calls = {"crossref": 0, "whichra": 0, "handle": 0}

        def crossref(doi, **_kwargs):
            calls["crossref"] += 1
            return {"status": "not_found", "reason": "404"}

        crossref_module.resolve_doi = crossref

        def get(url, accept="application/json"):
            del accept
            parsed = urllib.parse.urlsplit(url)
            path = urllib.parse.unquote(parsed.path)
            if parsed.hostname == "doi.org" and path == "/doiRA/10.1000/test":
                calls["whichra"] += 1
                return 200, json.dumps([{"DOI": "10.1000/test", "RA": "Unknown"}])
            if parsed.hostname == "doi.org" and path == "/api/handles/10.1000/test":
                calls["handle"] += 1
                return 200, json.dumps({
                    "responseCode": 1, "handle": "10.1000/test",
                })
            raise AssertionError(f"unexpected DOI authority request: {url}")

        resolve._get = get
        try:
            with mock.patch.object(
                datacite, "validate_doi", return_value={"status": "not_found"}
            ) as validate_datacite:
                first = resolve._promote_validated_identifier({}, result, attempts)
                second = resolve._promote_validated_identifier({}, first, attempts)
        finally:
            crossref_module.resolve_doi = saved_resolve_doi
            resolve._get = saved_get
        validate_datacite.assert_called_once_with("10.1000/test")
        self.assertEqual(second["resolution_basis"], "metadata_search")
        self.assertNotIn("resolved_identifier", second)
        self.assertEqual(calls, {"crossref": 1, "whichra": 1, "handle": 1})
        self.assertEqual(
            [(a.get("via"), a.get("status")) for a in attempts],
            [("identifier_authority:doi.org", "unresolved"),
             ("identifier_authority:doi.org", "resolved"),
             ("identifier_validation:crossref", "not_found"),
             ("identifier_validation:datacite", "not_found")],
        )
        self.assertEqual(
            [a.get("record_id") for a in attempts[:2]],
            [resolve._doi_registration_agency_url("10.1000/test"),
             resolve._doi_handle_url("10.1000/test")],
        )

    def test_old_handle_validation_attempt_does_not_skip_metadata_validation(self):
        result = {
            "status": "resolved",
            "resolution_basis": "metadata_search",
            "matched_title": "Attention is all you need",
            "metadata_match": {"title_overlap": 0.95, "score": 0.95},
            "fulltext_links": [{"url": "https://doi.org/10.1000/test", "content_type": "doi"}],
        }
        attempts = [{
            "via": "identifier_validation:doi.org",
            "status": "resolved",
            "identifier_type": "doi",
            "identifier_value": "10.1000/test",
        }]
        crossref_module = resolve._resolver_registry()["crossref_metadata"]
        saved_resolve_doi = crossref_module.resolve_doi
        saved_get = resolve._get
        calls = {"crossref": 0, "whichra": 0}
        crossref_module.resolve_doi = lambda doi, **_kwargs: (
            calls.__setitem__("crossref", calls["crossref"] + 1)
            or {"status": "not_found", "reason": "404"}
        )

        def get(url, accept="application/json"):
            del accept
            parsed = urllib.parse.urlsplit(url)
            path = urllib.parse.unquote(parsed.path)
            if parsed.hostname == "doi.org" and path == "/doiRA/10.1000/test":
                calls["whichra"] += 1
                return 200, json.dumps([{"DOI": "10.1000/test", "RA": "Crossref"}])
            raise AssertionError(f"unexpected DOI authority request: {url}")

        resolve._get = get
        try:
            with mock.patch.object(
                datacite, "validate_doi", return_value={"status": "not_found"}
            ) as validate_datacite:
                out = resolve._promote_validated_identifier({}, result, attempts)
        finally:
            crossref_module.resolve_doi = saved_resolve_doi
            resolve._get = saved_get
        self.assertEqual(out["resolution_basis"], "metadata_search")
        validate_datacite.assert_not_called()
        self.assertEqual(calls, {"crossref": 1, "whichra": 1})

    def test_prefer_metadata_candidate_allows_stronger_overlap_to_beat_title_faithful_current(self):
        ref = {
            "title": "Deep contextualized word representations",
            "raw_entry": "Peters M et al. Deep contextualized word representations. NAACL. 2018.",
        }
        current = {
            "status": "resolved",
            "via": "crossref_metadata",
            "matched_title": "Deep contextualized word representations for parsing",
            "metadata_match": {
                "title_overlap": 0.60,
                "score": 0.78,
                "author_match": True,
                "year_match": True,
            },
            "fulltext_links": [],
        }
        candidate = {
            "status": "resolved",
            "via": "openalex_search",
            "matched_title": "Deep contextualized word representation",
            "metadata_match": {
                "title_overlap": 0.75,
                "score": 0.82,
                "author_match": False,
                "year_match": False,
            },
            "fulltext_links": [{"url": "https://arxiv.org/pdf/1802.05365.pdf", "content_type": "pdf"}],
        }
        preferred = resolve._prefer_metadata_candidate(ref, current, candidate)
        self.assertIs(preferred, candidate)

    def test_prefer_plausible_year_candidate_recovers_from_metadata_conflict(self):
        ref = {
            "title": "A Deterministic Citation Resolver",
            "raw_entry": "A. Author. A Deterministic Citation Resolver. 2018.",
        }
        current = {
            "status": "unverified",
            "metadata_conflict": True,
        }
        candidate = {
            "status": "resolved",
            "via": "semantic_scholar_search",
            "matched_title": ref["title"],
            "metadata_match": {
                "author_match": True,
                "year_match": False,
                "year_mismatch_plausible": True,
            },
        }

        self.assertIs(resolve._prefer_metadata_candidate(ref, None, candidate), candidate)
        self.assertIs(resolve._prefer_metadata_candidate(ref, current, candidate), candidate)

        ligature_ref = {
            "title": "A Deterministic Citation ﬂow",
            "raw_entry": "A. Author. A Deterministic Citation ﬂow. 2018.",
        }
        ligature_candidate = {**candidate, "matched_title": "A Deterministic Citation flow"}
        self.assertIs(resolve._prefer_metadata_candidate(ligature_ref, current, ligature_candidate), ligature_candidate)

        for name, changes in (
            ("no_plausibility_flag", {"year_mismatch_plausible": False}),
            ("author_mismatch", {"author_match": False}),
        ):
            with self.subTest(name=name):
                controlled = {**candidate, "metadata_match": {**candidate["metadata_match"], **changes}}
                self.assertIs(resolve._prefer_metadata_candidate(ref, current, controlled), current)

        different_title = {**candidate, "matched_title": "A Different Article"}
        self.assertIs(resolve._prefer_metadata_candidate(ref, current, different_title), current)


class TestOpenAlexOverridesWeakCrossref(unittest.TestCase):
    """Step 4 in resolve(): a weakly-resolved Crossref metadata match must be
    overridden by a stronger OpenAlex result (e.g. one carrying an arXiv PDF).

    Regression test: before the fix this branch was dead because it read a
    non-existent top-level ``title_overlap`` (always 0) and compared
    content_type against "application/pdf" only, missing OpenAlex's "pdf" tag —
    so OpenAlex could never replace a Crossref "resolved"."""

    _REF = {
        "id": "ref-ov", "ref_number": 9, "doi": None, "pmid": None,
        "isbn": None, "url": None, "source_type": "article", "year": 2018,
        "raw_entry": "Peters M et al. Deep contextualized word representations. NAACL. 2018.",
        "title": "Deep contextualized word representations",
    }

    _WEAK_CROSSREF = {
        "status": "resolved", "via": "crossref_metadata",
        "matched_title": "Deep contextualized word representations for parsing",
        "abstract": None, "retracted": False, "reason": "metadata search match",
        "resolution_basis": "metadata_search", "existence_confidence": "medium",
        "metadata_match": {"title_overlap": 0.60, "score": 0.62},
        "fulltext_links": [{"url": "https://doi.org/10.18653/v1/n18-1202",
                            "content_type": "doi"}],
    }

    _STRONG_OPENALEX = {
        "status": "resolved", "via": "openalex_search",
        "matched_title": "Deep contextualized word representations",
        "abstract": "ELMo abstract.", "retracted": False,
        "reason": "OpenAlex title search match",
        "resolution_basis": "metadata_search", "existence_confidence": "medium",
        "metadata_match": {"title_overlap": 0.95, "score": 0.9},
        "fulltext_links": [
            {"url": "https://arxiv.org/pdf/1802.05365", "content_type": "pdf"},
            {"url": "https://doi.org/10.18653/v1/n18-1202", "content_type": "doi"},
        ],
    }

    _PATCHED = ("_get", "_europepmc")

    def setUp(self):
        self._saved = {name: getattr(resolve, name) for name in self._PATCHED}
        crossref_module = resolve._resolver_registry()["crossref_metadata"]
        self._saved_crossref = (
            getattr(crossref_module, "discover", None),
            getattr(crossref_module, "resolve_doi", None),
        )
        openalex_module = resolve._resolver_registry()["openalex_search"]
        self._saved_openalex = (openalex_module.supports, openalex_module.discover)

    def tearDown(self):
        for name, fn in self._saved.items():
            setattr(resolve, name, fn)
        crossref_module = resolve._resolver_registry()["crossref_metadata"]
        crossref_module.discover, crossref_module.resolve_doi = self._saved_crossref
        openalex_module = resolve._resolver_registry()["openalex_search"]
        openalex_module.supports, openalex_module.discover = self._saved_openalex

    def _stub_crossref_metadata(self, result):
        module = resolve._resolver_registry()["crossref_metadata"]
        if callable(result):
            module.discover = result
            return
        module.discover = lambda _ref: result

    def _stub_openalex_search(self, result):
        module = resolve._resolver_registry()["openalex_search"]
        module.supports = lambda _ref: True
        if callable(result):
            module.discover = result
            return
        module.discover = lambda _ref: result

    @staticmethod
    def _authority_get(url, accept="application/json"):
        doi = "10.18653/v1/n18-1202"
        if url.startswith("https://doi.org/api/handles/"):
            return 200, json.dumps({"responseCode": 1, "handle": doi})
        if url.startswith("https://doi.org/doiRA/"):
            return 200, json.dumps([{"DOI": doi, "RA": "Crossref"}])
        if f"api.crossref.org/works/{doi}" in url:
            return 200, json.dumps({"message": {
                "DOI": doi,
                "title": ["Deep contextualized word representations"],
                "author": [{"family": "Peters", "given": "Matthew"}],
                "issued": {"date-parts": [[2018]]},
                "type": "proceedings-article",
            }})
        return 200, "{}"

    def _patch(self):
        self._stub_crossref_metadata(lambda ref: dict(self._WEAK_CROSSREF))
        self._stub_openalex_search(lambda ref: dict(self._STRONG_OPENALEX))
        resolve._europepmc = lambda *a, **k: {
            "status": "unverified", "via": "europepmc", "reason": "no title match"}
        # Neutralise any incidental network call from enrichment.
        resolve._get = self._authority_get

    def test_openalex_pdf_overrides_weak_crossref(self):
        self._patch()
        out = resolve.resolve(self._REF)
        self.assertEqual(out["via"], "openalex_search")
        self.assertEqual(out["status"], "resolved")
        # The arXiv PDF link from OpenAlex is preserved on the final result.
        self.assertTrue(any(lk.get("content_type") == "pdf"
                            for lk in out.get("fulltext_links") or []))

    def test_strong_crossref_not_overridden(self):
        # When Crossref already has a strong title overlap (>= 0.85), step 4 must
        # not even run, leaving the Crossref result in place.
        strong_cr = dict(self._WEAK_CROSSREF,
                         matched_title="Deep contextualized word representations",
                         metadata_match={"title_overlap": 0.95, "score": 0.9})
        self._stub_crossref_metadata(lambda ref: dict(strong_cr))
        called = {"oa": False}

        def _oa(ref):
            called["oa"] = True
            return dict(self._STRONG_OPENALEX)
        self._stub_openalex_search(_oa)
        resolve._europepmc = lambda *a, **k: {
            "status": "unverified", "via": "europepmc", "reason": "no title match"}
        resolve._get = self._authority_get
        out = resolve.resolve(self._REF)
        self.assertEqual(out["via"], "crossref_metadata")
        self.assertFalse(called["oa"], "OpenAlex must not run for a strong Crossref match")

    def test_openalex_author_year_signal_can_override_weak_crossref_without_overlap(self):
        self._stub_crossref_metadata({
            "status": "resolved",
            "via": "crossref_metadata",
            "matched_title": "Memory networks for reasoning classroom activities",
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.28,
                "title_overlap": 0.286,
                "author_match": False,
                "year_match": False,
                "venue_overlap": None,
            },
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "fulltext_links": [{"url": "https://doi.org/10.1000/wrong", "content_type": "doi"}],
        })
        self._stub_openalex_search({
            "status": "resolved",
            "via": "openalex_search",
            "matched_title": "End-To-End Memory Networks",
            "reason": "OpenAlex title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.87,
                "title_overlap": None,
                "author_match": True,
                "year_match": True,
                "matched_year": 2015,
                "venue_overlap": None,
            },
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://arxiv.org/pdf/1503.08895.pdf", "content_type": "pdf"}],
        })
        resolve._europepmc = lambda *a, **k: {
            "status": "unverified", "via": "europepmc", "reason": "no title match"}
        resolve._get = lambda url, accept="application/json": (200, "{}")
        out = resolve.resolve({
            "id": "ref-memory-nets",
            "ref_number": 34,
            "doi": None,
            "pmid": None,
            "isbn": None,
            "url": None,
            "source_type": "article",
            "year": 2015,
            "raw_entry": "Sukhbaatar S, Szlam A, Weston J, Fergus R. End-to-end memory networks. In Advances in Neural Information Processing Systems. 2015.",
            "title": "End-to-end memory networks",
            "source_kind": "article_like",
        })
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "openalex_search")
        self.assertEqual(out["matched_title"], "End-To-End Memory Networks")


class TestGetRetry(unittest.TestCase):
    """_get retry loop: out of retries it re-raises the real failure instead of
    masking it behind a generic OSError, and it does not retry non-429 HTTP errors."""

    def setUp(self):
        self._saved_open = resolve.open_request
        self._saved_sleep = resolve.time.sleep
        self._saved_host_limiter = host_limiter.get_shared_limiter()
        resolve.time.sleep = lambda *a, **k: None  # keep the test fast
        host_limiter.set_shared_limiter(
            host_limiter.HostLimiter(
                rules={},
                default_rate=host_limiter.HostRate.per_second(1000.0),
                time_fn=resolve.time.monotonic,
                sleep_fn=resolve.time.sleep,
            )
        )

    def tearDown(self):
        resolve.open_request = self._saved_open
        resolve.time.sleep = self._saved_sleep
        host_limiter.set_shared_limiter(self._saved_host_limiter)

    def test_persistent_oserror_is_reraised_not_masked(self):
        def boom(req, timeout=None):
            raise OSError("boom-network")
        resolve.open_request = boom
        with self.assertRaises(OSError) as cm:
            resolve._get("https://api.openalex.org/works")
        self.assertIn("boom-network", str(cm.exception))

    def test_non_429_http_error_propagates_immediately(self):
        calls = {"n": 0}

        def boom(req, timeout=None):
            calls["n"] += 1
            raise urllib.error.HTTPError("http://x", 500, "err", {}, io.BytesIO(b""))
        resolve.open_request = boom
        with self.assertRaises(urllib.error.HTTPError) as cm:
            resolve._get("https://api.crossref.org/works")
        self.assertEqual(cm.exception.code, 500)
        self.assertEqual(calls["n"], 1)  # non-429 errors are not retried


class TestSemanticScholarDeferredEnrichment(unittest.TestCase):
    def test_optional_provider_defer_does_not_block_later_resolver_success(self):
        ref = {"id": "r1", "source_type": "article", "title": "Example", "raw_entry": "Example"}
        attempts, calls = [], []

        class Deferred:
            NAME = "semantic_scholar_search"
            def discover(self, _ref):
                calls.append("p")
                raise resolve._http.SemanticScholarCooldownDeferred(not_before=10)

        class Miss:
            NAME = "q"
            def discover(self, _ref):
                calls.append("q")
                return {"status": "unverified", "via": "q"}

        class Success:
            NAME = "r"
            def discover(self, _ref):
                calls.append("r")
                return {"status": "resolved", "via": "r", "matched_title": "Example"}

        with mock.patch.object(resolve, "_call_registry_resolver", side_effect=lambda module, item: module.discover(item)):
            result = resolve._run_optional_resolvers(
                ref, None, attempts, reason="weak", modules=[Deferred(), Miss(), Success()],
                discovery_only=True,
            )
        self.assertEqual(calls, ["p", "q", "r"])
        self.assertEqual(result["via"], "r")
        self.assertEqual([attempt["via"] for attempt in attempts], ["semantic_scholar_search", "q", "r"])

    def test_optional_provider_defer_does_not_block_discovery_tail_success(self):
        ref = {"id": "r1", "source_type": "article", "title": "Example", "raw_entry": "Example"}
        attempts, calls = [], []

        class Semantic:
            NAME = "semantic_scholar_search"

            def discover(self, _ref):
                calls.append("semantic")
                raise resolve._http.SemanticScholarCooldownDeferred(not_before=10)

        class Institutional:
            NAME = "institutional_search"

            def supports(self, _ref):
                return True

            def discover(self, _ref):
                calls.append("institutional")
                return {
                    "status": "resolved", "via": "institutional_search",
                    "matched_title": "Example", "resolution_basis": "canonical_source",
                    "existence_confidence": "high",
                }

        institutional = Institutional()
        with mock.patch.object(resolve, "_call_registry_resolver", side_effect=lambda module, item: module.discover(item)), \
             mock.patch.object(resolve, "_resolver_registry", return_value={"institutional_search": institutional}), \
             mock.patch.object(resolve.resolver_policy, "canonical_companion_modules", return_value=[]), \
             mock.patch.object(resolve, "_promote_validated_identifier", side_effect=lambda _r, value, _a: value), \
             mock.patch.object(resolve, "_abbreviated_title_guard", side_effect=lambda _r, value, _a: value):
            result = resolve._run_optional_resolvers(
                ref, None, attempts, reason="weak", modules=[Semantic()], discovery_only=True,
            )

        self.assertEqual(calls, ["semantic", "institutional"])
        self.assertEqual(result["via"], "institutional_search")
        self.assertEqual([attempt["via"] for attempt in attempts], [
            "semantic_scholar_search", "institutional_search",
        ])

    def test_discovery_tail_miss_is_not_replayed_after_provider_resume(self):
        ref = {"id": "r1", "source_type": "article", "title": "Example", "raw_entry": "Example"}
        attempts, calls = [], []

        class Semantic:
            NAME = "semantic_scholar_search"

            def discover(self, _ref):
                calls.append("semantic")
                if calls.count("semantic") == 1:
                    raise resolve._http.SemanticScholarCooldownDeferred(not_before=0)
                return {"status": "unverified", "via": "semantic_scholar_search", "reason": "not found"}

        class Institutional:
            NAME = "institutional_search"

            def supports(self, _ref):
                return True

            def discover(self, _ref):
                calls.append("institutional")
                return {"status": "unverified", "via": "institutional_search", "reason": "not found"}

        institutional = Institutional()
        with mock.patch.object(resolve, "_call_registry_resolver", side_effect=lambda module, item: module.discover(item)), \
             mock.patch.object(resolve, "_resolver_registry", return_value={"institutional_search": institutional}), \
             mock.patch.object(resolve.resolver_policy, "canonical_companion_modules", return_value=[]), \
             mock.patch.object(resolve, "_promote_validated_identifier", side_effect=lambda _r, value, _a: value), \
             mock.patch.object(resolve, "_abbreviated_title_guard", side_effect=lambda _r, value, _a: value), \
             mock.patch.object(resolve, "_genuine_author_conflict", return_value=False):
            with self.assertRaises(resolve.ProviderDeferredWork) as raised:
                resolve._run_optional_resolvers(
                    ref, None, attempts, reason="weak", modules=[Semantic()], discovery_only=True,
                )
            resumed = resolve.resume_semantic_scholar_cooldown(raised.exception)

        self.assertEqual(calls, ["semantic", "institutional", "semantic"])
        self.assertEqual(resumed["result"]["status"], "unresolved")

    def test_resume_keeps_pre_semantic_attempts_without_replay(self):
        ref = {"id": "r1", "source_type": "article", "doi": "10.1/example", "title": "Example"}
        result = {
            "status": "resolved", "via": "crossref_metadata", "matched_title": "Example",
            "resolution_basis": "metadata_search", "existence_confidence": "medium",
            "metadata_match": {"title_overlap": 1.0, "author_match": True},
        }
        attempts = []
        calls = {"epmc": 0, "semantic": 0, "after": 0}

        class Semantic:
            NAME = "semantic_scholar"
            def enrich(self, _ref):
                calls["semantic"] += 1
                if calls["semantic"] == 1:
                    raise resolve._http.SemanticScholarCooldownDeferred(not_before=0)
                return {"status": "resolved", "abstract": "A"}

        class After:
            NAME = "after"
            def enrich(self, _ref):
                calls["after"] += 1
                return None

        def epmc(*_args):
            calls["epmc"] += 1
            return {"status": "unverified"}

        with mock.patch.object(resolve, "_europepmc", side_effect=epmc), \
             mock.patch.object(resolve, "_pubmed_enrich", return_value=None), \
             mock.patch.object(resolve.resolver_modules, "resolve_enrichers", return_value=[Semantic(), After()]):
            with self.assertRaises(resolve._http.SemanticScholarCooldownDeferred) as raised:
                resolve._enrich_resolved_metadata(ref, result, attempts)
            self.assertEqual(calls, {"epmc": 1, "semantic": 1, "after": 1})
            resumed = resolve.resume_semantic_scholar_cooldown(raised.exception)

        self.assertEqual(calls, {"epmc": 1, "semantic": 2, "after": 1})
        self.assertEqual(resumed["abstract"], "A")

    def test_optional_continuation_retries_only_semantic_then_runs_tail_once(self):
        ref = {"id": "r1", "source_type": "article", "title": "Example", "raw_entry": "Example"}
        result = {"status": "unverified", "via": "openalex", "reason": "weak"}
        attempts = [{"via": "europepmc", "status": "unverified"}]
        calls = []

        class Semantic:
            NAME = "semantic_scholar_search"
            def supports(self, _ref): return True
            def discover(self, _ref):
                calls.append("semantic")
                if calls.count("semantic") == 1:
                    raise resolve._http.SemanticScholarCooldownDeferred(not_before=0)
                calls.append("http")
                return {"status": "resolved", "via": "semantic_scholar_search",
                        "matched_title": "Example", "resolution_basis": "metadata_search"}

        class Tail:
            NAME = "tail"
            def supports(self, _ref): return True
            def discover(self, _ref):
                calls.append("tail")
                return None

        semantic, tail = Semantic(), Tail()
        with mock.patch.object(resolve, "_call_registry_resolver", side_effect=lambda module, item: module.discover(item)), \
             mock.patch.object(resolve, "_resolver_registry", return_value={}), \
             mock.patch.object(resolve.resolver_policy, "canonical_companion_modules", return_value=[tail]), \
             mock.patch.object(resolve, "_promote_validated_identifier", side_effect=lambda _r, value, _a: value), \
             mock.patch.object(resolve, "_abbreviated_title_guard", side_effect=lambda _r, value, _a: value), \
             mock.patch.object(resolve, "_genuine_author_conflict", return_value=False):
            with self.assertRaises(resolve._http.SemanticScholarCooldownDeferred) as raised:
                resolve._run_optional_resolvers(
                    ref, result, attempts, reason="weak", modules=[semantic], discovery_only=True,
                )
            self.assertEqual(calls, ["semantic"])
            resumed = resolve.resume_semantic_scholar_cooldown(raised.exception)

        self.assertEqual(calls, ["semantic", "semantic", "http", "tail"])
        self.assertEqual([a["via"] for a in attempts], [
            "europepmc", "semantic_scholar_search", "semantic_scholar_search",
        ])
        self.assertEqual(resumed["result"]["via"], "semantic_scholar_search")

    def test_optional_tail_is_equivalent_in_normal_and_resumed_paths(self):
        ref = {"id": "r1", "source_type": "article", "title": "Example", "raw_entry": "Example"}
        initial = {"status": "unverified", "via": "openalex", "reason": "weak"}

        class Semantic:
            NAME = "semantic_scholar_search"

            def __init__(self, defer):
                self.defer = defer
                self.calls = 0

            def discover(self, _ref):
                self.calls += 1
                if self.defer and self.calls == 1:
                    raise resolve._http.SemanticScholarCooldownDeferred(not_before=0)
                return {
                    "status": "resolved", "via": "semantic_scholar_search",
                    "matched_title": "Example", "resolution_basis": "metadata_search",
                }

        class Tail:
            NAME = "tail"

            def discover(self, _ref):
                return None

        def run(defer):
            semantic = Semantic(defer)
            attempts = [{"via": "europepmc", "status": "unverified"}]
            with mock.patch.object(resolve, "_call_registry_resolver", side_effect=lambda module, item: module.discover(item)), \
                 mock.patch.object(resolve, "_resolver_registry", return_value={}), \
                 mock.patch.object(resolve.resolver_policy, "canonical_companion_modules", return_value=[Tail()]), \
                 mock.patch.object(resolve, "_promote_validated_identifier", side_effect=lambda _r, value, _a: value), \
                 mock.patch.object(resolve, "_abbreviated_title_guard", side_effect=lambda _r, value, _a: value), \
                 mock.patch.object(resolve, "_genuine_author_conflict", return_value=False):
                try:
                    result = resolve._run_optional_resolvers(
                        ref, dict(initial), attempts, reason="weak", modules=[semantic],
                        discovery_only=True,
                    )
                    return resolve._complete_discovery_after_optional(
                        ref, result, attempts, discovery_only=True,
                    )
                except resolve._http.SemanticScholarCooldownDeferred as deferred:
                    return resolve.resume_semantic_scholar_cooldown(deferred)

        baseline, deferred = run(defer=False), run(defer=True)
        self.assertEqual(baseline["result"], deferred["result"])
        self.assertEqual(deferred["attempts"][1]["reason"], "rate_limit_deferred (no request sent)")

    def test_two_provider_defers_share_one_reference_work_and_audit_both(self):
        ref = {"id": "r1", "source_type": "article", "title": "Example", "raw_entry": "Example"}
        attempts = []

        class P:
            NAME = "p"
            def discover(self, _ref):
                raise resolve._http.ProviderCooldownDeferred(not_before=2, provider="p")

        class Q:
            NAME = "q"
            def discover(self, _ref):
                raise resolve._http.ProviderCooldownDeferred(not_before=3, provider="q")

        with mock.patch.object(resolve, "_call_registry_resolver", side_effect=lambda module, item: module.discover(item)), \
             mock.patch.object(resolve, "_resolver_registry", return_value={}), \
             mock.patch.object(resolve.resolver_policy, "canonical_companion_modules", return_value=[]):
            with self.assertRaises(resolve.ProviderDeferredWork) as raised:
                resolve._run_optional_resolvers(
                    ref, None, attempts, reason="weak", modules=[P(), Q()], discovery_only=True,
                )
        self.assertEqual(raised.exception.providers(), ("p", "q"))
        self.assertEqual([a["reason"] for a in attempts], [
            "rate_limit_deferred (no request sent)", "rate_limit_deferred (no request sent)",
        ])

    def test_resumed_enrichment_fulltext_cancels_deferred_sibling(self):
        ref = {
            "id": "r1", "source_type": "article", "doi": "10.1/example",
            "title": "Example", "raw_entry": "Example",
        }
        result = {
            "status": "resolved", "via": "crossref_metadata",
            "matched_title": "Example", "abstract": "A",
            "resolution_basis": "metadata_search", "existence_confidence": "medium",
            "metadata_match": {"title_overlap": 1.0, "author_match": True},
        }

        class P:
            NAME = "p"
            calls = 0

            def enrich(self, _ref):
                self.calls += 1
                if self.calls == 1:
                    raise resolve._http.ProviderCooldownDeferred(not_before=0, provider="p")
                return {
                    "status": "resolved",
                    "fulltext_links": [{
                        "url": "https://example.org/paper.pdf",
                        "content_type": "pdf", "availability": "GREEN",
                    }],
                }

        class Q:
            NAME = "q"
            calls = 0

            def enrich(self, _ref):
                self.calls += 1
                raise resolve._http.ProviderCooldownDeferred(not_before=0, provider="q")

        p, q = P(), Q()
        with mock.patch.object(resolve, "_europepmc", return_value={"status": "unverified"}), \
             mock.patch.object(resolve, "_pubmed_enrich", return_value=None), \
             mock.patch.object(resolve.resolver_modules, "resolve_enrichers", return_value=[p, q]):
            with self.assertRaises(resolve.ProviderDeferredWork) as raised:
                resolve._enrich_resolved_metadata(ref, result, [])
            resumed = resolve.resume_semantic_scholar_cooldown(raised.exception, "p")

        self.assertTrue(raised.exception.terminal)
        self.assertEqual((p.calls, q.calls), (2, 1))
        self.assertTrue(resumed.get("auxiliary_fulltext_links"))


class TestHostCooldown(unittest.TestCase):
    """A 429 sets a host-wide cooldown so other requests to the same host wait."""

    def setUp(self):
        self._saved_open = resolve.open_request
        self._saved_sleep = resolve.time.sleep
        self._saved_monotonic = resolve.time.monotonic
        self._saved_host_limiter = host_limiter.get_shared_limiter()
        resolve._http.reset_response_memo()

    def tearDown(self):
        resolve.open_request = self._saved_open
        resolve.time.sleep = self._saved_sleep
        resolve.time.monotonic = self._saved_monotonic
        host_limiter.set_shared_limiter(self._saved_host_limiter)

    class _Resp:
        status = 200

        def read(self, size=-1):
            body = b"{}"
            offset = getattr(self, "_read_offset", 0)
            if size < 0:
                size = len(body) - offset
            end = min(len(body), offset + size)
            self._read_offset = end
            return body[offset:end]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def test_429_records_host_cooldown(self):
        """A first 429 with Retry-After=3 waits the 5 s baseline and records a cooldown at now+5."""
        mono = {"t": 100.0}
        sleeps = []
        calls = {"n": 0}

        def fake_open(req, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.HTTPError(
                    req.full_url, 429, "rate limit", {"Retry-After": "3"}, io.BytesIO(b""))
            return self._Resp()

        resolve.time.monotonic = lambda: mono["t"]
        resolve.time.sleep = lambda s: (sleeps.append(round(s, 3)), mono.__setitem__("t", mono["t"] + s))[0]
        resolve.open_request = fake_open
        host_limiter.set_shared_limiter(
            host_limiter.HostLimiter(
                rules={"openalex.org": host_limiter.HostRate.per_second(1000.0)},
                default_rate=host_limiter.HostRate.per_second(1000.0),
                time_fn=resolve.time.monotonic,
                sleep_fn=resolve.time.sleep,
            )
        )
        resolve._get("https://api.openalex.org/works")

        self.assertIn(5.0, sleeps)
        self.assertAlmostEqual(
            host_limiter.get_shared_limiter().cooldown_until("api.openalex.org"), 105.0, places=3)

    def test_active_cooldown_makes_request_wait(self):
        """A request to a host with an active cooldown waits it out first."""
        mono = {"t": 50.0}
        sleeps = []

        resolve.time.monotonic = lambda: mono["t"]
        resolve.time.sleep = lambda s: (sleeps.append(round(s, 3)), mono.__setitem__("t", mono["t"] + s))[0]
        resolve.open_request = lambda req, timeout=None: self._Resp()
        limiter = host_limiter.HostLimiter(
            rules={"openalex.org": host_limiter.HostRate.per_second(1000.0)},
            default_rate=host_limiter.HostRate.per_second(1000.0),
            time_fn=resolve.time.monotonic,
            sleep_fn=resolve.time.sleep,
        )
        limiter.cooldown("api.openalex.org", 5.0)
        host_limiter.set_shared_limiter(limiter)
        resolve._get("https://api.openalex.org/works")

        self.assertIn(5.0, sleeps)

    def test_preexisting_long_cooldown_fails_closed_without_waiting(self):
        mono = {"t": 0.0}
        sleeps = []

        resolve.time.monotonic = lambda: mono["t"]
        resolve.time.sleep = lambda s: (sleeps.append(round(s, 3)), mono.__setitem__("t", mono["t"] + s))[0]
        resolve.open_request = lambda req, timeout=None: self._Resp()
        limiter = host_limiter.HostLimiter(
            rules={"openalex.org": host_limiter.HostRate.per_second(1000.0)},
            default_rate=host_limiter.HostRate.per_second(1000.0),
            time_fn=resolve.time.monotonic,
            sleep_fn=resolve.time.sleep,
        )
        limiter.cooldown("api.openalex.org", 300.0)
        limiter.report_success("api.openalex.org")
        limiter.report_success("api.openalex.org")
        host_limiter.set_shared_limiter(limiter)

        with self.assertRaises(host_limiter.HostCooldownExceeded) as raised:
            resolve._get("https://api.openalex.org/works")

        self.assertEqual(sleeps, [])
        self.assertEqual(resolve._http.error_category(raised.exception), "rate_limit")
        snapshot = limiter.snapshot()["api.openalex.org"]
        self.assertAlmostEqual(snapshot["cooldown_until"], 300.0, places=3)
        self.assertAlmostEqual(snapshot["learned_seconds"], 300.0, places=3)

    def test_resolve_keeps_server_cooldown_and_caps_aggregate_wait(self):
        mono = {"t": 0.0}
        sleeps = []
        calls = {"n": 0}

        def fake_open(req, timeout=None):
            calls["n"] += 1
            raise urllib.error.HTTPError(
                req.full_url, 429, "rate limit", {"Retry-After": "3"}, io.BytesIO(b""))

        resolve.time.monotonic = lambda: mono["t"]
        resolve.time.sleep = lambda s: (sleeps.append(round(s, 3)), mono.__setitem__("t", mono["t"] + s))[0]
        resolve.open_request = fake_open
        limiter = host_limiter.HostLimiter(
            rules={"openalex.org": host_limiter.HostRate.per_second(1000.0)},
            default_rate=host_limiter.HostRate.per_second(1000.0),
            time_fn=resolve.time.monotonic,
            sleep_fn=resolve.time.sleep,
        )
        host_limiter.set_shared_limiter(limiter)

        with self.assertRaises(urllib.error.HTTPError) as raised:
            resolve._get("https://api.openalex.org/works")

        self.assertEqual(raised.exception.code, 429)
        self.assertLessEqual(sum(sleeps), resolve._http.MAX_LIMITER_WAIT_SECONDS)
        self.assertEqual(sleeps, [5.0])
        self.assertAlmostEqual(limiter.cooldown_until("api.openalex.org"), 15.0, places=3)

    def test_s2_get_preserves_cooldown_after_audited_429_without_second_io(self):
        calls, audit = [], []
        limiter = host_limiter.HostLimiter(
            rules={"api.semanticscholar.org": host_limiter.HostRate.per_second(1000)},
            default_rate=host_limiter.HostRate.per_second(1000),
        )
        host_limiter.set_shared_limiter(limiter)

        def fake_open(req, timeout=None):
            calls.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, 429, "rate limit", {"Retry-After": "60"}, io.BytesIO())

        resolve.open_request = fake_open
        with mock.patch.object(resolve._http._transport_telemetry, "record_attempt", side_effect=lambda **kw: audit.append(kw)):
            with resolve._http.provider_failure_scope():
                with self.assertRaises(host_limiter.HostCooldownExceeded) as admission:
                    resolve._get(
                        "https://api.semanticscholar.org/graph/v1/paper/search",
                        preserve_cooldown_after_429=True,
                    )
                from core.resolve.providers import semantic_scholar
                with self.assertRaises(resolve._http.SemanticScholarCooldownDeferred) as deferred:
                    semantic_scholar._raise_if_preflight_cooldown(admission.exception)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["status"], 429)
        self.assertEqual(admission.exception.physical_429_count, 1)
        self.assertEqual(deferred.exception.physical_429_count, 1)
        self.assertEqual(len(admission.exception.physical_429_tokens), 1)
        self.assertEqual(
            deferred.exception.physical_429_tokens,
            admission.exception.physical_429_tokens,
        )

    def test_recovery_probe_limits_target_get_and_post_but_not_other_provider(self):
        from core.resolve import providers as resolver_modules

        calls = []
        limiter = host_limiter.HostLimiter(
            rules={"api.example.test": host_limiter.HostRate.per_second(1000.0)},
            default_rate=host_limiter.HostRate.per_second(1000.0),
        )
        host_limiter.set_shared_limiter(limiter)

        def fake_open(req, timeout=None):
            calls.append((req.get_method(), req.full_url))
            return self._Resp()

        resolve.open_request = fake_open

        def other_discover(_ref):
            resolve._get("https://api.example.test/other")
            return {"status": "unverified", "via": "other"}

        def target_discover(_ref):
            resolve._get("https://api.example.test/target")
            resolve._post_json("https://api.example.test/target", {"ok": True})
            return {"status": "unverified", "via": "target"}

        other_module = SimpleNamespace(
            NAME="other", RESOLVE_NAME="other", supports=lambda _ref: True,
            discover=other_discover,
        )
        target_module = SimpleNamespace(
            NAME="target", RESOLVE_NAME="target", supports=lambda _ref: True,
            discover=target_discover,
        )
        with resolve._http.provider_recovery_probe(target_module) as probe:
            resolver_modules.call_resolver(other_module, {})
            self.assertEqual(probe.physical_requests, 0)
            self.assertFalse(probe.completed_2xx)
            resolver_modules.call_resolver(target_module, {})

        self.assertEqual(len(calls), 2)
        self.assertEqual(probe.physical_requests, 1)
        self.assertTrue(probe.completed_2xx)

    def test_recovery_probe_429_is_one_physical_request_and_not_recovery(self):
        from core.resolve import providers as resolver_modules

        mono = {"t": 0.0}
        calls = []

        def fake_open(req, timeout=None):
            calls.append(req.full_url)
            raise urllib.error.HTTPError(
                req.full_url, 429, "rate limit", {"Retry-After": "30"}, io.BytesIO(b""))

        resolve.time.monotonic = lambda: mono["t"]
        resolve.time.sleep = lambda seconds: mono.__setitem__("t", mono["t"] + seconds)
        resolve.open_request = fake_open
        limiter = host_limiter.HostLimiter(
            rules={"api.example.test": host_limiter.HostRate.per_second(1000.0)},
            default_rate=host_limiter.HostRate.per_second(1000.0),
            time_fn=resolve.time.monotonic,
            sleep_fn=resolve.time.sleep,
        )
        host_limiter.set_shared_limiter(limiter)

        module = SimpleNamespace(
            NAME="target", RESOLVE_NAME="target", supports=lambda _ref: True,
            discover=lambda _ref: resolve._get("https://api.example.test/limited"),
        )
        with resolve._http.provider_recovery_probe(module) as probe:
            result = resolver_modules.call_resolver(module, {})

        self.assertEqual(result["error_type"], "rate_limit")
        self.assertEqual(calls, ["https://api.example.test/limited"])
        self.assertEqual(probe.physical_requests, 1)
        self.assertFalse(probe.completed_2xx)
        self.assertEqual(limiter.cooldown_until("api.example.test"), 30.0)

    def test_discovery_finalization_binds_module_for_initial_registry_enrichment(self):
        from core.resolve import providers as resolver_modules

        calls = []

        def fake_open(req, timeout=None):
            calls.append(req.full_url)
            return self._Resp()

        module = SimpleNamespace(NAME="target", RESOLVE_NAME="target")
        module.supports = lambda _ref: True
        module.discover = lambda _ref: {
            "status": "resolved", "via": "target", "matched_title": "Example",
            "resolution_basis": "metadata_search", "existence_confidence": "medium",
        }

        def enrich(_ref):
            status, _body = resolve._get("https://api.example.test/enrich")
            self.assertEqual(status, 200)
            return {"status": "resolved", "abstract": "A"}

        module.enrich = enrich
        ref = {"id": "r1", "source_type": "article", "title": "Example", "raw_entry": "Example"}
        with mock.patch.object(resolve, "open_request", side_effect=fake_open), \
             mock.patch.object(resolve, "_europepmc", return_value={"status": "unverified"}), \
             mock.patch.object(resolve, "_pubmed_enrich", return_value=None), \
             mock.patch.object(resolver_modules, "resolve_enrichers", return_value=[module]):
            with resolve._http.provider_recovery_probe(module) as probe:
                discovered = resolver_modules.call_resolver(module, ref)
                finalized = resolve._finalize_resolution(ref, discovered, [])

        self.assertEqual(calls, ["https://api.example.test/enrich"])
        self.assertEqual(probe.physical_requests, 1)
        self.assertTrue(probe.completed_2xx)
        self.assertIsInstance(finalized, dict)

    def test_s2_post_preserves_cooldown_after_audited_429_without_second_io(self):
        calls, audit = [], []
        limiter = host_limiter.HostLimiter(
            rules={"api.semanticscholar.org": host_limiter.HostRate.per_second(1000)},
            default_rate=host_limiter.HostRate.per_second(1000),
        )
        host_limiter.set_shared_limiter(limiter)

        def fake_open(req, timeout=None):
            calls.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, 429, "rate limit", {"Retry-After": "60"}, io.BytesIO())

        resolve.open_request = fake_open
        with mock.patch.object(resolve._http._transport_telemetry, "record_attempt", side_effect=lambda **kw: audit.append(kw)):
            with self.assertRaises(host_limiter.HostCooldownExceeded):
                resolve._post_json(
                    "https://api.semanticscholar.org/graph/v1/paper/batch", {"ids": []},
                    preserve_cooldown_after_429=True,
                )
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["status"], 429)

    def test_retry_after_300_is_not_shortened_by_resolve_budget(self):
        mono = {"t": 0.0}
        sleeps = []

        def fake_open(req, timeout=None):
            raise urllib.error.HTTPError(
                req.full_url, 429, "rate limit", {"Retry-After": "300"}, io.BytesIO(b""))

        resolve.time.monotonic = lambda: mono["t"]
        resolve.time.sleep = lambda s: (sleeps.append(round(s, 3)), mono.__setitem__("t", mono["t"] + s))[0]
        resolve.open_request = fake_open
        limiter = host_limiter.HostLimiter(
            rules={"openalex.org": host_limiter.HostRate.per_second(1000.0)},
            default_rate=host_limiter.HostRate.per_second(1000.0),
            time_fn=resolve.time.monotonic,
            sleep_fn=resolve.time.sleep,
        )
        host_limiter.set_shared_limiter(limiter)

        with self.assertRaises(urllib.error.HTTPError):
            resolve._get("https://api.openalex.org/works")

        self.assertEqual(sleeps, [])
        self.assertAlmostEqual(limiter.cooldown_until("api.openalex.org"), 300.0, places=3)

    def test_limiter_budget_does_not_mask_itself_with_an_earlier_non_429(self):
        mono = {"t": 0.0}
        sleeps = []

        def fake_sleep(seconds):
            sleeps.append(round(seconds, 3))
            mono["t"] += seconds

        limiter = host_limiter.HostLimiter(
            rules={"openalex.org": host_limiter.HostRate.per_second(1000.0)},
            default_rate=host_limiter.HostRate.per_second(1000.0),
            time_fn=lambda: mono["t"],
            sleep_fn=fake_sleep,
        )

        def fake_open(req, timeout=None):
            limiter.cooldown("api.openalex.org", 300.0)
            raise urllib.error.HTTPError(
                req.full_url, 503, "unavailable", {}, io.BytesIO(b""))

        resolve.time.monotonic = lambda: mono["t"]
        resolve.time.sleep = fake_sleep
        resolve.open_request = fake_open
        host_limiter.set_shared_limiter(limiter)

        with self.assertRaises(host_limiter.HostCooldownExceeded) as raised:
            resolve._get("https://api.openalex.org/works")

        self.assertEqual(sleeps, [1.0])
        self.assertEqual(resolve._http.error_category(raised.exception), "rate_limit")

    def test_get_accepts_extra_headers(self):
        captured = {}

        class Resp:
            status = 200

            def read(self, size=-1):
                body = b"{}"
                offset = getattr(self, "_read_offset", 0)
                if size < 0:
                    size = len(body) - offset
                end = min(len(body), offset + size)
                self._read_offset = end
                return body[offset:end]

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        def fake_open(req, timeout=None):
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            return Resp()

        resolve.open_request = fake_open
        resolve._get(
            "https://api.semanticscholar.org/graph/v1/paper/search",
            headers_extra={"x-api-key": "s2-test-key"},
        )
        self.assertEqual(captured["headers"]["x-api-key"], "s2-test-key")

    def test_result_has_pdf_accepts_short_and_mime_content_types(self):
        self.assertTrue(resolve._result_has_pdf({
            "fulltext_links": [{"url": "https://example.org/paper.pdf", "content_type": "pdf"}]
        }))
        self.assertTrue(resolve._result_has_pdf({
            "fulltext_links": [{"url": "https://example.org/paper.pdf", "content_type": "application/pdf"}]
        }))
class TestSemanticScholarSearch(unittest.TestCase):
    def setUp(self):
        self._saved_get = resolve._get
        self._saved_key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY")

    def tearDown(self):
        resolve._get = self._saved_get
        if self._saved_key is None:
            os.environ.pop("SEMANTIC_SCHOLAR_API_KEY", None)
        else:
            os.environ["SEMANTIC_SCHOLAR_API_KEY"] = self._saved_key

    _REF = {
        "id": "ref-s2", "ref_number": 6, "doi": None, "pmid": None,
        "isbn": None, "url": None, "source_type": "article", "year": 2017,
        "raw_entry": "Vaswani A. Attention is all you need. NeurIPS. 2017.",
        "title": "Attention is all you need",
    }

    def _discover(self, ref):
        return resolve._resolver_registry()["semantic_scholar_search"].discover(ref)

    def test_search_uses_api_key_and_resolves(self):
        os.environ["SEMANTIC_SCHOLAR_API_KEY"] = "s2-test-key"
        captured = {}

        def get(url, accept="application/json", **kwargs):
            captured["headers"] = kwargs.get("headers_extra") or {}
            return 200, json.dumps({
                "title": "Attention Is All You Need",
                "abstract": "Transformer abstract.",
                "year": 2017,
                "venue": "NeurIPS",
                "authors": [{"name": "Ashish Vaswani"}],
                "externalIds": {"DOI": "10.48550/arXiv.1706.03762"},
                "openAccessPdf": {"url": "https://arxiv.org/pdf/1706.03762.pdf", "status": "GREEN"},
                "isOpenAccess": True,
                "publicationTypes": ["Conference"],
            })

        resolve._get = get
        r = self._discover(self._REF)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "semantic_scholar_search")
        self.assertEqual(captured["headers"]["x-api-key"], "s2-test-key")
        self.assertTrue(any(l.get("content_type") == "pdf" for l in r["fulltext_links"]))

    def test_search_is_skipped_without_key(self):
        os.environ.pop("SEMANTIC_SCHOLAR_API_KEY", None)
        self.assertIsNone(self._discover(self._REF))


class TestLensSearch(unittest.TestCase):
    def setUp(self):
        self._saved_post = resolve._post_json
        self._saved_key = os.environ.get("LENS_API_KEY")

    def tearDown(self):
        resolve._post_json = self._saved_post
        if self._saved_key is None:
            os.environ.pop("LENS_API_KEY", None)
        else:
            os.environ["LENS_API_KEY"] = self._saved_key

    _REF = {
        "id": "ref-lens", "ref_number": 7, "doi": None, "pmid": None,
        "isbn": None, "url": None, "source_type": "article", "year": 2017,
        "raw_entry": "Vaswani A. Attention is all you need. NeurIPS. 2017.",
        "title": "Attention is all you need",
    }

    def _discover(self, ref):
        return resolve._resolver_registry()["lens_search"].discover(ref)

    def test_search_uses_bearer_key_and_resolves(self):
        os.environ["LENS_API_KEY"] = "lens-test-key"
        captured = {}

        def post(url, payload, accept="application/json", headers_extra=None):
            captured["url"] = url
            captured["payload"] = payload
            captured["headers"] = headers_extra or {}
            return 200, json.dumps({
                "data": [{
                    "title": "Attention Is All You Need",
                    "abstract": "Transformer paper.",
                    "year_published": 2017,
                    "authors": [{"last_name": "Vaswani"}],
                    "source": {"title": "NeurIPS"},
                    "publication_type": "conference paper",
                    "external_ids": [{"type": "doi", "value": "10.48550/arXiv.1706.03762"}],
                    "open_access": {
                        "colour": "green",
                        "locations": [{"pdf_urls": ["https://arxiv.org/pdf/1706.03762.pdf"]}],
                    },
                    "source_urls": [],
                }]
            })

        resolve._post_json = post
        r = self._discover(self._REF)
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(r["via"], "lens_search")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer lens-test-key")
        self.assertEqual(captured["url"], "https://api.lens.org/scholarly/search")
        self.assertEqual(
            captured["payload"]["query"]["bool"]["must"][0]["match_phrase"]["title"],
            "Attention is all you need",
        )

    def test_search_is_skipped_without_key(self):
        os.environ.pop("LENS_API_KEY", None)
        self.assertIsNone(self._discover(self._REF))


class TestOptionalResolverFallbacks(unittest.TestCase):
    _REF = {
        "id": "ref-fallback", "ref_number": 9, "doi": None, "pmid": None,
        "isbn": None, "url": None, "source_type": "article", "year": 2017,
        "raw_entry": "Vaswani A. Attention is all you need. NeurIPS. 2017.",
        "title": "Attention is all you need",
        "source_kind": "article_like",
    }

    _PATCHED = ("_europepmc",)

    def setUp(self):
        self._saved = {name: getattr(resolve, name) for name in self._PATCHED}
        self._positive_handle_dois = set()
        self._arxiv_query_fixtures = {}
        registry = resolve._resolver_registry()
        self._saved_registry_modules = {}
        for name in (
            "acl_search",
            "neurips_search",
            "openreview_search",
            "arxiv_search",
            "openalex_search",
            "semantic_scholar_search",
            "lens_search",
            "crossref_metadata",
        ):
            module = registry.get(name)
            if module is None:
                continue
            saved = (
                getattr(module, "supports", None),
                getattr(module, "discover", None),
            )
            if name == "crossref_metadata":
                saved += (getattr(module, "resolve_doi", None),)
            self._saved_registry_modules[name] = saved

    def tearDown(self):
        for name, fn in self._saved.items():
            setattr(resolve, name, fn)
        registry = resolve._resolver_registry()
        for name, funcs in self._saved_registry_modules.items():
            module = registry.get(name)
            if module is None:
                continue
            if name == "crossref_metadata":
                module.supports, module.discover, module.resolve_doi = funcs
                continue
            module.supports, module.discover = funcs

    def _disable_official_source_resolvers(self):
        registry = resolve._resolver_registry()
        for name in ("neurips_search", "openreview_search"):
            module = registry.get(name)
            if module is None:
                continue
            module.supports = lambda _ref: False
            module.discover = lambda _ref: None

    def _stub_arxiv_search(self, result):
        module = resolve._resolver_registry().get("arxiv_search")
        if module is None:
            return
        module.supports = lambda _ref: True
        if callable(result):
            module.discover = result
            return
        module.discover = lambda _ref: result

    def _stub_acl_search(self, result):
        module = resolve._resolver_registry().get("acl_search")
        if module is None:
            return
        module.supports = lambda _ref: True
        if callable(result):
            module.discover = result
            return
        module.discover = lambda _ref: result

    def _stub_openalex_search(self, result):
        module = resolve._resolver_registry().get("openalex_search")
        if module is None:
            return
        module.supports = lambda _ref: True
        if callable(result):
            module.discover = result
            return
        module.discover = lambda _ref: result

    def _stub_crossref_metadata(self, result):
        module = resolve._resolver_registry().get("crossref_metadata")
        if module is None:
            return
        if callable(result):
            module.discover = result
            return
        module.discover = lambda _ref: result

    def _stub_crossref_doi(self, result):
        module = resolve._resolver_registry().get("crossref_metadata")
        if module is None:
            return
        if callable(result):
            module.resolve_doi = result
            return
        module.resolve_doi = lambda _doi, **_kwargs: result

    def _stub_semantic_scholar_search(self, result):
        module = resolve._resolver_registry().get("semantic_scholar_search")
        if module is None:
            return
        module.supports = lambda _ref: True
        if callable(result):
            module.discover = result
            return
        module.discover = lambda _ref: result

    def _stub_lens_search(self, result):
        module = resolve._resolver_registry().get("lens_search")
        if module is None:
            return
        module.supports = lambda _ref: True
        if callable(result):
            module.discover = result
            return
        module.discover = lambda _ref: result

    def _offline_provider_get(self, url, accept="application/json"):
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname
        path = parsed.path
        if host == "api.crossref.org":
            if path.startswith("/works/"):
                raise urllib.error.HTTPError(
                    url, 404, "Not Found", {}, io.BytesIO(b"")
                )
            if path == "/works":
                return 200, json.dumps({"message": {"items": [], "total-results": 0}})
        elif host == "api.datacite.org":
            if path == "/dois":
                return 200, json.dumps({"data": [], "meta": {"total": 0}})
            if path.startswith("/dois/"):
                raise urllib.error.HTTPError(
                    url, 404, "Not Found", {}, io.BytesIO(b"")
                )
        elif host == "doi.org" and path.startswith("/api/handles/"):
            requested = urllib.parse.unquote(path.partition("/api/handles/")[2])
            if requested.casefold() in {doi.casefold() for doi in self._positive_handle_dois}:
                return 200, json.dumps({"responseCode": 1, "handle": requested})
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
        elif host == "doi.org" and path.startswith("/doiRA/"):
            requested = urllib.parse.unquote(path.partition("/doiRA/")[2])
            if requested.casefold() in {doi.casefold() for doi in self._positive_handle_dois}:
                return 200, json.dumps([{"DOI": requested, "RA": "Crossref"}])
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
        elif host == "export.arxiv.org" and path == "/api/query":
            atom = self._arxiv_query_fixtures.get(url)
            if atom is not None:
                return 200, atom
        elif host == "api.openalex.org" and path == "/works":
            return 200, json.dumps({"results": []})
        elif host == "www.ebi.ac.uk" and path.endswith("/search"):
            return 200, json.dumps({"resultList": {"result": []}})
        elif host == "eutils.ncbi.nlm.nih.gov":
            if path.endswith("/esearch.fcgi"):
                return 200, json.dumps({"esearchresult": {"idlist": []}})
            if path.endswith("/esummary.fcgi"):
                return 200, json.dumps({"result": {"uids": []}})
        raise AssertionError(f"Unexpected provider request in fallback test: {url}")

    def _resolve_offline(self, ref):
        unexpected = []

        def get(url, accept="application/json"):
            try:
                return self._offline_provider_get(url, accept=accept)
            except AssertionError:
                unexpected.append(url)
                raise

        with mock.patch.object(resolve, "_get", side_effect=get):
            result = resolve.resolve(ref)
        self.assertEqual(unexpected, [], f"Unexpected provider requests: {unexpected}")
        return result

    def test_resolve_can_fall_back_to_semantic_scholar_search(self):
        self._disable_official_source_resolvers()
        self._stub_crossref_metadata({
            "status": "unverified", "via": "crossref_metadata",
            "reason": "weak candidate", "resolution_basis": "metadata_search",
            "existence_confidence": "low", "metadata_match": {"score": 0.2, "title_overlap": 0.4},
        })
        self._stub_openalex_search({
            "status": "unverified", "via": "openalex_search",
            "reason": "weak candidate", "resolution_basis": "metadata_search",
            "existence_confidence": "low", "metadata_match": {"score": 0.25, "title_overlap": 0.5},
        })
        self._stub_semantic_scholar_search({
            "status": "resolved", "via": "semantic_scholar_search",
            "matched_title": "Attention Is All You Need",
            "abstract": "Transformer abstract.",
            "reason": "Semantic Scholar title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.9, "title_overlap": 1.0},
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://arxiv.org/pdf/1706.03762.pdf", "content_type": "pdf"}],
        })
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no title match"}
        # arXiv title search is a real network call in main's resolver; stub it
        # so these tests deterministically exercise the Semantic Scholar fallback.
        self._stub_arxiv_search({"status": "unresolved", "via": "arxiv_search", "reason": "no match"})
        out = resolve.resolve(self._REF)
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "semantic_scholar_search")

    def test_semantic_scholar_still_runs_after_openalex_rate_limit(self):
        self._disable_official_source_resolvers()
        self._stub_crossref_metadata({
            "status": "resolved", "via": "crossref_metadata",
            "matched_title": "Attention and translation models",
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.58, "title_overlap": 0.6},
            "fulltext_links": [{"url": "https://doi.org/10.1000/weak", "content_type": "doi"}],
        })
        self._stub_openalex_search({
            "status": "unresolved",
            "via": "openalex_search",
            "reason": "rate_limited (HTTP 429) — NOT fabrication",
        })
        self._stub_semantic_scholar_search({
            "status": "resolved", "via": "semantic_scholar_search",
            "matched_title": "Attention Is All You Need",
            "abstract": "Transformer abstract.",
            "reason": "Semantic Scholar title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.92, "title_overlap": 1.0},
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://arxiv.org/pdf/1706.03762.pdf", "content_type": "pdf"}],
        })
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no title match"}
        # arXiv title search is a real network call in main's resolver; stub it
        # so these tests deterministically exercise the Semantic Scholar fallback.
        self._stub_arxiv_search({"status": "unresolved", "via": "arxiv_search", "reason": "no match"})
        out = resolve.resolve(self._REF)
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "semantic_scholar_search")

    def test_openreview_runs_after_crossref_rate_limit_and_openalex_empty_result(self):
        from core.resolve.providers._openalex import work_result

        self._disable_official_source_resolvers()
        self._stub_crossref_metadata({
            "status": "unresolved",
            "via": "crossref_metadata",
            "reason": "rate_limited (HTTP 429)",
        })
        self._stub_openalex_search(
            lambda ref: work_result._result_from_records(
                ref, [], resolve_mod=resolve, via="openalex_search",
                year_filter_applied=False, reason="OpenAlex title search match",
            )
        )
        self._stub_arxiv_search({"status": "unresolved", "via": "arxiv_search", "reason": "no match"})
        self._stub_acl_search(None)
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no match"}
        openreview = resolve._resolver_registry()["openreview_search"]
        openreview.supports = lambda _ref: True
        openreview.discover = lambda _ref: {
            "status": "resolved", "via": "openreview_search",
            "matched_title": "Attention Is All You Need",
            "reason": "OpenReview forum title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.95, "title_overlap": 1.0, "author_match": True, "year_match": True},
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://openreview.net/pdf?id=test", "content_type": "pdf"}],
        }

        out = resolve.resolve(self._REF)

        self.assertEqual(out["via"], "openreview_search")
        self.assertTrue(any(a.get("via") == "openalex_search" and a.get("existence_confidence") == "low" for a in out["attempts"]))

    def test_preferred_winner_keeps_vetted_neurips_auxiliary_link(self):
        ref = dict(self._REF, title="End-to-end memory networks", year=2015)
        openalex = {
            "status": "resolved", "via": "openalex_search",
            "matched_title": "End-to-End Memory Networks",
            "resolution_basis": "metadata_search", "existence_confidence": "medium",
            "metadata_match": {"score": 0.80, "title_overlap": 1.0, "author_match": True, "year_match": True},
            "fulltext_links": [],
        }
        neurips = {
            "status": "resolved", "via": "neurips_search",
            "matched_title": "End-to-End Memory Networks",
            "resolution_basis": "metadata_search", "existence_confidence": "medium",
            "metadata_match": {"score": 0.90, "title_overlap": 1.0, "author_match": True, "year_match": True, "venue_overlap": 1.0},
            "fulltext_links": [{
                "url": "https://proceedings.neurips.cc/paper_files/paper/2015/file/test-Paper.pdf",
                "content_type": "pdf",
                "identity_context": {"provider": "neurips_search", "provider_record_id": "neurips-test"},
            }],
        }
        admitted = resolve.resolver_policy.capture_same_work_companion_links(
            ref, openalex, neurips,
            article_title_candidate=resolve._article_title_candidate,
            title_key=resolve._title_key,
            title_key_contains=resolve._title_key_contains,
            metadata_has_canonical_host=resolve._metadata_has_canonical_host,
            capture_auxiliary_fulltext_links=resolve._capture_auxiliary_fulltext_links,
        )
        semantic_scholar = {
            "status": "resolved", "via": "semantic_scholar_search",
            "matched_title": "End-to-End Memory Networks",
            "resolution_basis": "metadata_search", "existence_confidence": "medium",
            "metadata_match": {"score": 0.95, "title_overlap": 1.0, "author_match": True, "year_match": True},
            "fulltext_links": [{"url": "https://api.semanticscholar.org/paper/test.pdf", "content_type": "pdf"}],
        }

        self.assertEqual(admitted["via"], "openalex_search")
        self.assertEqual(admitted["auxiliary_fulltext_links"][0]["identity_context"], neurips["fulltext_links"][0]["identity_context"])
        out = resolve._adopt_preferred_metadata_candidate(ref, admitted, semantic_scholar)

        self.assertEqual(out["via"], "semantic_scholar_search")
        self.assertEqual(out["fulltext_links"], semantic_scholar["fulltext_links"])
        self.assertNotIn("auxiliary_fulltext_links", semantic_scholar)
        [link] = out["auxiliary_fulltext_links"]
        self.assertEqual(link["url"], neurips["fulltext_links"][0]["url"])
        self.assertEqual(link["identity_context"], neurips["fulltext_links"][0]["identity_context"])

    def test_acl_search_can_override_crossref_metadata_when_it_adds_pdf(self):
        self._disable_official_source_resolvers()
        self._stub_crossref_metadata({
            "status": "resolved", "via": "crossref_metadata",
            "matched_title": "Attention Is All You Need",
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.9, "title_overlap": 1.0},
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "fulltext_links": [{"url": "https://doi.org/10.1000/weak", "content_type": "doi"}],
        })
        self._stub_openalex_search({
            "status": "unverified", "via": "openalex_search",
            "reason": "no usable OpenAlex match", "resolution_basis": "metadata_search",
            "existence_confidence": "low", "metadata_match": {"score": 0.2, "title_overlap": 0.4},
        })
        self._stub_acl_search({
            "status": "resolved", "via": "acl_search",
            "matched_title": "Attention Is All You Need",
            "abstract": "Transformer abstract.",
            "reason": "ACL Anthology title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.91, "title_overlap": 1.0},
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://aclanthology.org/P17-1045.pdf", "content_type": "application/pdf"}],
        })
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no title match"}
        self._stub_arxiv_search({"status": "unverified", "via": "arxiv_search", "reason": "no match"})
        out = self._resolve_offline(self._REF)
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "acl_search")
        self.assertTrue(any(link.get("content_type") == "application/pdf" for link in out["fulltext_links"]))

    def test_pdf_bearing_candidate_does_not_override_stronger_metadata_match(self):
        self._stub_crossref_metadata({
            "status": "resolved", "via": "crossref_metadata",
            "matched_title": "Learning to Learn Using Gradient Descent",
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.58, "title_overlap": 0.6},
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "fulltext_links": [{"url": "https://doi.org/10.1162/neco.1994.6.2.157", "content_type": "doi"}],
        })
        self._stub_openalex_search({
            "status": "resolved", "via": "openalex_search",
            "matched_title": "Gradient Flow in Recurrent Nets: the Difficulty of Learning Long-Term Dependencies",
            "reason": "OpenAlex title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.85,
                "title_overlap": 1.0,
                "author_match": True,
                "venue_overlap": 0.8,
                "matched_year": 1994,
            },
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "fulltext_links": [],
        })
        self._stub_acl_search({
            "status": "resolved", "via": "acl_search",
            "matched_title": "Grammars for Local and Long Dependencies",
            "reason": "ACL Anthology title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.375, "title_overlap": 0.5},
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://aclanthology.org/P01-1021.pdf", "content_type": "application/pdf"}],
        })
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no title match"}
        self._stub_arxiv_search({"status": "unverified", "via": "arxiv_search", "reason": "no match"})
        out = resolve.resolve({
            "id": "ref-gradient-flow", "ref_number": 12, "doi": None, "pmid": None,
            "isbn": None, "url": None, "source_type": "article", "year": 1994,
            "raw_entry": "Bengio Y, Simard P, Frasconi P. Gradient flow in recurrent nets: the difficulty of learning long-term dependencies. IEEE Transactions on Neural Networks. 1994.",
            "title": "Gradient flow",
            "source_kind": "article_like",
        })
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "openalex_search")
        self.assertEqual(
            out["matched_title"],
            "Gradient Flow in Recurrent Nets: the Difficulty of Learning Long-Term Dependencies",
        )

    def test_arxiv_related_work_does_not_override_exact_openalex_match(self):
        self._disable_official_source_resolvers()
        self._stub_crossref_metadata({
            "status": "unverified",
            "via": "crossref_metadata",
            "matched_title": "Towards end-to-end speech recognition for Chinese Mandarin using long short-term memory recurrent neural networks",
            "reason": "metadata candidate below confidence threshold (overlap 0.286, score 0.2787)",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": {
                "score": 0.2787,
                "title_overlap": 0.286,
                "author_match": False,
                "year_match": True,
                "matched_year": 2015,
                "venue_overlap": None,
            },
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "fulltext_links": [],
        })
        self._stub_openalex_search({
            "status": "resolved",
            "via": "openalex_search",
            "matched_title": "End-To-End Memory Networks",
            "abstract": "Memory networks abstract.",
            "reason": "OpenAlex title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.4,
                "title_overlap": None,
                "author_match": True,
                "year_match": True,
                "matched_year": 2015,
                "venue_overlap": None,
            },
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [
                {"url": "https://doi.org/10.48550/arxiv.1503.08895", "content_type": "doi"},
                {"url": "https://arxiv.org/pdf/1503.08895", "content_type": "pdf"},
            ],
        })
        self._stub_acl_search(None)
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {
            "status": "unverified", "via": "europepmc", "reason": "no title match"}
        self._stub_arxiv_search({
            "status": "resolved",
            "via": "arxiv_search",
            "matched_title": "Gated End-to-End Memory Networks",
            "reason": "arXiv title search match (overlap 0.750)",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"title_overlap": 0.75},
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://arxiv.org/pdf/1610.04211.pdf", "content_type": "pdf"}],
        })
        out = resolve.resolve({
            "id": "ref-memory-networks",
            "ref_number": 34,
            "doi": None,
            "pmid": None,
            "isbn": None,
            "url": None,
            "source_type": "article",
            "year": 2015,
            "raw_entry": ("Sainbayar Sukhbaatar, Arthur Szlam, Jason Weston, and Rob Fergus. "
                          "End-to-end memory networks. In C. Cortes, N. D. Lawrence, "
                          "D. D. Lee, M. Sugiyama, and R. Garnett, editors, Advances in "
                          "Neural Information Processing Systems 28, pages 2440-2448. "
                          "Curran Associates, Inc., 2015."),
            "title": "End-to-end memory networks",
            "source_kind": "article_like",
        })
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "openalex_search")
        self.assertEqual(out["matched_title"], "End-To-End Memory Networks")

    def test_lens_title_faithful_identity_match_overrides_wrong_crossref_and_arxiv(self):
        self._disable_official_source_resolvers()
        self._stub_crossref_metadata({
            "status": "resolved",
            "via": "crossref_metadata",
            "matched_title": "Grammar in the foreign language classroom",
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.3375,
                "title_overlap": 0.75,
                "author_match": False,
                "year_match": False,
                "matched_year": 2014,
                "venue_overlap": 0.143,
            },
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "fulltext_links": [{"url": "https://doi.org/10.4324/9780203095119-14", "content_type": "doi"}],
        })
        self._stub_openalex_search({
            "status": "unverified",
            "via": "openalex_search",
            "matched_title": "EFL LEARNERS' PERCEPTIONS OF GRAMMAR KNOWLEDGE AND GRAMMAR INSTRUCTION IN FOREIGN LANGUAGE LEARNING",
            "reason": "best match below confidence threshold (score 0.300, overlap 0.333)",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": {
                "score": 0.2999,
                "title_overlap": 0.333,
                "author_match": False,
                "year_match": True,
                "matched_year": 2015,
                "venue_overlap": None,
            },
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "fulltext_links": [],
        })
        self._stub_acl_search(None)
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search({
            "status": "resolved",
            "via": "lens_search",
            "matched_title": "NIPS - Grammar as a foreign language",
            "abstract": "Grammar abstract.",
            "reason": "Lens title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.7375,
                "title_overlap": 0.75,
                "author_match": True,
                "year_match": True,
                "matched_year": 2015,
                "venue_overlap": None,
            },
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [
                {
                    "url": "https://proceedings.neurips.cc/paper/2015/file/277281aada22045c03945dcb2ca6f2ec-Paper.pdf",
                    "content_type": "pdf",
                }
            ],
        })
        resolve._europepmc = lambda *a, **k: {
            "status": "unverified", "via": "europepmc", "reason": "no title match"}
        self._stub_arxiv_search({
            "status": "resolved",
            "via": "arxiv_search",
            "matched_title": "Discontinuous Grammar as a Foreign Language",
            "reason": "arXiv title search match (overlap 0.750)",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"title_overlap": 0.75},
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://arxiv.org/pdf/2110.10431.pdf", "content_type": "pdf"}],
        })
        out = resolve.resolve({
            "id": "ref-grammar-foreign-language",
            "ref_number": 37,
            "doi": None,
            "pmid": None,
            "isbn": None,
            "url": None,
            "source_type": "article",
            "year": 2015,
            "raw_entry": ("Vinyals & Kaiser, Koo, Petrov, Sutskever, and Hinton. "
                          "Grammar as a foreign language. In Advances in Neural "
                          "Information Processing Systems, 2015."),
            "title": "Grammar as a foreign language",
            "source_kind": "article_like",
        })
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "lens_search")
        self.assertEqual(out["matched_title"], "NIPS - Grammar as a foreign language")

    def test_abbreviated_title_match_without_author_or_canonical_signal_downgrades_to_unverified(self):
        self._positive_handle_dois.add("10.48550/arxiv.1910.07467")
        self._stub_crossref_metadata({
            "status": "resolved",
            "via": "crossref_metadata",
            "matched_title": "Root Mean Square Layer Normalization",
            "abstract": "Normalization abstract.",
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.62,
                "title_overlap": 1.0,
                "author_match": False,
                "venue_overlap": None,
                "matched_year": 2019,
            },
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://doi.org/10.48550/arXiv.1910.07467", "content_type": "doi"}],
        })
        self._stub_openalex_search({
            "status": "unverified",
            "via": "openalex_search",
            "reason": "weak candidate",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": {"score": 0.20, "title_overlap": 0.4, "author_match": False},
        })
        self._stub_acl_search(None)
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no title match"}
        self._stub_arxiv_search({"status": "unverified", "via": "arxiv_search", "reason": "no match"})
        empty_atom = b'<feed xmlns="http://www.w3.org/2005/Atom" />'
        query_url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode({
            "search_query": 'ti:"Layer normalization"',
            "max_results": "5",
            "sortBy": "relevance",
        })
        self._arxiv_query_fixtures[query_url] = empty_atom
        out = self._resolve_offline({
            "id": "ref-layer-norm-short",
            "ref_number": 34,
            "doi": None,
            "pmid": None,
            "isbn": None,
            "url": None,
            "source_type": "article",
            "year": 2016,
            "raw_entry": "Ba JL, Kiros JR, Hinton GE. Layer normalization. 2016.",
            "title": "Layer normalization",
            "source_kind": "article_like",
        })
        self.assertEqual(out["status"], "unverified")
        self.assertIn("abbreviated cited title", out["reason"])
        self.assertEqual(out.get("title_guard"), "abbreviated_title")
        self.assertIsNone(out.get("abstract"))
        self.assertEqual(out["fulltext_links"], [])
        self.assertEqual(out.get("oa_status"), "unknown")
        self.assertEqual(out.get("fulltext_exists"), "unknown")

    def test_abbreviated_title_with_author_and_venue_can_stay_resolved(self):
        self._stub_crossref_metadata({
            "status": "resolved",
            "via": "crossref_metadata",
            "matched_title": "Gradient Flow in Recurrent Nets: the Difficulty of Learning Long-Term Dependencies",
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.66,
                "title_overlap": 1.0,
                "author_match": True,
                "venue_overlap": 0.9,
                "matched_year": 1994,
            },
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "fulltext_links": [],
        })
        self._stub_openalex_search(None)
        self._stub_acl_search(None)
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no title match"}
        self._stub_arxiv_search({"status": "unverified", "via": "arxiv_search", "reason": "no match"})
        out = self._resolve_offline({
            "id": "ref-gradient-flow-short",
            "ref_number": 12,
            "doi": None,
            "pmid": None,
            "isbn": None,
            "url": None,
            "source_type": "article",
            "year": 1994,
            "raw_entry": "Bengio Y, Simard P, Frasconi P. Gradient flow in recurrent nets: the difficulty of learning long-term dependencies. IEEE Transactions on Neural Networks. 1994.",
            "title": "Gradient flow",
            "source_kind": "article_like",
        })
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "crossref_metadata")

    def test_abbreviated_title_guard_aggregates_same_work_signals_across_attempts(self):
        self._stub_crossref_metadata({
            "status": "unverified",
            "via": "crossref_metadata",
            "matched_title": "A Decomposable Attention Model for Natural Language Inference",
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": {
                "score": 0.40,
                "title_overlap": 0.45,
                "author_match": False,
                "year_match": False,
                "matched_year": 2016,
                "venue_overlap": None,
            },
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "fulltext_links": [],
        })
        self._stub_openalex_search({
            "status": "resolved",
            "via": "openalex_search",
            "matched_title": "A Decomposable Attention Model for Natural Language Inference",
            "abstract": "NLI abstract.",
            "reason": "OpenAlex title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.86,
                "title_overlap": 0.70,
                "author_match": True,
                "year_match": False,
                "matched_year": 2016,
                "venue_overlap": None,
            },
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://arxiv.org/pdf/1606.01933.pdf", "content_type": "pdf"}],
        })
        self._stub_acl_search({
            "status": "resolved",
            "via": "acl_search",
            "matched_title": "A Decomposable Attention Model for Natural Language Inference",
            "reason": "ACL Anthology title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.82,
                "title_overlap": 0.70,
                "author_match": False,
                "year_match": False,
                "matched_year": 2016,
                "venue_overlap": None,
            },
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://aclweb.org/anthology/D16-1244.pdf", "content_type": "application/pdf"}],
        })
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no title match"}
        self._stub_arxiv_search({"status": "unverified", "via": "arxiv_search", "reason": "no match"})
        out = resolve.resolve({
            "id": "ref-decomp-short",
            "ref_number": 27,
            "doi": None,
            "pmid": None,
            "isbn": None,
            "url": None,
            "source_type": "article",
            "year": 2016,
            "raw_entry": "Parikh A, Täckström O, Das D, Uszkoreit J. A decomposable attention model. In Empirical Methods in Natural Language Processing. 2016.",
            "title": "A decomposable attention model",
            "source_kind": "article_like",
        })
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "openalex_search")

    def test_abbreviated_title_guard_handles_simple_plural_variants(self):
        self._stub_crossref_metadata({
            "status": "resolved",
            "via": "crossref_metadata",
            "matched_title": "Structured Attention Networks for Deep Parsing",
            "abstract": "Wrong structured attention abstract.",
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "score": 0.66,
                "title_overlap": 0.80,
                "author_match": False,
                "year_match": True,
                "matched_year": 2015,
                "venue_overlap": None,
            },
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://doi.org/10.1000/wrong-structured-attention", "content_type": "doi"}],
        })
        self._stub_openalex_search(None)
        self._stub_acl_search(None)
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search(None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no title match"}
        self._stub_arxiv_search({"status": "unverified", "via": "arxiv_search", "reason": "no match"})
        out = self._resolve_offline({
            "id": "ref-structured-attention-variant",
            "ref_number": 34,
            "doi": None,
            "pmid": None,
            "isbn": None,
            "url": None,
            "source_type": "article",
            "year": 2015,
            "raw_entry": "Kim J. Structured attention network. In Proceedings of Example Conference. 2015.",
            "title": "Structured attention network",
            "source_kind": "article_like",
        })
        self.assertEqual(out["status"], "unverified")
        self.assertEqual(out.get("title_guard"), "abbreviated_title")

    def test_validated_discovered_doi_freezes_identity_but_allows_acl_companion(self):
        called = {"oa": False, "acl": False, "s2": False, "lens": False, "arxiv": False}
        self._positive_handle_dois.add("10.21236/ada273556")
        self._stub_crossref_metadata({
            "status": "resolved", "via": "crossref_metadata",
            "matched_title": "Building a Large Annotated Corpus of English: The Penn Treebank",
            "abstract": None,
            "reason": "metadata search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.85, "title_overlap": 1.0, "matched_year": 1993},
            "doi": "10.21236/ADA273556",
            "fulltext_exists": True,
            "oa_status": "unknown",
            "fulltext_links": [{"url": "https://doi.org/10.21236/ADA273556", "content_type": "doi"}],
        })
        self._stub_crossref_doi({
            "status": "resolved", "via": "crossref",
            "matched_title": "Building a Large Annotated Corpus of English: The Penn Treebank",
            "abstract": None,
            "retracted": False,
            "reason": None,
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "work_type": "report",
            "fulltext_links": [{"url": "https://doi.org/10.21236/ADA273556", "content_type": "doi"}],
        })
        self._stub_openalex_search(lambda ref: called.__setitem__("oa", True) or {
            "status": "resolved", "via": "openalex_search",
            "matched_title": "Building a Large Annotated Corpus of English: The Penn Treebank",
            "reason": "OpenAlex title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.9, "title_overlap": 1.0},
        })
        self._stub_acl_search(lambda ref: called.__setitem__("acl", True) or {
            "status": "resolved", "via": "acl_search",
            "matched_title": "Building a Large Annotated Corpus of English: The Penn Treebank",
            "reason": "ACL Anthology title search match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {"score": 0.92, "title_overlap": 1.0},
            "fulltext_exists": True,
            "oa_status": "open",
            "fulltext_links": [{"url": "https://aclanthology.org/J93-2004.pdf", "content_type": "application/pdf"}],
        })
        self._stub_semantic_scholar_search(lambda ref: called.__setitem__("s2", True) or None)
        self._stub_lens_search(lambda ref: called.__setitem__("lens", True) or None)
        resolve._europepmc = lambda *a, **k: {"status": "unverified", "via": "europepmc", "reason": "no title match"}
        self._stub_arxiv_search(lambda ref: called.__setitem__("arxiv", True) or {
            "status": "unverified", "via": "arxiv_search", "reason": "no match"
        })
        out = self._resolve_offline({
            "id": "ref-penn", "ref_number": 25, "doi": None, "pmid": None,
            "isbn": None, "url": None, "source_type": "article", "year": 1993,
            "raw_entry": "Marcus MP, Santorini B, Marcinkiewicz MA. Building a Large Annotated Corpus of English: The Penn Treebank. Computational Linguistics. 1993.",
            "title": "Building a Large Annotated Corpus of English: The Penn Treebank",
            "source_kind": "article_like",
        })
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["via"], "crossref_metadata")
        self.assertEqual(out["resolution_basis"], "metadata_search")
        self.assertEqual(out["resolved_identifier"]["type"], "doi")
        self.assertEqual(out["resolved_identifier"]["value"], "10.21236/ADA273556")
        self.assertFalse(called["oa"])
        self.assertTrue(called["acl"])
        self.assertFalse(called["s2"])
        self.assertFalse(called["lens"])
        self.assertFalse(called["arxiv"])
        self.assertTrue(any(
            link.get("url") == "https://aclanthology.org/J93-2004.pdf"
            and (link.get("identity_context") or {}).get("provider") == "acl_search"
            for link in out.get("auxiliary_fulltext_links") or []
        ))

    def test_neurips_cited_year_survives_later_journal_doi_metadata(self):
        title = "ImageNet classification with deep convolutional neural networks"
        paper_hash = "c399862d3b9d6b76c8436e924a68c45b"
        ref = {
            "id": "ref-neurips-year", "ref_number": 7, "title": title,
            "year": 2012, "doi": None, "url": None,
            "source_type": "article", "source_kind": "article_like",
            "raw_entry": (
                "A. Krizhevsky, I. Sutskever, and G. E. Hinton. " + title
                + ". In Advances in Neural Information Processing Systems, pages 1097–1105, 2012."
            ),
        }
        later = {"DOI": "10.1145/3065386", "title": [title],
                 "author": [{"family": "Krizhevsky"}, {"family": "Sutskever"}, {"family": "Hinton"}],
                 "published-print": {"date-parts": [[2017]]},
                 "container-title": ["Communications of the ACM"], "type": "journal-article"}
        index = (
            f'<a title="paper title" href="/paper/2012/hash/{paper_hash}-Abstract.html">'
            + title + '</a><span class="paper-authors">Alex Krizhevsky, Ilya Sutskever, Geoffrey Hinton</span>'
        )

        def get(url, accept="application/json"):
            if url == "https://proceedings.neurips.cc/paper/2012":
                return 200, index
            if "api.crossref.org/works?" in url:
                return 200, json.dumps({"message": {"items": [later]}})
            if url == "https://api.crossref.org/works/10.1145/3065386":
                return 200, json.dumps({"message": later})
            return self._offline_provider_get(url, accept=accept)

        with mock.patch.object(resolve, "_get", side_effect=get):
            result = resolve.resolve(ref)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["via"], "neurips_search")
        self.assertNotEqual((result.get("resolved_identifier") or {}).get("value"), later["DOI"])
        self.assertTrue(any(
            link["url"] == f"https://proceedings.neurips.cc/paper/2012/file/{paper_hash}-Paper.pdf"
            for link in result["fulltext_links"]
        ))

    def test_declared_official_neurips_landing_url_reaches_exact_pdf_identity(self):
        import tempfile
        from core.fetch.storage import content_store, fetch_store

        paper_hash = "0123456789abcdef0123456789abcdef"
        title = (
            "wav2vec 2.0: A Framework for Self-Supervised Learning of Speech "
            "Representations"
        )
        declared_url = (
            f"https://proceedings.neurips.cc/paper/2020/hash/{paper_hash}-Abstract.html"
        )
        index_url = "https://proceedings.neurips.cc/paper/2020"
        detail_url = (
            "https://proceedings.neurips.cc/paper_files/paper/2020/hash/"
            f"{paper_hash}-Abstract.html"
        )
        pdf_url = (
            "https://proceedings.neurips.cc/paper_files/paper/2020/file/"
            f"{paper_hash}-Paper.pdf"
        )
        ref = {
            "id": "ref-neurips-declared-url", "ref_number": 1,
            "doi": None, "pmid": None, "isbn": None, "url": declared_url,
            "source_type": "article", "source_kind": "article_like",
            "source_type_confidence": "high", "year": 2020, "title": title,
            "raw_entry": (
                "Baevski A, Zhou H, Mohamed A, Auli M. " + title
                + ". Advances in Neural Information Processing Systems 33. 2020. "
                + declared_url
            ),
        }
        index_html = (
            '<a title="paper title" href="/paper_files/paper/2020/hash/'
            f'{paper_hash}-Abstract.html">{title}</a> '
            '<span class="paper-authors">Alexei Baevski, Henry Zhou, '
            'Abdelrahman Mohamed, Michael Auli</span>'
        )
        landing_html = (
            '<html><body><h1>' + title + '</h1>'
            f'<a href="/paper_files/paper/2020/file/{paper_hash}-Paper.pdf">PDF</a>'
            '</body></html>'
        )
        requests = []

        def get(url, accept="application/json"):
            requests.append(url)
            if url == index_url:
                return 200, index_html
            if url == detail_url:
                return 200, landing_html
            return self._offline_provider_get(url, accept=accept)

        with mock.patch.object(resolve, "_get", side_effect=get):
            resolved = resolve.resolve(ref)

        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(resolved["via"], "neurips_search")
        self.assertEqual(ref["url"], declared_url)
        self.assertEqual(requests.count(index_url), 1)
        self.assertEqual(requests.count(detail_url), 1)
        link = next(link for link in resolved["fulltext_links"] if link.get("url") == pdf_url)
        context = link["identity_context"]
        self.assertEqual(
            context["official_document_relation"],
            "official_landing_page_links_exact_document",
        )
        self.assertEqual(context["first_author"], "Baevski")

        text = (
            title + "\nAlexei Baevski\nHenry Zhou\nNeurIPS 2020\nAbstract\n"
            + "Self-supervised speech representation learning uses unlabeled audio. " * 100
        )
        with tempfile.TemporaryDirectory(dir=".") as run:
            with mock.patch.dict(os.environ, {content_store.ENV_STATE_DIR: os.path.join(run, "state")}):
                content_store.preflight()
                stored = fetch_store.try_store_fulltext(
                    run, ref, resolved, text, method="neurips_search", source_ref=pdf_url,
                    extract_method="pdfminer", candidate_context=context,
                )
        self.assertEqual(stored["status"], "stored")
        self.assertEqual(stored["identity_status"], "exact_official_curated_document_confirmed")
        self.assertEqual(
            stored["identity_probe"]["reason_code"],
            "identity_confirmed_exact_official_curated_document",
        )

    def test_declared_neurips_route_does_not_bypass_a_declared_doi(self):
        paper_hash = "0123456789abcdef0123456789abcdef"
        index_url = "https://proceedings.neurips.cc/paper/2020"
        ref = {
            "id": "ref-neurips-hard-doi", "ref_number": 1,
            "doi": "10.9999/not-found", "pmid": None, "isbn": None,
            "url": (
                "https://proceedings.neurips.cc/paper/2020/hash/"
                f"{paper_hash}-Abstract.html"
            ),
            "source_type": "article", "source_kind": "article_like",
            "source_type_confidence": "high", "year": 2020,
            "title": "wav2vec 2.0: A Framework for Self-Supervised Learning of Speech Representations",
            "raw_entry": (
                "Baevski A. wav2vec 2.0: A Framework for Self-Supervised Learning "
                "of Speech Representations. NeurIPS 2020. doi:10.9999/not-found."
            ),
        }
        requests = []

        def get(url, accept="application/json"):
            requests.append(url)
            if url == index_url:
                raise AssertionError("NeurIPS must not replace a declared DOI lookup")
            return self._offline_provider_get(url, accept=accept)

        with mock.patch.object(resolve, "_get", side_effect=get):
            result = resolve.resolve(ref)

        self.assertNotEqual(result.get("via"), "neurips_search")
        self.assertNotIn(index_url, requests)

    def test_neurips_resolver_becomes_primary_and_keeps_arxiv_as_fallback(self):
        self._positive_handle_dois.add("10.48550/arxiv.1503.08895")
        orig_try = resolve._try_resolvers_with_fallback
        orig_epmc = resolve._europepmc
        acl_module = resolve._resolver_registry()["acl_search"]
        orig_acl = acl_module.discover
        registry = resolve._resolver_registry()
        s2_module = registry["semantic_scholar_search"]
        lens_module = registry["lens_search"]
        orig_s2 = (s2_module.supports, s2_module.discover)
        orig_lens = (lens_module.supports, lens_module.discover)
        neurips_module = resolve._resolver_registry()["neurips_search"]
        saved_supports = neurips_module.supports
        saved_discover = neurips_module.discover
        query_url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode({
            "search_query": 'ti:"End-to-end memory networks"',
            "max_results": "5",
            "sortBy": "relevance",
        })
        self._arxiv_query_fixtures[query_url] = (
            b'<feed xmlns="http://www.w3.org/2005/Atom">'
            b'<entry><id>http://arxiv.org/abs/1503.08895v1</id>'
            b'<published>2015-01-01T00:00:00Z</published>'
            b'<title>End-To-End Memory Networks</title>'
            b'<author><name>Sainbayar Sukhbaatar</name></author>'
            b'<author><name>Arthur Szlam</name></author>'
            b'<author><name>Jason Weston</name></author>'
            b'<author><name>Rob Fergus</name></author>'
            b'</entry></feed>'
        )
        try:
            resolve._try_resolvers_with_fallback = lambda *args, **kwargs: {
                "status": "resolved",
                "via": "openalex_search",
                "matched_title": "End-To-End Memory Networks",
                "reason": "OpenAlex title search match",
                "resolution_basis": "metadata_search",
                "existence_confidence": "medium",
                "metadata_match": {
                    "score": 0.82,
                    "title_overlap": 1.0,
                    "author_match": True,
                    "year_match": True,
                    "matched_year": 2015,
                    "venue_overlap": None,
                },
                "fulltext_exists": True,
                "oa_status": "green",
                "fulltext_links": [
                    {"url": "https://doi.org/10.48550/arxiv.1503.08895", "content_type": "doi"},
                    {"url": "https://arxiv.org/pdf/1503.08895", "content_type": "pdf"},
                ],
            }
            resolve._europepmc = lambda *a, **k: {
                "status": "unverified",
                "via": "europepmc",
                "reason": "no title match",
            }
            self._stub_crossref_metadata({
                "status": "unverified",
                "via": "crossref_metadata",
                "reason": "no match",
                "resolution_basis": "metadata_search",
                "existence_confidence": "low",
            })
            acl_module.discover = lambda ref: None
            s2_module.supports = lambda ref: True
            s2_module.discover = lambda ref: None
            lens_module.supports = lambda ref: True
            lens_module.discover = lambda ref: None
            neurips_module.supports = lambda ref: True
            neurips_module.discover = lambda ref: {
                "status": "resolved",
                "via": "neurips_search",
                "matched_title": "End-To-End Memory Networks",
                "reason": "NeurIPS proceedings title search match",
                "resolution_basis": "metadata_search",
                "existence_confidence": "medium",
                "metadata_match": {
                    "score": 0.90,
                    "title_overlap": 1.0,
                    "author_match": True,
                    "year_match": True,
                    "matched_year": 2015,
                    "venue_overlap": 1.0,
                },
                "retracted": False,
                "fulltext_exists": True,
                "oa_status": "open",
                "work_type": "conference paper",
                "fulltext_links": [
                    {
                        "url": "https://proceedings.neurips.cc/paper_files/paper/2015/file/8fb21ee7a2207526da55a679f0332de2-Paper.pdf",
                        "content_type": "pdf",
                    },
                    {
                        "url": "https://proceedings.neurips.cc/paper_files/paper/2015/hash/8fb21ee7a2207526da55a679f0332de2-Abstract.html",
                        "content_type": "html",
                    },
                ],
            }
            out = self._resolve_offline({
                "id": "ref-neurips-official",
                "ref_number": 34,
                "doi": None,
                "pmid": None,
                "isbn": None,
                "url": None,
                "source_type": "article",
                "year": 2015,
                "raw_entry": (
                    "Sainbayar Sukhbaatar, Arthur Szlam, Jason Weston, and Rob Fergus. "
                    "End-to-end memory networks. In Advances in Neural Information Processing Systems 28, 2015."
                ),
                "title": "End-to-end memory networks",
                "source_kind": "article_like",
            })
        finally:
            resolve._try_resolvers_with_fallback = orig_try
            resolve._europepmc = orig_epmc
            acl_module.discover = orig_acl
            s2_module.supports, s2_module.discover = orig_s2
            lens_module.supports, lens_module.discover = orig_lens
            neurips_module.supports = saved_supports
            neurips_module.discover = saved_discover
        self.assertEqual(out["via"], "neurips_search")
        self.assertTrue(
            any(
                link.get("url") == "https://proceedings.neurips.cc/paper_files/paper/2015/file/8fb21ee7a2207526da55a679f0332de2-Paper.pdf"
                for link in out.get("fulltext_links", [])
            )
        )
        self.assertTrue(
            any(
                link.get("url") == "https://arxiv.org/pdf/1503.08895"
                and link.get("discovered_via") == "openalex_search"
                for link in out.get("auxiliary_fulltext_links", [])
            )
        )
        self.assertTrue(any(a.get("via") == "neurips_search" for a in out["attempts"]))

    def test_openreview_resolver_becomes_primary_and_keeps_arxiv_as_fallback(self):
        self._positive_handle_dois.add("10.48550/arxiv.1702.00887")
        orig_try = resolve._try_resolvers_with_fallback
        orig_epmc = resolve._europepmc
        acl_module = resolve._resolver_registry()["acl_search"]
        orig_acl = acl_module.discover
        registry = resolve._resolver_registry()
        s2_module = registry["semantic_scholar_search"]
        lens_module = registry["lens_search"]
        orig_s2 = (s2_module.supports, s2_module.discover)
        orig_lens = (lens_module.supports, lens_module.discover)
        openreview_module = resolve._resolver_registry()["openreview_search"]
        saved_supports = openreview_module.supports
        saved_discover = openreview_module.discover
        query_url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode({
            "search_query": 'ti:"Structured attention networks"',
            "max_results": "5",
            "sortBy": "relevance",
        })
        self._arxiv_query_fixtures[query_url] = (
            b'<feed xmlns="http://www.w3.org/2005/Atom">'
            b'<entry><id>http://arxiv.org/abs/1702.00887v1</id>'
            b'<published>2017-01-01T00:00:00Z</published>'
            b'<title>Structured Attention Networks</title>'
            b'<author><name>Yoon Kim</name></author>'
            b'<author><name>Carl Denton</name></author>'
            b'<author><name>Luong Hoang</name></author>'
            b'<author><name>Alexander M. Rush</name></author>'
            b'</entry></feed>'
        )
        try:
            resolve._try_resolvers_with_fallback = lambda *args, **kwargs: {
                "status": "resolved",
                "via": "openalex_search",
                "matched_title": "Structured Attention Networks",
                "reason": "OpenAlex title search match",
                "resolution_basis": "metadata_search",
                "existence_confidence": "medium",
                "metadata_match": {
                    "score": 0.80,
                    "title_overlap": 1.0,
                    "author_match": True,
                    "year_match": True,
                    "matched_year": 2017,
                    "venue_overlap": None,
                },
                "fulltext_exists": True,
                "oa_status": "green",
                "fulltext_links": [
                    {"url": "https://doi.org/10.48550/arxiv.1702.00887", "content_type": "doi"},
                    {"url": "https://arxiv.org/pdf/1702.00887", "content_type": "pdf"},
                ],
            }
            resolve._europepmc = lambda *a, **k: {
                "status": "unverified",
                "via": "europepmc",
                "reason": "no title match",
            }
            self._stub_crossref_metadata({
                "status": "unverified",
                "via": "crossref_metadata",
                "reason": "no match",
                "resolution_basis": "metadata_search",
                "existence_confidence": "low",
            })
            acl_module.discover = lambda ref: None
            s2_module.supports = lambda ref: True
            s2_module.discover = lambda ref: None
            lens_module.supports = lambda ref: True
            lens_module.discover = lambda ref: None
            openreview_module.supports = lambda ref: True
            openreview_module.discover = lambda ref: {
                "status": "resolved",
                "via": "openreview_search",
                "matched_title": "Structured Attention Networks",
                "abstract": "Structured attention abstract.",
                "reason": "OpenReview forum title search match",
                "resolution_basis": "metadata_search",
                "existence_confidence": "medium",
                "metadata_match": {
                    "score": 0.90,
                    "title_overlap": 1.0,
                    "author_match": True,
                    "year_match": True,
                    "matched_year": 2017,
                    "venue_overlap": 1.0,
                },
                "retracted": False,
                "fulltext_exists": True,
                "oa_status": "open",
                "work_type": "conference paper",
                "fulltext_links": [
                    {"url": "https://openreview.net/pdf?id=HkE0Nvqlg", "content_type": "pdf"},
                    {"url": "https://openreview.net/forum?id=HkE0Nvqlg", "content_type": "html"},
                    {
                        "url": "https://openreview.net/pdf/9b890c1db132551890779413703c91b796588de3.pdf",
                        "content_type": "pdf",
                    },
                ],
            }
            out = self._resolve_offline({
                "id": "ref-openreview-official",
                "ref_number": 19,
                "doi": None,
                "pmid": None,
                "isbn": None,
                "url": None,
                "source_type": "article",
                "year": 2017,
                "raw_entry": (
                    "Yoon Kim, Carl Denton, Luong Hoang, and Alexander M. Rush. "
                    "Structured attention networks. In International Conference on Learning Representations, 2017."
                ),
                "title": "Structured attention networks",
                "source_kind": "article_like",
            })
        finally:
            resolve._try_resolvers_with_fallback = orig_try
            resolve._europepmc = orig_epmc
            acl_module.discover = orig_acl
            s2_module.supports, s2_module.discover = orig_s2
            lens_module.supports, lens_module.discover = orig_lens
            openreview_module.supports = saved_supports
            openreview_module.discover = saved_discover
        self.assertEqual(out["via"], "openreview_search")
        self.assertTrue(
            any(
                link.get("url") == "https://openreview.net/pdf?id=HkE0Nvqlg"
                for link in out.get("fulltext_links", [])
            )
        )
        self.assertTrue(
            any(
                link.get("url") == "https://arxiv.org/pdf/1702.00887"
                and link.get("discovered_via") == "openalex_search"
                for link in out.get("auxiliary_fulltext_links", [])
            )
        )
        self.assertTrue(any(a.get("via") == "openreview_search" for a in out["attempts"]))

    def test_arxiv_followup_targets_cvf_ieee_dois_but_not_generic_ieee_journals(self):
        orig_epmc = resolve._europepmc
        called = {"cvf": False, "tpami": False}
        self._positive_handle_dois.update({
            "10.1109/CVPR.2016.90",
            "10.1109/TPAMI.2020.1234567",
        })

        def fake_crossref(ref):
            doi = ref.get("test_doi")
            return {
                "status": "resolved",
                "via": "crossref_metadata",
                "matched_title": ref["title"],
                "reason": "metadata search match",
                "resolution_basis": "metadata_search",
                "existence_confidence": "medium",
                "metadata_match": {
                    "score": 0.95,
                    "title_overlap": 1.0,
                    "author_match": True,
                    "year_match": True,
                },
                "doi": doi,
                "fulltext_exists": True,
                "oa_status": "unknown",
                "fulltext_links": [{"url": f"https://doi.org/{doi}", "content_type": "doi"}],
            }

        def fake_crossref_doi(doi, **_kwargs):
            return {
                "status": "resolved",
                "via": "crossref",
                "matched_title": "validated doi",
                "reason": None,
                "resolution_basis": "doi",
                "existence_confidence": "high",
                "doi": doi,
                "fulltext_exists": True,
                "oa_status": "unknown",
                "fulltext_links": [{"url": f"https://doi.org/{doi}", "content_type": "doi"}],
            }

        try:
            resolve._europepmc = lambda *a, **k: {
                "status": "unverified",
                "via": "europepmc",
                "reason": "no title match",
            }
            self._stub_crossref_metadata(fake_crossref)
            self._stub_crossref_doi(fake_crossref_doi)
            self._stub_openalex_search(None)
            self._stub_acl_search(None)
            self._stub_semantic_scholar_search(None)
            self._stub_lens_search(None)
            self._stub_arxiv_search(
                lambda ref: called.__setitem__(ref["id"], True) or {
                    "status": "unverified",
                    "via": "arxiv_search",
                    "reason": "no match",
                }
            )

            cvf_out = self._resolve_offline({
                "id": "cvf",
                "ref_number": 41,
                "doi": None,
                "pmid": None,
                "isbn": None,
                "url": None,
                "source_type": "article",
                "year": 2016,
                "raw_entry": (
                    "Kaiming He, Xiangyu Zhang, Shaoqing Ren, and Jian Sun. "
                    "Deep residual learning for image recognition. "
                    "In Proceedings of the IEEE Conference on Computer Vision and Pattern Recognition, 2016."
                ),
                "title": "Deep residual learning for image recognition",
                "source_kind": "article_like",
                "test_doi": "10.1109/CVPR.2016.90",
            })
            tpami_out = self._resolve_offline({
                "id": "tpami",
                "ref_number": 42,
                "doi": None,
                "pmid": None,
                "isbn": None,
                "url": None,
                "source_type": "article",
                "year": 2020,
                "raw_entry": (
                    "Example Author. Example journal paper. "
                    "IEEE Transactions on Pattern Analysis and Machine Intelligence. 2020."
                ),
                "title": "Example journal paper",
                "source_kind": "article_like",
                "test_doi": "10.1109/TPAMI.2020.1234567",
            })
        finally:
            resolve._europepmc = orig_epmc

        self.assertTrue(called["cvf"])
        self.assertFalse(called["tpami"])
        self.assertTrue(any(attempt.get("via") == "arxiv_search" for attempt in cvf_out["attempts"]))
        self.assertFalse(any(attempt.get("via") == "arxiv_search" for attempt in tpami_out["attempts"]))

    def test_resolved_result_with_no_extracted_doi_does_not_crash(self):
        # When arxiv decision logic reaches a well-matched resolved result with no
        # DOI in attempts/fulltext_links, the code must not crash on None.lower().
        ref = {
            "id": "ref-no-doi-in-attempts",
            "ref_number": 99,
            "doi": None,
            "pmid": None,
            "title": "A paper without DOI in attempts",
            "url": None,
            "source_type": "article",
            "raw_entry": "Smith J. A paper without DOI in attempts. Journal. 2020.",
        }

        def mock_crossref(ref):
            # Return a well-matched resolved result (high title_overlap triggers arxiv check)
            # with attempts/fulltext_links but no official OA DOI prefixes in URLs.
            return {
                "status": "resolved",
                "via": "crossref_metadata",
                "matched_title": ref["title"],
                "reason": "metadata search match",
                "resolution_basis": "metadata_search",
                "existence_confidence": "high",
                "metadata_match": {
                    "score": 0.95,
                    "title_overlap": 0.95,  # High overlap triggers arxiv decision check
                    "author_match": True,
                    "year_match": True,
                },
                "doi": None,  # Explicitly None, not missing
                "fulltext_exists": True,
                "oa_status": "unknown",
                "attempts": [{
                    "via": "publisher",
                    "fulltext_links": [
                        {"url": "https://example.com/paper.pdf", "content_type": "pdf"},
                        {"url": "https://publisher.org/abstract", "content_type": "html"},
                    ]
                }],
            }

        self._stub_crossref_metadata(mock_crossref)
        self._stub_openalex_search(None)
        self._stub_acl_search(None)
        self._stub_semantic_scholar_search(None)
        self._stub_lens_search(None)
        self._stub_arxiv_search(None)

        result = self._resolve_offline(ref)

        # Assert the observable signature of the crash, not merely that a dict came
        # back: the caller turns an escaping exception into via="resolver_exception"
        # and status "unresolved", which is how this reached the corpus — 5 references
        # in one paper and 2 in another. Asserting only "did not raise" would go quiet
        # the day someone wraps this call in a try/except.
        self.assertNotEqual(result.get("via"), "resolver_exception")
        self.assertNotIn("resolver exception", str(result.get("reason") or ""))
        self.assertEqual(result["status"], "resolved")

    def test_url_reference_skips_metadata_search_without_resolver_exception(self):
        # An explicit URL is the reference's target, so metadata search must not
        # substitute a different candidate for it. OpenAlex remains unstubbed to
        # preserve its real supports() gate.
        crossref_discover = mock.Mock(return_value={
            "status": "unverified",
            "via": "crossref_metadata",
            "reason": "metadata candidate below confidence threshold",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": {"score": 0.15, "title_overlap": 0.0},
        })
        self._stub_crossref_metadata(crossref_discover)
        resolve._europepmc = lambda *a, **k: {
            "status": "unverified", "via": "europepmc", "reason": "no title match",
        }
        ref = {
            "id": "ref-url-bearing",
            "ref_number": 10,
            "doi": None,
            "pmid": None,
            "isbn": None,
            "url": "https://data.example.org/first-dataset-release",
            "source_type": "article",
            "year": 2018,
            "raw_entry": "Chen Z, Zhang H, Zhang X, Zhao L. Quora question pairs. 2018.",
            "title": "Quora question pairs",
            "source_kind": "article_like",
        }

        gone = urllib.error.HTTPError(ref["url"], 404, "", None, None)
        with mock.patch.object(resolve, "_get_bytes_with_final_url", side_effect=gone):
            result = resolve.resolve(ref)

        # The explicit URL prevents metadata substitution; unverified is the
        # honest terminal state and no resolver exception occurred.
        crossref_discover.assert_not_called()
        self.assertNotEqual(result.get("via"), "resolver_exception")
        self.assertNotIn("resolver exception", str(result.get("reason") or ""))
        self.assertEqual(result["status"], "unverified")
        self.assertIsNone(result["via"])


class TestOfficialOpenAIReportPreference(unittest.TestCase):
    """The closed OpenAI catalogue route may outrank generic metadata only."""

    @staticmethod
    def _ref():
        return {
            "title": "Improving Language Understanding with Unsupervised Learning",
            "raw_entry": (
                "Alec Radford. Improving Language Understanding with "
                "Unsupervised Learning. Technical Report, 2018."
            ),
            "year": 2018,
        }

    @staticmethod
    def _current():
        return {
            "status": "resolved",
            "via": "semantic_scholar_search",
            "matched_title": "Improving Language Understanding by Generative Pre-Training",
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "title_overlap": 0.5,
                "score": 0.625,
                "author_match": True,
                "year_match": True,
            },
        }

    @staticmethod
    def _official_candidate():
        url = (
            "https://cdn.openai.com/research-covers/language-unsupervised/"
            "language_understanding_paper.pdf"
        )
        return {
            "status": "resolved",
            "via": "openai_reports_search",
            "matched_title": "Improving Language Understanding with Unsupervised Learning",
            "resolution_basis": "canonical_source",
            "existence_confidence": "high",
            "fulltext_links": [{
                "url": url,
                "content_type": "pdf",
                "identity_context": {
                    "provider": "openai_reports",
                    "title": "Improving Language Understanding with Unsupervised Learning",
                    "year": 2018,
                    "first_author": "radford",
                    "official": True,
                    "canonical_host": True,
                    "official_document_relation": "official_landing_page_links_exact_document",
                    "landing_page_url": "https://openai.com/index/language-unsupervised/",
                    "canonical_url": url,
                },
            }],
        }

    def test_exact_official_route_supersedes_actual_v17_metadata_candidate(self):
        current = self._current()
        candidate = self._official_candidate()

        out = resolve._adopt_preferred_metadata_candidate(self._ref(), current, candidate)

        self.assertIsNot(out, current)
        self.assertEqual(out["via"], "openai_reports_search")
        self.assertEqual(out["fulltext_links"], candidate["fulltext_links"])

    def test_incomplete_or_conflicting_openai_route_does_not_supersede(self):
        cases = {
            "missing_relation": lambda candidate: candidate["fulltext_links"][0]["identity_context"].pop("official_document_relation"),
            "changed_canonical_url": lambda candidate: candidate["fulltext_links"][0]["identity_context"].update({"canonical_url": "https://cdn.openai.com/other.pdf"}),
            "different_provider": lambda candidate: candidate["fulltext_links"][0]["identity_context"].update({"provider": "other"}),
            "different_catalogue_title": lambda candidate: candidate["fulltext_links"][0]["identity_context"].update({"title": "A Different OpenAI Report"}),
            "author_mismatch": lambda candidate: candidate["fulltext_links"][0]["identity_context"].update({"first_author": "other"}),
            "year_mismatch": lambda candidate: candidate["fulltext_links"][0]["identity_context"].update({"year": 2019}),
            "metadata_conflict": lambda candidate: candidate.update({"metadata_match": {"metadata_conflict": True}}),
            "ordinal_conflict": lambda candidate: candidate.update({"metadata_match": {"ordinal_conflict": True}}),
            "generic_canonical_candidate": lambda candidate: candidate.update({"via": "other_canonical_source"}),
            "additional_link": lambda candidate: candidate["fulltext_links"].append({"url": "https://cdn.openai.com/other.pdf", "content_type": "pdf"}),
        }
        for name, corrupt in cases.items():
            with self.subTest(name=name):
                candidate = self._official_candidate()
                corrupt(candidate)
                current = self._current()
                self.assertIs(
                    resolve._prefer_metadata_candidate(self._ref(), current, candidate),
                    current,
                )

    def test_exact_route_does_not_displace_non_metadata_winner(self):
        current = self._current()
        current["resolution_basis"] = "canonical_source"

        self.assertIs(
            resolve._prefer_metadata_candidate(self._ref(), current, self._official_candidate()),
            current,
        )
