#!/usr/bin/env python3
# tests/test_search_backends.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pluggable search backends (core.search).

The contract these tests pin is the one the callers depend on: a list means the
engine answered, `None` means none of them would. Collapsing the two turns an
outage into "the web knows nothing about this", which downstream becomes a claim
that a cited report does not exist. Fully offline — no key, no network.
"""

import json
from pathlib import Path
import unittest
import urllib.error

from tests._bootstrap import *  # noqa: F401,F403

from core import search as S
from core.search import router as R
from core.search import transport as T
from core.search.backends import mojeek, tavily


def _reply(status, payload):
    """A stand-in for one HTTP round trip."""
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return lambda url, **kwargs: (status, body)



class PackageLayoutTests(unittest.TestCase):
    def test_package_init_exposes_only_the_public_router_api(self):
        self.assertEqual(S.__all__, ("backend_order", "search"))
        for private_name in (
            "_request",
            "_answered",
            "_tavily",
            "_mojeek",
        ):
            self.assertFalse(hasattr(S, private_name))

        package_dir = Path(S.__file__).resolve().parent
        for relative_path in (
            "router.py",
            "transport.py",
            "backends/tavily.py",
            "backends/mojeek.py",
        ):
            self.assertTrue((package_dir / relative_path).is_file())
        self.assertFalse((package_dir / "backends" / "html.py").exists())


class BackendOrderTests(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in
                       (R.ENV_BACKENDS, tavily.ENV_TAVILY_KEY, mojeek.ENV_MOJEEK_KEY)}

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_default_order_is_the_two_keyed_apis_only(self):
        os.environ.pop(R.ENV_BACKENDS, None)
        self.assertEqual(S.backend_order(), ["tavily", "mojeek"])

    def test_the_removed_html_backend_cannot_be_requested(self):
        os.environ[R.ENV_BACKENDS] = "html,duckduckgo,tavily"
        self.assertEqual(S.backend_order(), ["tavily"])

    def test_order_is_configurable_and_unknown_names_are_dropped(self):
        os.environ[R.ENV_BACKENDS] = "mojeek, nonesuch ,tavily"
        self.assertEqual(S.backend_order(), ["mojeek", "tavily"])


class BackendTests(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in
                       (R.ENV_BACKENDS, tavily.ENV_TAVILY_KEY, mojeek.ENV_MOJEEK_KEY)}
        self._req = T._request

    def tearDown(self):
        T._request = self._req
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    # --- credentials -------------------------------------------------------
    def test_backend_without_a_key_stands_down_instead_of_failing(self):
        os.environ.pop(tavily.ENV_TAVILY_KEY, None)
        os.environ.pop(mojeek.ENV_MOJEEK_KEY, None)
        called = []
        T._request = lambda *a, **k: called.append(a) or None
        self.assertIsNone(tavily.search("q", 5))
        self.assertIsNone(mojeek.search("q", 5))
        self.assertEqual(called, [])  # no request is attempted at all

    # --- parsing -----------------------------------------------------------
    def test_tavily_results_are_normalised(self):
        os.environ[tavily.ENV_TAVILY_KEY] = "tvly-test"
        T._request = _reply(200, {"results": [
            {"title": "WHO bacterial priority pathogens list",
             "url": "https://www.who.int/publications/i/item/9789240093461"},
            {"title": "No url here"},
        ]})
        out = tavily.search("who list", 5)
        self.assertEqual(out, [{"url": "https://www.who.int/publications/i/item/9789240093461",
                                "title": "WHO bacterial priority pathogens list"}])

    def test_mojeek_results_are_normalised_from_its_nested_shape(self):
        os.environ[mojeek.ENV_MOJEEK_KEY] = "mj-test"
        T._request = _reply(200, {"response": {"results": [
            {"url": "https://www.who.int/x", "title": "A report", "desc": "..."},
        ]}})
        self.assertEqual(mojeek.search("q", 5),
                         [{"url": "https://www.who.int/x", "title": "A report"}])

    # --- refusal vs emptiness ---------------------------------------------
    def test_http_202_is_a_refusal_not_an_empty_answer(self):
        # 202 means "accepted, no results yet", never a genuine empty answer.
        os.environ[tavily.ENV_TAVILY_KEY] = "tvly-test"
        T._request = _reply(202, b"<html>accepted, try later</html>")
        self.assertIsNone(tavily.search("q", 5))

    def test_error_statuses_and_dead_connections_are_refusals(self):
        os.environ[mojeek.ENV_MOJEEK_KEY] = "mj-test"
        for status in (429, 500, 403):
            T._request = _reply(status, {"response": {"results": []}})
            self.assertIsNone(mojeek.search("q", 5), f"HTTP {status}")
        T._request = lambda *a, **k: None          # connection never completed
        self.assertIsNone(mojeek.search("q", 5))

    def test_malformed_json_is_a_refusal_not_an_empty_answer(self):
        os.environ[tavily.ENV_TAVILY_KEY] = "tvly-test"
        T._request = _reply(200, b"<html>not json at all</html>")
        self.assertIsNone(tavily.search("q", 5))

    def test_an_engine_that_answers_with_nothing_returns_an_empty_list(self):
        os.environ[tavily.ENV_TAVILY_KEY] = "tvly-test"
        T._request = _reply(200, {"results": []})
        self.assertEqual(tavily.search("q", 5), [])


class FallThroughTests(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in
                       (R.ENV_BACKENDS, tavily.ENV_TAVILY_KEY, mojeek.ENV_MOJEEK_KEY)}
        self._backends = dict(R._BACKENDS)
        self._request = T._request

    def tearDown(self):
        R._BACKENDS.clear(); R._BACKENDS.update(self._backends)
        T._request = self._request
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _wire(self, tavily, mojeek):
        calls = []
        def mk(name, value):
            def fn(q, n):
                calls.append(name)
                return value
            return fn
        R._BACKENDS["tavily"] = mk("tavily", tavily)
        R._BACKENDS["mojeek"] = mk("mojeek", mojeek)
        os.environ[R.ENV_BACKENDS] = "tavily,mojeek"
        return calls

    def test_no_configured_key_is_unavailable_never_a_silent_empty_result(self):
        os.environ.pop(R.ENV_BACKENDS, None)
        os.environ[tavily.ENV_TAVILY_KEY] = ""
        os.environ[mojeek.ENV_MOJEEK_KEY] = ""
        T._request = lambda *a, **k: self.fail("no request without a key")
        results, provenance = R.search_with_provenance("unlikely query")
        self.assertIsNone(results)
        self.assertEqual(provenance["selected_backend"], None)
        self.assertEqual(provenance["outcome"], "refused")
        self.assertEqual([a["backend"] for a in provenance["attempts"]], ["tavily", "mojeek"])

    def test_malformed_provider_payloads_fall_through_to_a_live_backend(self):
        hit = [{"url": "https://search.example/result", "title": "result"}]
        malformed = (
            ("tavily", None),
            ("tavily", False),
            ("tavily", 0),
            ("tavily", "scalar"),
            ("tavily", []),
            ("tavily", {"results": [None, {"title": "missing URL"}]}),
            ("tavily", {"results": [{"url": 17, "title": "invalid URL"}]}),
            ("tavily", {"results": [{"url": "https://search.example/x", "title": 17}]}),
            ("mojeek", None),
            ("mojeek", False),
            ("mojeek", 0),
            ("mojeek", "scalar"),
            ("mojeek", []),
            ("mojeek", {"response": ["not an object"]}),
            ("mojeek", {"response": "not an object"}),
            ("mojeek", {"response": {"results": [None, {"title": "missing URL"}]}}),
            ("mojeek", {"response": {"results": [{"url": 17, "title": "invalid URL"}]}}),
            ("mojeek", {"response": {"results": [{"url": "https://search.example/x", "title": 17}]}}),
        )
        for provider, payload in malformed:
            with self.subTest(provider=provider, payload=payload):
                fallback = "mojeek" if provider == "tavily" else "tavily"
                backend = tavily.search if provider == "tavily" else mojeek.search
                R._BACKENDS[provider] = backend
                R._BACKENDS[fallback] = lambda _query, _max_results: hit
                os.environ[R.ENV_BACKENDS] = f"{provider},{fallback}"
                os.environ[tavily.ENV_TAVILY_KEY] = "tvly-test"
                os.environ[mojeek.ENV_MOJEEK_KEY] = "mj-test"
                T._request = _reply(200, payload)
                results, provenance = R.search_with_provenance("q")
                self.assertEqual(results, hit)
                self.assertEqual(provenance["selected_backend"], fallback)
                self.assertEqual(provenance["attempts"][0]["outcome"], "refused")

    def test_a_refusing_backend_falls_through_to_the_next(self):
        hit = [{"url": "https://who.int/x", "title": "t"}]
        calls = self._wire(tavily=None, mojeek=hit)
        self.assertEqual(S.search("q"), hit)
        self.assertEqual(calls, ["tavily", "mojeek"])

    def test_the_first_backend_that_answers_wins(self):
        first = [{"url": "https://a.example/1", "title": "a"}]
        calls = self._wire(tavily=first, mojeek=[{"url": "https://b.example/2", "title": "b"}])
        self.assertEqual(S.search("q"), first)
        self.assertEqual(calls, ["tavily"])

    def test_a_genuine_empty_answer_stops_the_chain(self):
        # Asking the next engine the same question would turn a real absence into
        # a wider net, and a weaker claim about what was actually found.
        calls = self._wire(tavily=[], mojeek=[{"url": "https://b.example/2", "title": "b"}])
        self.assertEqual(S.search("q"), [])
        self.assertEqual(calls, ["tavily"])

    def test_all_backends_refusing_yields_none_not_an_empty_list(self):
        calls = self._wire(tavily=None, mojeek=None)
        self.assertIsNone(S.search("q"))
        self.assertEqual(calls, ["tavily", "mojeek"])

    def test_results_are_capped_and_urlless_entries_dropped(self):
        many = [{"url": f"https://e.example/{i}", "title": str(i)} for i in range(10)]
        self._wire(tavily=many + [{"title": "no url"}], mojeek=None)
        self.assertEqual(len(S.search("q", max_results=3)), 3)

    def test_an_empty_query_never_reaches_a_backend(self):
        calls = self._wire(tavily=None, mojeek=None)
        self.assertEqual(S.search("   "), [])
        self.assertEqual(calls, [])

    def test_run_directory_reaches_the_selected_backend(self):
        seen = {}

        def backend(query, max_results, *, run_dir):
            seen.update({
                "query": query,
                "max_results": max_results,
                "run_dir": run_dir,
            })
            return []

        R._BACKENDS["tavily"] = backend
        os.environ[R.ENV_BACKENDS] = "tavily"

        self.assertEqual(S.search("q", max_results=3, run_dir="runs/test"), [])
        self.assertEqual(seen, {
            "query": "q", "max_results": 3, "run_dir": "runs/test",
        })

    def test_provenance_reports_each_transport_outcome_and_selected_backend(self):
        hit = [{"url": "https://who.int/x", "title": "t"}]

        def refused(_query, _max_results):
            T._observe(429, urllib.error.HTTPError("https://search.test", 429, "", {}, None))
            return None

        def answered(_query, _max_results):
            T._observe(200, None)
            return hit

        R._BACKENDS["tavily"] = refused
        R._BACKENDS["mojeek"] = answered
        os.environ[R.ENV_BACKENDS] = "tavily,mojeek"

        results, provenance = R.search_with_provenance("q")

        self.assertEqual(results, hit)
        self.assertEqual(provenance, {
            "outcome": "answered",
            "selected_backend": "mojeek",
            "attempts": [
                {"backend": "tavily", "outcome": "refused",
                 "transport_outcome": "http_error", "http_status": 429},
                {"backend": "mojeek", "outcome": "answered",
                 "transport_outcome": "response", "http_status": 200},
            ],
        })


class InstitutionalWiringTests(unittest.TestCase):
    """The resolver must keep reporting a refusal as retryable, not as absence."""

    def setUp(self):
        from core.resolve.providers import institutional as I
        self.I = I
        self._backends = dict(R._BACKENDS)
        self._order = os.environ.get(R.ENV_BACKENDS)

    def tearDown(self):
        R._BACKENDS.clear(); R._BACKENDS.update(self._backends)
        if self._order is None:
            os.environ.pop(R.ENV_BACKENDS, None)
        else:
            os.environ[R.ENV_BACKENDS] = self._order

    _WHO = {
        "raw_entry": "World Health Organization. WHO bacterial priority pathogens list, 2024.",
        "title": "WHO bacterial priority pathogens list",
        "year": 2024,
    }

    def test_resolver_recovers_a_report_through_the_backend_chain(self):
        os.environ[R.ENV_BACKENDS] = "tavily"
        R._BACKENDS["tavily"] = lambda q, n: [
            {"url": "https://www.thelancet.com/commentary", "title": "A commentary on the WHO list"},
            {"url": "https://www.who.int/publications/i/item/9789240093461",
             "title": "WHO bacterial priority pathogens list, 2024"},
        ]
        out = self.I.discover(self._WHO)
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["fulltext_links"][0]["url"],
                         "https://www.who.int/publications/i/item/9789240093461")

    def test_every_backend_refusing_is_unresolved_not_a_missing_report(self):
        os.environ[R.ENV_BACKENDS] = "tavily,mojeek"
        R._BACKENDS["tavily"] = lambda q, n: None
        R._BACKENDS["mojeek"] = lambda q, n: None
        self.assertEqual(self.I.discover(self._WHO)["status"], "unresolved")

    def test_a_genuinely_empty_web_stays_unverified(self):
        os.environ[R.ENV_BACKENDS] = "tavily"
        R._BACKENDS["tavily"] = lambda q, n: []
        self.assertEqual(self.I.discover(self._WHO)["status"], "unverified")


class WebSearchKeyHelperTests(unittest.TestCase):
    def test_env_names_match_the_backends(self):
        from core.search import keys
        self.assertEqual(keys.WEB_SEARCH_KEY_ENVS,
                         (tavily.ENV_TAVILY_KEY, mojeek.ENV_MOJEEK_KEY))

    def test_configured_only_with_a_non_blank_tavily_or_mojeek_key(self):
        from core.search.keys import web_search_key_configured as configured
        self.assertFalse(configured({}))
        self.assertFalse(configured({"TAVILY_API_KEY": "  ", "MOJEEK_API_KEY": ""}))
        self.assertFalse(configured({"CORE_API_KEY": "x"}))
        self.assertTrue(configured({"TAVILY_API_KEY": "tvly-x"}))
        self.assertTrue(configured({"MOJEEK_API_KEY": " mj "}))


if __name__ == "__main__":
    unittest.main()
