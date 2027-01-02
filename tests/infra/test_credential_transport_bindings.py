# tests/infra/test_credential_transport_bindings.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Credential selection uses real provider seams and never persists values."""

from __future__ import annotations

from contextlib import contextmanager
import io
import json
from pathlib import Path
from types import SimpleNamespace
import urllib.error
import urllib.parse

import pytest

from core.fetch.fallbacks import preview
from core.fetch.transport import http as fetch_http
from core.infra.credential_catalog import (
    credential_catalog,
    capture_credential_inventory,
)
from core.infra.db.repository import RunRepository
from core.resolve import books, providers
from core.resolve import service as resolve_service
from core.resolve import transport_telemetry
from core.resolve.providers import openalex, semantic_scholar, wiley
from core.search import transport as search_transport


_RESOLVE_BINDINGS = (
    ("core", "core", "CORE_API_KEY"),
    ("openalex", "openalex", "OPENALEX_API_KEY"),
    (
        "semantic_scholar",
        "semantic_scholar",
        "SEMANTIC_SCHOLAR_API_KEY",
    ),
    ("lens", "lens", "LENS_API_KEY"),
    ("courtlistener", "courtlistener", "COURTLISTENER_API_TOKEN"),
    (
        "springer_meta",
        "springer_metadata",
        "SPRINGER_NATURE_META_API_KEY",
    ),
)
_FETCH_BINDINGS = (
    ("core", "core", "CORE_API_KEY"),
    ("elsevier", "elsevier", "ELSEVIER_API_KEY"),
    ("openalex", "openalex", "OPENALEX_API_KEY"),
    (
        "springer_openaccess",
        "springer_open_access",
        "SPRINGER_NATURE_OPEN_ACCESS_API_KEY",
    ),
    ("zenodo", "zenodo", "ZENODO_ACCESS_TOKEN"),
)
_SEARCH_BINDINGS = (
    ("tavily", "tavily", "TAVILY_API_KEY"),
    ("mojeek", "mojeek", "MOJEEK_API_KEY"),
)
_REFERENCE = {
    "id": "r1",
    "ref_number": 1,
    "raw_entry": "Austen, J. Pride and Prejudice. 1813.",
    "title": "Pride and Prejudice",
    "source_type": "book",
    "isbn": "9780141439518",
}
_ARTICLE_REFERENCE = {
    "id": "article-1",
    "ref_number": 1,
    "raw_entry": "Example article.",
    "title": "An example article for credential telemetry",
    "source_type": "article",
    "doi": "10.1007/example.1",
    "year": 2024,
}


def test_provider_owned_descriptor_drives_selection_and_catalog(monkeypatch):
    module = SimpleNamespace(CREDENTIAL_SPECS=({
        "provider": "drop_in",
        "env_name": "DROP_IN_API_KEY",
        "channels": ("fetch",),
        "label": "Drop-in",
    },))

    assert providers._credential_for_fetch_provider(
        module, {"DROP_IN_API_KEY": "secret"}
    ) == ("drop_in", "DROP_IN_API_KEY")
    monkeypatch.setattr(providers, "get_registry", lambda: {"drop_in": module})
    assert any(
        item["env_name"] == "DROP_IN_API_KEY"
        for item in credential_catalog()
    )


def test_late_headers_are_bound_only_when_the_declared_credential_is_active(
    monkeypatch,
):
    module = SimpleNamespace(
        CREDENTIAL_SPECS=({
            "provider": "drop_in",
            "env_name": "DROP_IN_API_KEY",
            "channels": ("fetch",),
            "label": "Drop-in",
        },),
        owns_request_url=lambda _candidate: True,
        request_headers=lambda _candidate, environ: {"Accept": "text/plain"},
    )
    monkeypatch.setattr(providers, "get_registry", lambda: {"drop_in": module})

    headers = providers.request_headers_for_candidate(
        {"method": "drop_in", "url": "https://example.test/document"},
        environ={},
    )

    assert headers == {"Accept": "text/plain"}
    assert not hasattr(headers, "credential_binding")


def test_catalog_rejects_one_env_name_claimed_by_two_providers(monkeypatch):
    def module(provider):
        return SimpleNamespace(CREDENTIAL_SPECS=({
            "provider": provider,
            "env_name": "SHARED_API_KEY",
            "channels": ("fetch",),
            "label": provider,
        },))

    monkeypatch.setattr(
        providers,
        "get_registry",
        lambda: {"one": module("one"), "two": module("two")},
    )
    with pytest.raises(ValueError, match="assigned more than once"):
        credential_catalog()


def _repo(
    run_dir: Path,
    environ: dict[str, str],
    *,
    references: list[dict] | None = None,
) -> RunRepository:
    repo = RunRepository.create(
        str(run_dir),
        run_id=run_dir.name,
        input_path="input.pdf",
        input_sha256="input-sha",
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile=None,
        challenge_mode=None,
        fixture_fingerprint="fixture",
    )
    repo.write_credential_inventory(
        list(capture_credential_inventory(environ))
    )
    repo.replace_parse_payload(
        claims=[], references=references or [_REFERENCE], citations=[]
    )
    return repo


def _assert_secret_absent_from_sqlite(run_dir: Path, secret: str) -> None:
    encoded = secret.encode("utf-8")
    sqlite_files = sorted(run_dir.glob("run.sqlite*"))
    assert sqlite_files
    assert all(encoded not in path.read_bytes() for path in sqlite_files)


class _Response:
    status = 200

    def __init__(self):
        self._body = io.BytesIO(b"{}")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        return self._body.read(size)


def _successful_open_request(_request, *, timeout):
    assert timeout > 0
    return _Response()


def _credential_observations(run_dir: Path) -> list[dict]:
    repo = RunRepository.open(str(run_dir))
    try:
        return repo.list_credential_transport_observations()
    finally:
        repo.close()


@pytest.mark.parametrize(
    "module_name,provider,env_name", _RESOLVE_BINDINGS
)
def test_real_resolver_selection_requires_its_configured_env(
    monkeypatch, module_name, provider, env_name
):
    module = providers.get(module_name)
    monkeypatch.delenv(env_name, raising=False)
    assert providers._credential_for_resolver(module) is None

    monkeypatch.setenv(env_name, "   ")
    assert providers._credential_for_resolver(module) is None

    monkeypatch.setenv(env_name, "RESOLVE-SENTINEL")
    assert providers._credential_for_resolver(module) == (provider, env_name)


@pytest.mark.parametrize(
    "module_name,provider,env_name", _FETCH_BINDINGS
)
def test_real_fetch_provider_selection_requires_its_configured_env(
    module_name, provider, env_name
):
    module = providers.get(module_name)
    assert providers._credential_for_fetch_provider(module, {}) is None
    assert providers._credential_for_fetch_provider(
        module, {env_name: "   "}
    ) is None
    assert providers._credential_for_fetch_provider(
        module, {env_name: "FETCH-SENTINEL"}
    ) == (provider, env_name)


@pytest.mark.parametrize(
    "environ,expected",
    (
        ({}, None),
        ({"NCBI_API_KEY": "N"}, ("ncbi", "NCBI_API_KEY")),
        ({"ENTREZ_API_KEY": "E"}, ("ncbi", "ENTREZ_API_KEY")),
        (
            {"NCBI_API_KEY": "N", "ENTREZ_API_KEY": "E"},
            ("ncbi", "NCBI_API_KEY"),
        ),
    ),
)
def test_ncbi_url_tracks_the_exact_injected_alias(
    monkeypatch, environ, expected
):
    from core.resolve.http import _ncbi_url

    monkeypatch.delenv("NCBI_API_KEY", raising=False)
    monkeypatch.delenv("ENTREZ_API_KEY", raising=False)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)

    url = _ncbi_url(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?", {}
    )

    assert getattr(url, "credential_binding", None) == expected
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    expected_value = environ.get(expected[1]) if expected else None
    assert query.get("api_key") == ([expected_value] if expected_value else None)


def test_google_books_resolver_scopes_only_the_injected_nonblank_key(
    monkeypatch,
):
    from core.resolve import transport_telemetry

    seen_scopes = []
    seen_urls = []

    @contextmanager
    def scope(**binding):
        seen_scopes.append(binding)
        yield

    def get(url):
        seen_urls.append(url)
        return 200, '{"items": []}'

    monkeypatch.setattr(transport_telemetry, "credential_scope", scope)
    monkeypatch.setattr(books, "_resolve_get", lambda: get)

    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "   ")
    books._googlebooks(_REFERENCE)
    assert seen_scopes == []
    assert "key" not in urllib.parse.parse_qs(
        urllib.parse.urlsplit(seen_urls[-1]).query
    )

    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", "GOOGLE-SENTINEL")
    books._googlebooks(_REFERENCE)
    assert seen_scopes == [{
        "provider": "google_books",
        "env_name": "GOOGLE_BOOKS_API_KEY",
    }]
    assert urllib.parse.parse_qs(
        urllib.parse.urlsplit(seen_urls[-1]).query
    )["key"] == ["GOOGLE-SENTINEL"]


def test_wiley_header_injection_carries_only_the_public_binding(monkeypatch):
    from core.resolve.providers import wiley

    candidate = {
        "method": "wiley",
        "url": wiley._request_url("10.1002/test.1"),
    }
    monkeypatch.setenv("TDM_API_TOKEN", "   ")
    assert providers.request_headers_for_candidate(candidate) == {}

    monkeypatch.setenv("TDM_API_TOKEN", "WILEY-SENTINEL")
    headers = providers.request_headers_for_candidate(candidate)

    assert headers["Wiley-TDM-Client-Token"] == "WILEY-SENTINEL"
    assert headers.credential_binding == ("wiley_tdm", "TDM_API_TOKEN")
    assert "WILEY-SENTINEL" not in repr(headers.credential_binding)


@pytest.mark.parametrize("backend,provider,env_name", _SEARCH_BINDINGS)
def test_search_backend_injects_key_and_passes_binding_and_run_dir(
    monkeypatch, backend, provider, env_name
):
    module = __import__(f"core.search.backends.{backend}", fromlist=["search"])
    monkeypatch.setenv(env_name, "SEARCH-SENTINEL")
    seen = {}

    def request(url, **kwargs):
        seen.update({"url": url, **kwargs})
        body = (
            b'{"results": []}'
            if backend == "tavily"
            else b'{"response":{"results":[]}}'
        )
        return 200, body

    monkeypatch.setattr(module.transport, "_request", request)

    assert module.search("query", 1, run_dir="run-dir") == []
    assert seen["run_dir"] == "run-dir"
    assert seen["credential"] == (provider, env_name)
    if backend == "tavily":
        assert json.loads(seen["data"])["query"] == "query"
        assert seen["headers"]["Authorization"] == "Bearer SEARCH-SENTINEL"
    else:
        assert urllib.parse.parse_qs(
            urllib.parse.urlsplit(seen["url"]).query
        )["api_key"] == ["SEARCH-SENTINEL"]


@pytest.mark.parametrize(
    "backend,provider,env_name,status,expected",
    (
        ("tavily", "tavily", "TAVILY_API_KEY", 200, []),
        ("mojeek", "mojeek", "MOJEEK_API_KEY", 401, None),
    ),
)
def test_search_physical_call_is_recorded_without_secret(
    tmp_path, monkeypatch, backend, provider, env_name, status, expected
):
    module = __import__(f"core.search.backends.{backend}", fromlist=["search"])
    secret = f"{backend.upper()}-SECRET-SENTINEL"
    monkeypatch.setenv(env_name, secret)
    repo = _repo(tmp_path, {env_name: secret})
    repo.close()

    class Limiter:
        def acquire_for_url(self, _url):
            return None

    class Response:
        def __init__(self):
            self.status = status
            body = (
                b'{"results": []}'
                if backend == "tavily"
                else b'{"response":{"results":[]}}'
            )
            self._body = io.BytesIO(body)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, size=-1):
            return self._body.read(size)

    def open_request(request, *, timeout):
        assert timeout > 0
        if status == 401:
            raise urllib.error.HTTPError(
                request.full_url, 401, "unauthorized", {}, None
            )
        return Response()

    monkeypatch.setattr(
        search_transport._hosts_mod, "_shared_host_limiter", lambda: Limiter()
    )
    monkeypatch.setattr(
        search_transport._http_headers_mod, "open_request", open_request
    )

    assert module.search("query", 1, run_dir=str(tmp_path)) == expected

    repo = RunRepository.open(str(tmp_path))
    try:
        observations = repo.list_credential_transport_observations()
    finally:
        repo.close()
    assert len(observations) == 1
    assert (
        observations[0]["provider"],
        observations[0]["env_name"],
        observations[0]["channel"],
        observations[0]["http_status"],
    ) == (provider, env_name, "search", status)
    _assert_secret_absent_from_sqlite(tmp_path, secret)


def test_search_body_read_failure_records_one_network_error_without_status(
    tmp_path, monkeypatch
):
    secret = "TAVILY-READ-FAILURE-SECRET-SENTINEL"
    monkeypatch.setenv("TAVILY_API_KEY", secret)
    repo = _repo(tmp_path, {"TAVILY_API_KEY": secret})
    repo.close()

    class Limiter:
        def acquire_for_url(self, _url):
            return None

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, size=-1):
            raise OSError("interrupted body")

    monkeypatch.setattr(
        search_transport._hosts_mod, "_shared_host_limiter", lambda: Limiter()
    )
    monkeypatch.setattr(
        search_transport._http_headers_mod, "open_request",
        lambda _request, *, timeout: Response(),
    )

    from core.search.backends import tavily

    assert tavily.search("query", 1, run_dir=str(tmp_path)) is None
    observations = _credential_observations(tmp_path)
    assert len(observations) == 1
    assert (
        observations[0]["provider"], observations[0]["env_name"],
        observations[0]["channel"], observations[0]["outcome"],
        observations[0]["http_status"],
    ) == ("tavily", "TAVILY_API_KEY", "search", "network_error", None)
    _assert_secret_absent_from_sqlite(tmp_path, secret)


@pytest.mark.parametrize(
    "module_name,provider,env_name",
    (
        ("springer_meta", "springer_metadata", "SPRINGER_NATURE_META_API_KEY"),
        ("openalex", "openalex", "OPENALEX_API_KEY"),
        ("semantic_scholar", "semantic_scholar", "SEMANTIC_SCHOLAR_API_KEY"),
        ("lens", "lens", "LENS_API_KEY"),
    ),
)
def test_direct_enrichment_physical_call_records_configured_credential(
    tmp_path, monkeypatch, module_name, provider, env_name
):
    """The service's direct enricher path must retain the registry scope."""
    secret = f"{module_name.upper()}-ENRICHMENT-SECRET"
    module = providers.get(module_name)
    assert module is not None
    monkeypatch.setenv(env_name, secret)
    monkeypatch.setattr(resolve_service, "open_request", _successful_open_request)
    monkeypatch.setattr(resolve_service, "_europepmc", lambda *_args: {"status": "unverified"})
    monkeypatch.setattr(resolve_service, "_pubmed_enrich", lambda *_args: None)
    # The central registry retraction check must not download the real CSV.
    monkeypatch.setattr(resolve_service._rw, "is_retracted", lambda _doi: False)
    monkeypatch.setattr(
        resolve_service.resolver_modules, "resolve_enrichers", lambda: [module]
    )
    if module_name == "openalex":
        monkeypatch.setattr(resolve_service, "_OPENALEX_API_KEY", secret)
    repo = _repo(tmp_path, {env_name: secret}, references=[_ARTICLE_REFERENCE])
    repo.close()

    result = {"status": "resolved", "via": "crossref", "doi": _ARTICLE_REFERENCE["doi"]}
    with transport_telemetry.bind_run(str(tmp_path), ref_id=_ARTICLE_REFERENCE["id"]):
        resolve_service._enrich_resolved_metadata(
            dict(_ARTICLE_REFERENCE), result, []
        )

    observations = _credential_observations(tmp_path)
    assert len(observations) == 1
    assert (
        observations[0]["provider"], observations[0]["env_name"],
        observations[0]["channel"], observations[0]["http_status"],
    ) == (provider, env_name, "resolve", 200)
    if module_name == "springer_meta":
        repo = RunRepository.open(str(tmp_path))
        try:
            operations = repo.list_resolve_transport_operations()
            assert [
                (row["provider"], row["operation"]) for row in operations
            ] == [("springer_meta", "doi_lookup")]
            assert repo.list_resolve_transport_failures() == []
        finally:
            repo.close()
    _assert_secret_absent_from_sqlite(tmp_path, secret)


@pytest.mark.parametrize(
    "provider,env_name,prime",
    (
        (
            "openalex", "OPENALEX_API_KEY",
            lambda session, refs: resolve_service.prime_openalex_batch_session(session, refs),
        ),
        (
            "semantic_scholar", "SEMANTIC_SCHOLAR_API_KEY",
            lambda session, refs: resolve_service.prime_semantic_scholar_batch_session(session, refs),
        ),
    ),
)
def test_batch_prime_physical_call_records_configured_credential(
    tmp_path, monkeypatch, provider, env_name, prime
):
    secret = f"{provider.upper()}-BATCH-SECRET"
    monkeypatch.setenv(env_name, secret)
    monkeypatch.setattr(resolve_service, "open_request", _successful_open_request)
    # 68d48a17/7579c6ba: batch priming only admits DOIs whose authority
    # preflight resolved; declare it resolved so the physical prime call runs.
    monkeypatch.setattr(
        resolve_service, "_doi_authority",
        lambda *_args, **_kwargs: {"status": "resolved"},
    )
    if provider == "openalex":
        monkeypatch.setattr(resolve_service, "_OPENALEX_API_KEY", secret)
        session = openalex.OpenAlexBatchSession(coalesce_delay=0)
    else:
        session = semantic_scholar.SemanticScholarBatchSession(coalesce_delay=0)
    repo = _repo(tmp_path, {env_name: secret}, references=[_ARTICLE_REFERENCE])
    repo.close()

    with transport_telemetry.bind_run(str(tmp_path), ref_id=_ARTICLE_REFERENCE["id"]):
        prime(session, [dict(_ARTICLE_REFERENCE)])

    observations = _credential_observations(tmp_path)
    assert len(observations) == 1
    assert (
        observations[0]["provider"], observations[0]["env_name"],
        observations[0]["channel"], observations[0]["http_status"],
    ) == (provider, env_name, "resolve", 200)
    _assert_secret_absent_from_sqlite(tmp_path, secret)


@pytest.mark.parametrize(
    "module_name,env_name",
    (
        ("springer_meta", "SPRINGER_NATURE_META_API_KEY"),
        ("semantic_scholar", "SEMANTIC_SCHOLAR_API_KEY"),
        ("lens", "LENS_API_KEY"),
    ),
)
def test_key_gated_enrichment_without_key_performs_no_io(
    tmp_path, monkeypatch, module_name, env_name
):
    module = providers.get(module_name)
    assert module is not None
    monkeypatch.delenv(env_name, raising=False)
    monkeypatch.setattr(
        resolve_service,
        "open_request",
        lambda *_args, **_kwargs: pytest.fail("key-gated enricher performed I/O"),
    )
    monkeypatch.setattr(
        resolve_service.resolver_modules, "resolve_enrichers", lambda: [module]
    )
    monkeypatch.setattr(resolve_service, "_europepmc", lambda *_args: {"status": "unverified"})
    monkeypatch.setattr(resolve_service, "_pubmed_enrich", lambda *_args: None)
    # The central registry retraction check must not download the real CSV.
    monkeypatch.setattr(resolve_service._rw, "is_retracted", lambda _doi: False)
    repo = _repo(tmp_path, {}, references=[_ARTICLE_REFERENCE])
    repo.close()

    with transport_telemetry.bind_run(str(tmp_path), ref_id=_ARTICLE_REFERENCE["id"]):
        resolve_service._enrich_resolved_metadata(
            dict(_ARTICLE_REFERENCE),
            {"status": "resolved", "via": "crossref", "doi": _ARTICLE_REFERENCE["doi"]},
            [],
        )

    assert _credential_observations(tmp_path) == []
    repo = RunRepository.open(str(tmp_path))
    try:
        assert repo.list_resolve_transport_attempts() == []
    finally:
        repo.close()


def test_openalex_public_enrichment_attempt_has_no_credential_attribution(
    tmp_path, monkeypatch
):
    module = providers.get("openalex")
    assert module is not None
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.setattr(resolve_service, "_OPENALEX_API_KEY", None)
    monkeypatch.setattr(resolve_service, "open_request", _successful_open_request)
    monkeypatch.setattr(
        resolve_service.resolver_modules, "resolve_enrichers", lambda: [module]
    )
    monkeypatch.setattr(resolve_service, "_europepmc", lambda *_args: {"status": "unverified"})
    monkeypatch.setattr(resolve_service, "_pubmed_enrich", lambda *_args: None)
    # The central registry retraction check must not download the real CSV.
    monkeypatch.setattr(resolve_service._rw, "is_retracted", lambda _doi: False)
    repo = _repo(tmp_path, {}, references=[_ARTICLE_REFERENCE])
    repo.close()

    with transport_telemetry.bind_run(str(tmp_path), ref_id=_ARTICLE_REFERENCE["id"]):
        resolve_service._enrich_resolved_metadata(
            dict(_ARTICLE_REFERENCE),
            {"status": "resolved", "via": "crossref", "doi": _ARTICLE_REFERENCE["doi"]},
            [],
        )

    assert _credential_observations(tmp_path) == []
    repo = RunRepository.open(str(tmp_path))
    try:
        attempts = repo.list_resolve_transport_attempts()
        assert len(attempts) == 1
        assert attempts[0]["http_status"] == 200
    finally:
        repo.close()


def test_catalog_is_covered_by_real_selection_seams():
    covered = {
        env_name for _module, _provider, env_name in _RESOLVE_BINDINGS
    }
    covered.update(
        env_name for _module, _provider, env_name in _FETCH_BINDINGS
    )
    covered.update(env_name for _backend, _provider, env_name in _SEARCH_BINDINGS)
    covered.update({
        "GOOGLE_BOOKS_API_KEY",
        "TDM_API_TOKEN",
        "NCBI_API_KEY",
        "ENTREZ_API_KEY",
    })

    assert covered == {
        item["env_name"] for item in credential_catalog()
    }


@pytest.mark.parametrize(
    "status,error",
    (
        (200, None),
        (
            429,
            urllib.error.HTTPError(
                "https://www.googleapis.com/books/v1/volumes",
                429,
                "rate limited",
                {},
                None,
            ),
        ),
    ),
)
def test_preview_env_key_records_physical_fetch_without_secret(
    tmp_path, monkeypatch, status, error
):
    secret = "PREVIEW-ENV-SECRET-SENTINEL"
    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", secret)
    repo = _repo(tmp_path, {"GOOGLE_BOOKS_API_KEY": secret})
    repo.close()

    def get(_url):
        if error is not None:
            raise error
        return status, b'{"items": []}'

    monkeypatch.setattr(preview, "_get", get)
    result = preview.provision_preview(
        _REFERENCE, str(tmp_path), ["unmatched phrase"], store=False
    )
    assert result["status"] == "not_found"

    repo = RunRepository.open(str(tmp_path))
    try:
        observations = repo.list_credential_transport_observations()
        attempts = repo.list_fetch_transport_attempts()
    finally:
        repo.close()
    assert len(observations) == 1
    assert (
        observations[0]["provider"],
        observations[0]["env_name"],
        observations[0]["channel"],
        observations[0]["http_status"],
    ) == ("google_books", "GOOGLE_BOOKS_API_KEY", "fetch", status)
    assert len(attempts) == 1
    assert attempts[0]["endpoint"].endswith("/books/v1/volumes")
    _assert_secret_absent_from_sqlite(tmp_path, secret)


def test_preview_malformed_response_records_one_successful_attempt(
    tmp_path, monkeypatch
):
    secret = "PREVIEW-MALFORMED-SECRET-SENTINEL"
    monkeypatch.setenv("GOOGLE_BOOKS_API_KEY", secret)
    repo = _repo(tmp_path, {"GOOGLE_BOOKS_API_KEY": secret})
    repo.close()
    monkeypatch.setattr(preview, "_get", lambda _url: (200, b"not json"))

    result = preview.provision_preview(
        _REFERENCE, str(tmp_path), ["unmatched phrase"], store=False
    )
    assert result["status"] == "not_found"

    repo = RunRepository.open(str(tmp_path))
    try:
        observations = repo.list_credential_transport_observations()
        attempts = repo.list_fetch_transport_attempts()
    finally:
        repo.close()
    assert [(row["outcome"], row["http_status"]) for row in observations] == [
        ("response", 200)
    ]
    assert [(row["outcome"], row["http_status"]) for row in attempts] == [
        ("response", 200)
    ]
    _assert_secret_absent_from_sqlite(tmp_path, secret)


def test_cookie_warmup_does_not_inherit_primary_credential_binding(
    tmp_path, monkeypatch
):
    secret = "WILEY-COOKIE-SECRET-SENTINEL"
    monkeypatch.setenv("TDM_API_TOKEN", secret)
    repo = _repo(tmp_path, {"TDM_API_TOKEN": secret})
    repo.close()
    candidate = {
        "method": "wiley",
        "url": wiley._request_url("10.1002/test.1"),
    }
    headers = providers.request_headers_for_candidate(candidate)
    assert headers.credential_binding == ("wiley_tdm", "TDM_API_TOKEN")

    class Limiter:
        def acquire_for_fetch_url(self, _url):
            return None

        def report_success_for_url(self, _url):
            return None

    class Response:
        status = 200
        headers = {"Content-Type": "text/html"}

        def __init__(self, url, body):
            self._url = url
            self._body = io.BytesIO(body)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, size=-1):
            return self._body.read(size)

        def geturl(self):
            return self._url

    gate = Response(
        "https://onlinelibrary.wiley.com/action/cookieAbsent",
        b"<title>cookieAbsent</title>",
    )
    monkeypatch.setattr(
        fetch_http._hosts_mod, "_shared_host_limiter", lambda: Limiter()
    )
    monkeypatch.setattr(
        fetch_http._http_headers_mod, "open_request", lambda *_args, **_kwargs: gate
    )

    class Opener:
        def __init__(self):
            self.count = 0

        def open(self, _request, timeout=None):
            self.count += 1
            url = (
                "https://onlinelibrary.wiley.com/"
                if self.count == 1 else candidate["url"]
            )
            return Response(url, b"ok")

    monkeypatch.setattr(fetch_http._http_headers_mod, "build_session_opener", Opener)

    with fetch_http._transport_telemetry.logical_request(
        run_dir=str(tmp_path), ref_id=_REFERENCE["id"], url=candidate["url"],
        profile="document", strategy="wiley", cache_outcome="miss",
        headers_extra=headers,
    ):
        result = fetch_http._fetch_url(candidate["url"], headers_extra=headers)
    assert result["status"] == 200

    repo = RunRepository.open(str(tmp_path))
    try:
        attempts = repo.list_fetch_transport_attempts()
        observations = repo.list_credential_transport_observations()
    finally:
        repo.close()
    assert [row["attempt_kind"] for row in attempts] == [
        "primary", "cookie_warmup", "cookie_replay",
    ]
    assert len(observations) == 2
    assert all(
        (row["provider"], row["env_name"]) == ("wiley_tdm", "TDM_API_TOKEN")
        for row in observations
    )
    _assert_secret_absent_from_sqlite(tmp_path, secret)


def test_preview_explicit_key_is_not_misattributed_to_environment(
    tmp_path, monkeypatch
):
    secret = "PREVIEW-EXPLICIT-SECRET-SENTINEL"
    monkeypatch.delenv("GOOGLE_BOOKS_API_KEY", raising=False)
    repo = _repo(tmp_path, {})
    repo.close()
    monkeypatch.setattr(preview, "_get", lambda _url: (200, b'{"items": []}'))

    result = preview.provision_preview(
        _REFERENCE,
        str(tmp_path),
        ["unmatched phrase"],
        api_key=secret,
        store=False,
    )
    assert result["status"] == "not_found"

    repo = RunRepository.open(str(tmp_path))
    try:
        assert repo.list_credential_transport_observations() == []
        assert len(repo.list_fetch_transport_attempts()) == 1
    finally:
        repo.close()
    _assert_secret_absent_from_sqlite(tmp_path, secret)


def test_preview_keyless_stands_down_without_transport(tmp_path, monkeypatch):
    monkeypatch.delenv("GOOGLE_BOOKS_API_KEY", raising=False)
    repo = _repo(tmp_path, {})
    repo.close()
    monkeypatch.setattr(
        preview,
        "_get",
        lambda _url: pytest.fail("keyless preview must not call the network"),
    )

    result = preview.provision_preview(
        _REFERENCE, str(tmp_path), ["unmatched phrase"], store=False
    )
    assert result["status"] == "skipped"

    repo = RunRepository.open(str(tmp_path))
    try:
        assert repo.list_credential_transport_observations() == []
        assert repo.list_fetch_transport_attempts() == []
    finally:
        repo.close()
