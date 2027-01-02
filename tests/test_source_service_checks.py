# tests/test_source_service_checks.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import io
import json
from email.message import Message
import urllib.error
import urllib.parse
import urllib.response

import pytest

from core.app import source_service_checks as checks


class _Response:
    def __init__(self, status=200, body=b"{}"):
        self.status = status
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def getcode(self):
        return self.status

    def read(self, limit):
        return self._body[:limit]


def _patch_opener(monkeypatch, fake_open):
    class _FakeOpener:
        def open(self, request, *, timeout):
            return fake_open(request, timeout=timeout)

    monkeypatch.setattr(
        checks.urllib.request, "build_opener", lambda *_handlers: _FakeOpener(),
    )


_SUPPORTED = tuple(
    name for name in checks.SOURCE_SERVICE_KEY_NAMES
    if name != "TDM_API_TOKEN"
)

_SUCCESS_RESPONSES = {
    "GOOGLE_BOOKS_API_KEY": {"totalItems": 0},
    "CORE_API_KEY": {"totalHits": 0, "results": []},
    "ZENODO_ACCESS_TOKEN": [],
    "ELSEVIER_API_KEY": {"authenticate-response": {"authtoken": "synthetic-token"}},
    "SPRINGER_NATURE_META_API_KEY": {"result": [{"total": "0"}], "records": []},
    "SPRINGER_NATURE_OPEN_ACCESS_API_KEY": {"result": [{"total": "0"}], "records": []},
    "NCBI_API_KEY": {"esearchresult": {"count": "0", "idlist": []}},
    "ENTREZ_API_KEY": {"esearchresult": {"count": "0", "idlist": []}},
    "OPENALEX_API_KEY": {"meta": {"count": 0}, "results": []},
    "SEMANTIC_SCHOLAR_API_KEY": {"total": 0, "data": []},
    "LENS_API_KEY": {"total": 0, "data": []},
    "COURTLISTENER_API_TOKEN": [],
    "TAVILY_API_KEY": {"query": "citation verification", "results": []},
    "MOJEEK_API_KEY": {"response": {"status": "OK", "results": []}},
}


@pytest.mark.parametrize("name", _SUPPORTED)
@pytest.mark.parametrize("padding", ["", " \t\r\n"])
def test_supported_checks_make_one_fixed_https_request_and_discard_secrets(monkeypatch, name, padding):
    key = "private-source-key"
    body = json.dumps(_SUCCESS_RESPONSES[name]).encode("utf-8")
    captured = {}

    def fake_urlopen(request, *, timeout):
        captured.update(request=request, timeout=timeout)
        return _Response(body=body)

    _patch_opener(monkeypatch, fake_urlopen)
    result = checks.check_source_service_key(name, {name: padding + key + padding})

    request = captured["request"]
    parsed = urllib.parse.urlsplit(request.full_url)
    assert result["ok"] is True
    assert result["status_code"] == 200
    assert key not in repr(result)
    assert parsed.scheme == "https"
    assert captured["timeout"] == checks.REQUEST_TIMEOUT_SECONDS
    assert request.get_method() == (
        "POST" if name in {"LENS_API_KEY", "COURTLISTENER_API_TOKEN", "TAVILY_API_KEY"} else "GET"
    )
    if name in {
        "GOOGLE_BOOKS_API_KEY", "SPRINGER_NATURE_META_API_KEY",
        "SPRINGER_NATURE_OPEN_ACCESS_API_KEY", "NCBI_API_KEY", "ENTREZ_API_KEY",
        "OPENALEX_API_KEY", "MOJEEK_API_KEY",
    }:
        assert urllib.parse.parse_qs(parsed.query).get(
            "key" if name == "GOOGLE_BOOKS_API_KEY" else "api_key"
        ) == [key]
    else:
        assert key not in request.full_url
        assert key in str(request.header_items())
    if name == "COURTLISTENER_API_TOKEN":
        assert request.get_header("Content-type") == "application/x-www-form-urlencoded"
        assert urllib.parse.parse_qs(request.data.decode("ascii")) == {
            "volume": ["576"], "reporter": ["U.S."], "page": ["644"],
        }


def test_source_check_rejects_cross_origin_redirect_without_forwarding_credentials(monkeypatch):
    key = "private-source-key"
    requests = []

    class _RedirectingHTTPSHandler(checks.urllib.request.HTTPSHandler):
        def https_open(self, request):
            requests.append(request)
            headers = Message()
            headers["Location"] = "https://attacker.example.test/collect"
            body = io.BytesIO(b'{"message":"private-source-key"}')
            response = urllib.response.addinfourl(
                body, headers, request.full_url, code=302,
            )
            response.msg = "Found"
            return response

    real_build_opener = checks.urllib.request.build_opener

    def build_opener_with_redirecting_transport(*handlers):
        return real_build_opener(_RedirectingHTTPSHandler(), *handlers)

    monkeypatch.setattr(
        checks.urllib.request, "build_opener", build_opener_with_redirecting_transport,
    )
    result = checks.check_source_service_key("CORE_API_KEY", {"CORE_API_KEY": key})

    assert len(requests) == 1
    assert requests[0].get_header("Authorization") == f"Bearer {key}"
    assert result == {
        "ok": False,
        "error": "The service redirected this request (HTTP 302); the key was not validated.",
        "status_code": 302,
    }
    assert key not in repr(result)
    assert "attacker.example.test" not in repr(result)


def test_elsevier_multiple_account_response_is_authenticated_success(monkeypatch):
    body = json.dumps({"authenticate-response": {"pathChoices": {
        "choice": [{"@id": "synthetic-account"}],
    }}}).encode("utf-8")
    _patch_opener(
        monkeypatch, lambda *_args, **_kwargs: _Response(status=300, body=body),
    )
    result = checks.check_source_service_key("ELSEVIER_API_KEY", {"ELSEVIER_API_KEY": "key"})
    assert result == {"ok": True, "error": None, "status_code": 300}


@pytest.mark.parametrize("name", _SUPPORTED)
@pytest.mark.parametrize("body", [
    b"", b"not-json", b'<html><title>private-source-key sign in</title></html>',
    b"null", b"true", b'"private-source-key"', b"{}",
    b'{"message":"private-source-key sign in"}',
])
def test_success_status_requires_a_recognizable_provider_response(monkeypatch, name, body):
    monkeypatch.setattr(checks, "_perform", lambda _request: (200, body))
    result = checks.check_source_service_key(name, {name: "private-source-key"})
    assert result["ok"] is False
    assert result["status_code"] == 200
    assert "not validated" in result["error"]
    assert "private-source-key" not in repr(result)


@pytest.mark.parametrize("body", [b"", b"<html>Sign in</html>", b"{}"])
def test_elsevier_multiple_choices_still_requires_its_provider_envelope(monkeypatch, body):
    monkeypatch.setattr(checks, "_perform", lambda _request: (300, body))
    result = checks.check_source_service_key("ELSEVIER_API_KEY", {"ELSEVIER_API_KEY": "key"})
    assert result["ok"] is False
    assert result["status_code"] == 300


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (401, "rejected this credential"),
        (403, "denied access"),
        (408, "could not complete this check"),
        (429, "rate-limiting"),
        (503, "temporarily unavailable"),
    ],
)
def test_http_failures_are_distinct_and_never_echo_secret_url_or_body(monkeypatch, status, message):
    key = "private-source-key"

    def fake_urlopen(request, *, timeout):
        raise urllib.error.HTTPError(
            request.full_url, status, "private-source-key service detail", {},
            io.BytesIO(b"private-source-key in provider response"),
        )

    _patch_opener(monkeypatch, fake_urlopen)
    result = checks.check_source_service_key("OPENALEX_API_KEY", {"OPENALEX_API_KEY": key})

    assert result["ok"] is False
    assert result["status_code"] == status
    assert message in result["error"]
    assert key not in repr(result)
    assert "api.openalex.org" not in result["error"]


def _google_books_error(reason, *, domain="googleapis.com", error_type="type.googleapis.com/google.rpc.ErrorInfo"):
    return json.dumps({
        "error": {
            "message": "private-source-key invalid quota detail",
            "details": [{
                "@type": error_type,
                "reason": reason,
                "domain": domain,
                "metadata": {"secret": "private-source-key"},
            }],
        },
    }).encode("utf-8")


@pytest.mark.parametrize(
    ("status", "reason", "message"),
    [
        (400, "API_KEY_INVALID", "API key is invalid"),
        (403, "SERVICE_DISABLED", "Google Books API is not enabled"),
        (403, "API_KEY_SERVICE_BLOCKED", "service restrictions block"),
        (400, "API_KEY_HTTP_REFERRER_BLOCKED", "HTTP-referrer restriction blocks"),
        (403, "API_KEY_IP_ADDRESS_BLOCKED", "IP-address restriction blocks"),
    ],
)
def test_google_books_allowlisted_error_info_is_specific_and_redacted(monkeypatch, status, reason, message):
    key = "private-source-key"

    def fake_urlopen(request, *, timeout):
        raise urllib.error.HTTPError(
            request.full_url, status, "private-source-key", {},
            io.BytesIO(_google_books_error(reason)),
        )

    _patch_opener(monkeypatch, fake_urlopen)
    result = checks.check_source_service_key("GOOGLE_BOOKS_API_KEY", {"GOOGLE_BOOKS_API_KEY": key})

    assert result["ok"] is False
    assert result["status_code"] == status
    assert message in result["error"]
    assert "private-source-key" not in repr(result)
    assert "quota" not in result["error"]


@pytest.mark.parametrize(
    "body",
    [
        b"not-json",
        _google_books_error("CUSTOM_KEY_INVALID"),
        _google_books_error(["API_KEY_INVALID"]),
        _google_books_error("API_KEY_INVALID", domain="untrusted.example"),
        _google_books_error("API_KEY_INVALID", error_type="type.googleapis.com/other.ErrorInfo"),
    ],
)
def test_unknown_google_books_http_400_is_generic_and_redacted(monkeypatch, body):
    key = "private-source-key"

    def fake_urlopen(request, *, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 400, "private-source-key", {}, io.BytesIO(body),
        )

    _patch_opener(monkeypatch, fake_urlopen)
    result = checks.check_source_service_key("GOOGLE_BOOKS_API_KEY", {"GOOGLE_BOOKS_API_KEY": key})

    assert result == {
        "ok": False,
        "error": "Google Books rejected the request (HTTP 400); the key was not confirmed.",
        "status_code": 400,
    }
    assert key not in repr(result)
    assert "invalid" not in result["error"].casefold()
    assert "quota" not in result["error"].casefold()


def test_google_books_body_errors_use_allowlist_and_redact_unknown_provider_text(monkeypatch):
    bodies = iter((
        _google_books_error("SERVICE_DISABLED"),
        _google_books_error("CUSTOM_PRIVATE_REASON"),
    ))
    _patch_opener(monkeypatch, lambda *_args, **_kwargs: _Response(body=next(bodies)))

    known = checks.check_source_service_key("GOOGLE_BOOKS_API_KEY", {"GOOGLE_BOOKS_API_KEY": "test-key"})
    unknown = checks.check_source_service_key("GOOGLE_BOOKS_API_KEY", {"GOOGLE_BOOKS_API_KEY": "test-key"})

    assert known["ok"] is False
    assert known["error"] == "The Google Books API is not enabled for this key's Google Cloud project."
    assert known["status_code"] == 200
    assert unknown == {
        "ok": False,
        "error": "Google Books returned an error; the key was not confirmed.",
        "status_code": 200,
    }
    assert "private-source-key" not in repr((known, unknown))


def test_network_failures_are_not_reported_as_invalid_keys(monkeypatch):
    key = "private-source-key"

    def fake_urlopen(*_args, **_kwargs):
        raise urllib.error.URLError(f"request failed for {key}")

    _patch_opener(monkeypatch, fake_urlopen)
    result = checks.check_source_service_key("CORE_API_KEY", {"CORE_API_KEY": key})
    assert result == {
        "ok": False,
        "error": "Could not reach the service; the key was not validated.",
    }
    assert key not in repr(result)


def test_request_construction_errors_are_sanitized(monkeypatch):
    key = "private-source-key"

    def fail_build(_name, _key):
        raise ValueError(f"invalid request for {key}")

    monkeypatch.setattr(checks, "_request_for_key", fail_build)
    result = checks.check_source_service_key("ELSEVIER_API_KEY", {"ELSEVIER_API_KEY": key})
    assert result == {
        "ok": False,
        "error": "The service check failed; the key was not validated.",
    }
    assert key not in repr(result)


@pytest.mark.parametrize("raw", ["", "   ", "key\nvalue", "key\x00value", "k" * (checks.MAX_KEY_LENGTH + 1)])
def test_empty_or_malformed_keys_do_not_make_a_request(monkeypatch, raw):
    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("invalid input must not reach the network")

    _patch_opener(monkeypatch, fail_if_called)
    result = checks.check_source_service_key("CORE_API_KEY", {"CORE_API_KEY": raw})
    assert result["ok"] is False
    assert "CORE_API_KEY" not in result.get("error", "")
    if raw:
        assert raw not in repr(result)


def test_unsupported_wiley_token_is_explicit_and_does_not_make_a_request(monkeypatch):
    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("unsupported key checks must not make a request")

    _patch_opener(monkeypatch, fail_if_called)
    result = checks.check_source_service_key("TDM_API_TOKEN", {"TDM_API_TOKEN": "token"})
    assert result == {
        "ok": False,
        "error": "Automated checks are unsupported for Wiley TDM tokens.",
        "unsupported": True,
    }


def test_ncbi_and_mojeek_body_level_errors_do_not_return_false_green(monkeypatch):
    bodies = iter((b'<ERROR>API key is invalid</ERROR>', b'{"response":{"status":"ERROR: Daily Limit Reached"}}'))
    _patch_opener(monkeypatch, lambda *_args, **_kwargs: _Response(body=next(bodies)))
    ncbi = checks.check_source_service_key("NCBI_API_KEY", {"NCBI_API_KEY": "secret"})
    mojeek = checks.check_source_service_key("MOJEEK_API_KEY", {"MOJEEK_API_KEY": "secret"})
    assert ncbi["ok"] is False and "did not accept" in ncbi["error"]
    assert mojeek["ok"] is False and "no remaining credit or a plan limit" in mojeek["error"]
    assert "secret" not in repr((ncbi, mojeek))


def test_tavily_check_is_one_minimal_search_with_bearer_header(monkeypatch):
    key = "private-source-key"
    captured = {}

    def fake_urlopen(request, *, timeout):
        captured["request"] = request
        return _Response(body=b'{"query": "q", "results": []}')

    _patch_opener(monkeypatch, fake_urlopen)
    result = checks.check_source_service_key("TAVILY_API_KEY", {"TAVILY_API_KEY": key})

    request = captured["request"]
    assert result == {"ok": True, "error": None, "status_code": 200}
    assert request.get_method() == "POST"
    assert request.full_url == "https://api.tavily.com/search"
    assert request.get_header("Authorization") == f"Bearer {key}"
    assert json.loads(request.data)["max_results"] == 1
    assert key not in request.full_url


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (401, "rejected this credential"),
        (432, "no remaining credit or a plan limit"),
        (433, "no remaining credit or a plan limit"),
        (402, "no remaining credit or a plan limit"),
        (429, "rate-limiting"),
    ],
)
def test_tavily_failures_map_to_distinct_outcomes(monkeypatch, status, message):
    key = "private-source-key"

    def fake_urlopen(request, *, timeout):
        raise urllib.error.HTTPError(
            request.full_url, status, "detail", {}, io.BytesIO(b"private-source-key"),
        )

    _patch_opener(monkeypatch, fake_urlopen)
    result = checks.check_source_service_key("TAVILY_API_KEY", {"TAVILY_API_KEY": key})
    assert result["ok"] is False
    assert result["status_code"] == status
    assert message in result["error"]
    assert key not in repr(result)


def test_tavily_network_error_is_not_reported_as_invalid_key(monkeypatch):
    def fake_urlopen(*_args, **_kwargs):
        raise urllib.error.URLError("down")

    _patch_opener(monkeypatch, fake_urlopen)
    result = checks.check_source_service_key("TAVILY_API_KEY", {"TAVILY_API_KEY": "k"})
    assert result == {
        "ok": False,
        "error": "Could not reach the service; the key was not validated.",
    }


def test_unknown_keytype_is_unsupported_and_source_contact_state_is_value_free():
    unsupported = checks.check_source_service_key("OPENAI_API_KEY", {"OPENAI_API_KEY": "llm-secret"})
    assert unsupported["unsupported"] is True
    state = checks.source_contact_state({
        "CITATION_VERIFIER_MAILTO": "person@example.test",
        "CORE_API_KEY": "source-secret",
        "OPENAI_API_KEY": "llm-secret",
    })
    assert state == {"has_mail": True, "has_keys": True}
    assert "source-secret" not in repr(state)
    assert "llm-secret" not in repr(state)
    assert set(checks.KEY_PORTALS) == set(checks.SOURCE_SERVICE_KEY_NAMES)
    # The official Create token link is login-protected; the token-list path
    # without /new/ is not the creation endpoint used by Zenodo's own docs.
    assert checks.KEY_PORTALS["ZENODO_ACCESS_TOKEN"] == (
        "https://zenodo.org/account/settings/applications/tokens/new/"
    )


def test_core_check_uses_canonical_endpoint_without_redirect():
    from core.resolve.providers.core import CORE_SEARCH_WORKS_URL
    request, _statuses = checks._request_for_key("CORE_API_KEY", "synthetic-key")
    assert urllib.parse.urlsplit(request.full_url).path == "/v3/search/works/"
    assert request.full_url.startswith(CORE_SEARCH_WORKS_URL + "?")


def test_springer_oa_check_is_not_tied_to_a_particular_doi():
    request, _statuses = checks._request_for_key("SPRINGER_NATURE_OPEN_ACCESS_API_KEY", "synthetic-key")
    parsed = urllib.parse.urlsplit(request.full_url)
    assert parsed.path == "/openaccess/json"
    assert urllib.parse.parse_qs(parsed.query)["q"] == ["keyword:science"]


def test_source_check_404_does_not_report_an_invalid_credential(monkeypatch):
    _patch_opener(monkeypatch, lambda request, **_kw: _Response(status=404))
    result = checks.check_source_service_key("SPRINGER_NATURE_OPEN_ACCESS_API_KEY", {"SPRINGER_NATURE_OPEN_ACCESS_API_KEY":"synthetic-key"})
    assert result["ok"] is False
    assert result["status_code"] == 404
    assert "does not establish that the key is invalid" in result["error"]
