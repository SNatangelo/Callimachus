#!/usr/bin/env python3
# tests/test_transport_review_tnet.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for the T-NET transport review batch (offline, fakes only)."""

from tests._bootstrap import *  # noqa: F401,F403

import email.message
import io
import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from unittest.mock import patch

import pytest

from core.fetch.extraction import fetch_html
from core.fetch.storage import fetch_cache
from core.fetch.transport import host_limiter
from core.fetch.transport import http as fetch_http
from core.fetch.transport import http_headers as hh
from core.fetch.transport import public_http
from core.resolve import http as resolve_http
from core.shared import http_body_limits


def _redirect(handler, url, location, **headers):
    req = urllib.request.Request(url)
    for name, value in headers.items():
        req.add_header(name.replace("_", "-"), value)
    return handler.redirect_request(req, io.BytesIO(b""), 302, "Found", {}, location)


class CredentialRedirectTests(unittest.TestCase):
    def setUp(self):
        self.handler = hh._ConsentCookieRedirectHandler()

    def test_x_api_key_stripped_on_cross_origin_redirect(self):
        new = _redirect(
            self.handler, "https://api.example/a", "https://other.example/b",
            X_Api_Key="secret",
        )
        self.assertNotIn("x-api-key", {k.lower() for k, _ in new.header_items()})

    def test_x_api_key_kept_on_same_origin_redirect(self):
        new = _redirect(
            self.handler, "https://api.example/a", "https://api.example/b",
            X_Api_Key="secret",
        )
        self.assertIn("x-api-key", {k.lower() for k, _ in new.header_items()})

    def test_credentialed_https_to_http_downgrade_is_refused(self):
        for location in ("http://api.example/b", "http://other.example/b"):
            with self.assertRaises(urllib.error.HTTPError):
                _redirect(
                    self.handler, "https://api.example/a", location,
                    X_Api_Key="secret",
                )

    def test_uncredentialed_downgrade_is_not_refused(self):
        new = _redirect(self.handler, "https://api.example/a", "http://api.example/b")
        self.assertEqual(new.full_url, "http://api.example/b")


class InvalidUrlTests(unittest.TestCase):
    def test_fetch_url_returns_transport_error_for_urls_urllib_rejects(self):
        limiter = host_limiter.HostLimiter()
        with patch.object(fetch_http._hosts_mod, "_shared_host_limiter", return_value=limiter):
            for url in ("http://[foo]/x", "http://exa[mple.org/x", "www.example.org/p.pdf"):
                result = fetch_http._fetch_url(url)
                self.assertIsNone(result["status"], url)
                self.assertEqual(result["transport_error"]["exception_type"], "ValueError")

    def test_cache_key_and_refdata_helpers_do_not_raise(self):
        from core.fetch import refdata

        bad = "http://[foo]/x"
        self.assertTrue(fetch_cache._normalized_url(bad).startswith("invalid-url:"))
        self.assertIsNone(fetch_cache._host(bad))
        self.assertFalse(refdata._is_doi_url(bad))
        self.assertFalse(refdata._looks_pdf_url(bad))
        self.assertEqual(refdata._host(bad), "")
        self.assertEqual(refdata._kind_from_url(bad), "landing")

    @pytest.mark.usefixtures("unknown_work")
    def test_fetch_fulltext_fails_the_reference_without_raising(self):
        import core.fetch as fetch

        with tempfile.TemporaryDirectory(dir=os.environ.get("TNET_TMP")) as run_dir:
            for url in ("http://[foo]/p.pdf", "http://exa[mple.org/p.html", "www.example.org/p.pdf"):
                ref = {
                    "id": "r1", "ref_id": "r1", "ref_number": 1,
                    "title": "A study of things in the wild", "year": 2020, "url": url,
                    "raw_entry": f"Doe J. A study of things in the wild. 2020. {url}",
                    "source_type": "web", "first_author": "Doe",
                }
                out = fetch.fetch_fulltext(
                    ref, run_dir, {"status": "unverified", "reason": "probe"}, mailto=None
                )
                self.assertEqual(out.get("status"), "download_error", url)
                self.assertTrue(out.get("failures"), url)


class CacheShapeTests(unittest.TestCase):
    def test_non_object_json_cache_file_is_a_miss(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TNET_TMP")) as tmp:
            ctx = fetch_cache.FetchRunContext()
            ctx._cache_dir = tmp
            key = ("GET", "https://x.example/", "document", "")
            for payload in ("null", "[]", "5", '"s"'):
                with open(ctx._disk_path(key), "w", encoding="utf-8") as handle:
                    handle.write(payload)
                self.assertIs(ctx._load_disk(key), fetch_cache._MISSING, payload)


class _PolicyRefusal:
    calls = 0


class ResolvePolicyRefusalTests(unittest.TestCase):
    def test_policy_refusal_is_not_retried_or_slept(self):
        calls = []

        def refuse(req, timeout=None):
            calls.append(1)
            raise public_http.PublicFetchPolicyError("public fetch policy denied: test")

        limiter = host_limiter.HostLimiter()
        with patch.object(resolve_http, "open_request", refuse), \
                patch.object(resolve_http, "_shared_host_limiter", return_value=limiter), \
                patch.object(resolve_http.time, "sleep", side_effect=AssertionError("slept")):
            with self.assertRaises(public_http.PublicFetchPolicyError):
                resolve_http._get("https://intra.example/x")
            with self.assertRaises(public_http.PublicFetchPolicyError):
                resolve_http._post_json("https://intra.example/x", {})
        self.assertEqual(len(calls), 2)


def _http_429(url, final_url, retry_after="120"):
    return urllib.error.HTTPError(
        final_url, 429, "Too Many Requests", {"Retry-After": retry_after}, io.BytesIO(b"")
    )


class RedirectTargetCooldownTests(unittest.TestCase):
    def _limiter(self):
        return host_limiter.HostLimiter(
            default_rate=host_limiter.HostRate.per_second(0),
            time_fn=lambda: 100.0, sleep_fn=lambda _s: None,
        )

    def test_resolve_429_cools_the_answering_host(self):
        limiter = self._limiter()

        def answer(req, timeout=None):
            raise _http_429(req.full_url, "https://publisher.example/a")

        with patch.object(resolve_http, "open_request", answer), \
                patch.object(resolve_http, "_shared_host_limiter", return_value=limiter), \
                patch.object(resolve_http.time, "sleep", lambda _s: None):
            with self.assertRaises(urllib.error.HTTPError):
                resolve_http._get("https://doi.example/10.1/a")
        self.assertGreater(limiter._states["publisher.example"].cooldown_until, 100.0)
        first = limiter._states.get("doi.example")
        self.assertTrue(first is None or first.cooldown_until <= 100.0)

    def test_fetch_429_cools_the_answering_host(self):
        limiter = self._limiter()

        def answer(req, timeout=None):
            raise _http_429(req.full_url, "https://publisher.example/a")

        with patch.object(fetch_http._hosts_mod, "_shared_host_limiter", return_value=limiter), \
                patch.object(fetch_http._http_headers_mod, "open_request", answer):
            result = fetch_http._fetch_url("https://doi.example/10.1/a")
        self.assertEqual(result["status"], 429)
        self.assertGreater(limiter._states["publisher.example"].cooldown_until, 100.0)
        first = limiter._states.get("doi.example")
        self.assertTrue(first is None or first.cooldown_until <= 100.0)


class LimiterBaselineTests(unittest.TestCase):
    def test_first_429_never_waits_less_than_baseline(self):
        limiter = host_limiter.HostLimiter(time_fn=lambda: 100.0, sleep_fn=lambda _s: None)
        limiter.cooldown("slow.example", 1.0)
        state = limiter._states["slow.example"]
        self.assertEqual(state.last_applied_seconds, host_limiter._ADAPTIVE_BASELINE_SECONDS)
        self.assertEqual(state.cooldown_until, 100.0 + host_limiter._ADAPTIVE_BASELINE_SECONDS)


class _Drip:
    """Response that trickles one byte per call and never ends."""

    headers = {}

    def read1(self, size=-1):
        time.sleep(0.02)
        return b"x"

    def read(self, size=-1):
        raise AssertionError("read() would block until size bytes arrive")

    def close(self):
        pass


class BodyDeadlineTests(unittest.TestCase):
    def test_slow_drip_body_hits_total_deadline(self):
        start = time.monotonic()
        with self.assertRaises(TimeoutError):
            http_body_limits.read_limited_body(
                _Drip(), limit_bytes=10_000_000, deadline=start + 0.3
            )
        self.assertLess(time.monotonic() - start, 3.0)

    def test_no_deadline_keeps_previous_behaviour(self):
        body = http_body_limits.read_limited_body(io.BytesIO(b"abc"), limit_bytes=10)
        self.assertEqual(body, b"abc")


class HtmlCharsetTests(unittest.TestCase):
    TEXT = "Les résultats de l'étude"

    def test_header_charset_wins(self):
        raw = f"<html><body>{self.TEXT}</body></html>".encode("latin-1")
        self.assertIn(self.TEXT, fetch_html.decode_html(raw, "text/html; charset=ISO-8859-1"))
        self.assertIn(
            self.TEXT, fetch_html.decode_textual_body(raw, "text/html; charset=iso-8859-1")
        )

    def test_meta_charset_and_bom_used_without_header(self):
        meta = f'<html><head><meta charset="windows-1252"></head><body>{self.TEXT}</body></html>'
        self.assertIn(self.TEXT, fetch_html.decode_html(meta.encode("cp1252"), "text/html"))
        utf16 = ("<html><body>" + self.TEXT + "</body></html>").encode("utf-16")
        self.assertIn(self.TEXT, fetch_html.decode_html(utf16, "text/html"))

    def test_unknown_or_binary_charset_falls_back_to_utf8(self):
        raw = f"<html><body>{self.TEXT}</body></html>".encode("utf-8")
        for ctype in ("text/html; charset=nope-9", "text/html; charset=rot13", "text/html"):
            self.assertIn(self.TEXT, fetch_html.decode_html(raw, ctype), ctype)

    def test_a_charset_no_page_is_written_in_is_ignored(self):
        page = f"<html><body>{self.TEXT} \\u0041 +AGE-</body></html>"
        for name in ("idna", "undefined", "punycode", "utf-7", "unicode_escape", "raw_unicode_escape"):
            decoded = fetch_html.decode_html(page.encode("utf-8"), f"text/html; charset={name}")
            self.assertEqual(decoded, page, name)
            tagged = f'<html><head><meta charset="{name}"></head><body>{self.TEXT}</body></html>'
            self.assertEqual(fetch_html.decode_html(tagged.encode("utf-8")), tagged, name)

    def test_byte_order_mark_outranks_the_header(self):
        page = f"<html><body>{self.TEXT}</body></html>"
        for encoding in ("utf-8-sig", "utf-16", "utf-32"):
            decoded = fetch_html.decode_html(page.encode(encoding), "text/html; charset=iso-8859-1")
            self.assertEqual(decoded, page, encoding)

    def test_page_charsets_of_other_scripts_are_read(self):
        for name, text in (
            ("Shift_JIS", "引用の検証"), ("EUC-KR", "인용 검증"), ("GB18030", "引文核查"),
            ("Big5", "引文查核"), ("KOI8-R", "Проверка ссылок"), ("windows-1253", "Έλεγχος"),
            ("ISO-8859-15", "œuvre"), ("TIS-620", "การอ้างอิง"),
        ):
            page = f"<html><body>{text}</body></html>"
            self.assertEqual(fetch_html.decode_html(page.encode(name), f"text/html; charset={name}"), page, name)


class _OkResponse:
    """Minimal successful response answered by ``final_url`` after a redirect."""

    status = 200

    def __init__(self, final_url, body=b"ok", content_type="application/json"):
        self.headers = email.message.Message()
        self.headers["Content-Type"] = content_type
        self._final_url = final_url
        self._body = io.BytesIO(body)

    def geturl(self):
        return self._final_url

    def read(self, size=-1):
        return self._body.read(size)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _unlimited_limiter():
    return host_limiter.HostLimiter(
        default_rate=host_limiter.HostRate.per_second(0),
        time_fn=lambda: 100.0, sleep_fn=lambda _s: None,
    )


class RedirectedRetryAdmissionTests(unittest.TestCase):
    """I-1: a 429 from the redirect target gates the retry, not just the origin."""

    def _assert_single_request(self, call):
        # A finite rate: an unlimited rule bypasses the cooldown check in acquire().
        limiter = host_limiter.HostLimiter(
            default_rate=host_limiter.HostRate.per_second(1000.0, capacity=1000.0),
            time_fn=lambda: 100.0, sleep_fn=lambda _s: None,
        )
        calls = []

        def answer(req, timeout=None):
            calls.append(req.full_url)
            raise _http_429(req.full_url, "https://publisher.example/a")

        with patch.object(resolve_http, "open_request", answer), \
                patch.object(resolve_http, "_shared_host_limiter", return_value=limiter), \
                patch.object(resolve_http.time, "sleep", lambda _s: None):
            with self.assertRaises(urllib.error.HTTPError):
                call()
        self.assertEqual(len(calls), 1, "retry must wait on the redirect target's cooldown")

    def test_resolve_get_does_not_retry_into_a_cooled_redirect_target(self):
        self._assert_single_request(lambda: resolve_http._get("https://doi.example/10.1/a"))

    def test_resolve_post_does_not_retry_into_a_cooled_redirect_target(self):
        self._assert_single_request(
            lambda: resolve_http._post_json("https://doi.example/10.1/a", {})
        )


class ForeignHostCooldownEpisodeTests(unittest.TestCase):
    """I-2: the foreign-host cooldown keeps the same-wave guard and closes episodes."""

    def test_wave_of_foreign_429s_is_one_episode(self):
        limiter = _unlimited_limiter()
        for _ in range(7):
            limiter.cooldown("publisher.example", 0.0, escalate_open_episode=False)
        state = limiter._states["publisher.example"]
        self.assertEqual(state.last_applied_seconds, host_limiter._ADAPTIVE_BASELINE_SECONDS)

    def test_resolve_wave_of_redirected_429s_does_not_escalate_target(self):
        limiter = _unlimited_limiter()
        for _ in range(3):
            err = _http_429("https://doi.example/a", "https://publisher.example/a", "0")
            resolve_http._cool_answering_host(
                limiter, err, "https://doi.example/a", "doi.example", 0.0, 1
            )
        state = limiter._states["publisher.example"]
        self.assertEqual(state.last_applied_seconds, host_limiter._ADAPTIVE_BASELINE_SECONDS)

    def test_fetch_wave_of_redirected_429s_does_not_escalate_target(self):
        limiter = _unlimited_limiter()
        for _ in range(3):
            err = _http_429("https://doi.example/a", "https://publisher.example/a", "0")
            fetch_http._cool_answering_host(
                limiter, "https://doi.example/a", err, "doi.example", 1
            )
        state = limiter._states["publisher.example"]
        self.assertEqual(state.last_applied_seconds, host_limiter._ADAPTIVE_BASELINE_SECONDS)

    def test_resolve_host_comparison_is_normalised(self):
        calls = []

        class Spy:
            def cooldown(self, host, wait, **kwargs):
                calls.append((host, kwargs))

        err = _http_429("https://x.example/a", "https://www.x.example/a")
        redirect = resolve_http._cool_answering_host(
            Spy(), err, "https://x.example/a", "x.example", 3.0, 7
        )
        self.assertIsNone(redirect)
        self.assertEqual(calls, [("x.example", {"admission_token": 7})])

    def test_success_on_redirect_target_closes_its_episode_in_fetch(self):
        limiter = _unlimited_limiter()
        limiter.cooldown("publisher.example", 0.0)
        self.assertTrue(limiter._states["publisher.example"].in_cooldown)
        with patch.object(fetch_http._hosts_mod, "_shared_host_limiter", return_value=limiter), \
                patch.object(
                    fetch_http._http_headers_mod, "open_request",
                    lambda req, timeout=None: _OkResponse("https://publisher.example/a"),
                ):
            for _ in range(host_limiter._ADAPTIVE_STABLE_SUCCESSES):
                result = fetch_http._fetch_url("https://doi.example/10.1/a")
                self.assertEqual(result["status"], 200)
        self.assertFalse(limiter._states["publisher.example"].in_cooldown)

    def test_success_on_redirect_target_closes_its_episode_in_resolve(self):
        limiter = _unlimited_limiter()
        limiter.cooldown("publisher.example", 0.0)
        with patch.object(resolve_http, "_shared_host_limiter", return_value=limiter), \
                patch.object(
                    resolve_http, "open_request",
                    lambda req, timeout=None: _OkResponse("https://publisher.example/a"),
                ):
            for _ in range(host_limiter._ADAPTIVE_STABLE_SUCCESSES):
                resolve_http._get("https://doi.example/10.1/a")
        self.assertFalse(limiter._states["publisher.example"].in_cooldown)


class DocumentTransferBudgetTests(unittest.TestCase):
    """I-3: documents get a longer total transfer budget than API bodies."""

    def test_deadline_helper_by_body_limit(self):
        doc = http_body_limits.HTTP_DOCUMENT_BODY_LIMIT
        meta = http_body_limits.HTTP_METADATA_BODY_LIMIT
        self.assertEqual(http_body_limits.total_read_deadline(10.0, 45, doc, 300), 310.0)
        self.assertEqual(http_body_limits.total_read_deadline(10.0, 12, meta, 300), 22.0)
        self.assertEqual(http_body_limits.total_read_deadline(10.0, 400, doc, 300), 410.0)
        self.assertEqual(fetch_http.TIMEOUT_DOCUMENT_TRANSFER, 300)
        self.assertEqual(resolve_http.TIMEOUT_DOCUMENT_TRANSFER, 300)

    def _deadline_budget(self, profile, accept, content_type, timeout):
        seen = []

        def fake_read(response, *, limit_bytes, headers=None, deadline=None):
            seen.append(deadline - time.monotonic())
            return b"%PDF-1.4"

        limiter = _unlimited_limiter()
        with patch.object(fetch_http._hosts_mod, "_shared_host_limiter", return_value=limiter), \
                patch.object(fetch_http, "_read_response_body", fake_read), \
                patch.object(
                    fetch_http._http_headers_mod, "open_request",
                    lambda req, timeout=None: _OkResponse(
                        req.full_url, content_type=content_type
                    ),
                ):
            fetch_http._get(
                "https://docs.example/p", accept=accept, timeout=timeout, profile=profile
            )
        return seen[0]

    def test_pdf_transfer_is_not_bounded_by_the_socket_timeout(self):
        budget = self._deadline_budget("pdf", "application/pdf", "application/pdf", 45)
        self.assertGreater(budget, 250.0)
        self.assertLessEqual(budget, 300.0)

    def test_api_json_transfer_keeps_the_socket_timeout_deadline(self):
        budget = self._deadline_budget("api", "application/json", "application/json", 12)
        self.assertGreater(budget, 5.0)
        self.assertLessEqual(budget, 12.0)


class ErrorBodyDeadlineTests(unittest.TestCase):
    """I-4: an HTTPError proxies read1 per instance; the deadline must still hold."""

    def test_slow_drip_error_body_hits_total_deadline(self):
        exc = urllib.error.HTTPError("http://x.example/", 500, "boom", {}, _Drip())
        self.assertFalse(callable(getattr(type(exc), "read1", None)))
        start = time.monotonic()
        with self.assertRaises(TimeoutError):
            http_body_limits.read_limited_body(
                exc, limit_bytes=10_000_000, headers=exc.headers, deadline=start + 0.3
            )
        self.assertLess(time.monotonic() - start, 3.0)

    def test_drip_error_body_through_open_and_read_is_cut_off(self):
        exc = urllib.error.HTTPError("http://x.example/", 500, "boom", {}, _Drip())

        def opener(req, timeout=None):
            raise exc

        limiter = host_limiter.HostLimiter(time_fn=lambda: 100.0, sleep_fn=lambda _s: None)
        req = urllib.request.Request("http://x.example/")
        start = time.monotonic()
        # A 0.3 s socket timeout also bounds the error-body deadline.
        result = fetch_http._open_and_read(
            opener, req, 0.3, "http://x.example/", limiter=limiter,
        )
        self.assertLess(time.monotonic() - start, 3.0)
        self.assertEqual(result["status"], 500)
        self.assertEqual(result["body"], b"")


if __name__ == "__main__":
    unittest.main()
