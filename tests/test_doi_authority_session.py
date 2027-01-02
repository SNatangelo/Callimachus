from __future__ import annotations

import json
import threading
import urllib.error
from concurrent.futures import ThreadPoolExecutor

from core.infra.db.repository import RunRepository
from core.resolve import identifiers
from core.resolve import service
from core.resolve import transport_telemetry


def test_handle_statuses_and_echo_binding(monkeypatch):
    responses = [
        {"responseCode": 1},
        {"responseCode": 200},
        {"responseCode": 100},
        {"responseCode": 404},
        {"responseCode": 503},
        {"responseCode": 1, "handle": "10.9999/wrong"},
        [],
    ]

    def fake_get(_url):
        value = responses.pop(0)
        return 200, json.dumps(value)

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()
    got = [identifiers.DoiAuthoritySession().handle("https://doi.org/10.1234/right") for _ in range(7)]
    assert [r["status"] for r in got] == [
        "resolved", "resolved", "not_found", "unresolved", "unresolved", "unresolved", "unresolved"
    ]
    assert all(r["requested_doi"] == "10.1234/right" for r in got)


def test_registration_agency_is_routing_only_and_echo_bound(monkeypatch):
    responses = [
        [{"DOI": "10.1234/KNOWN", "RA": "DataCite"}],
        [{"DOI": "10.1234/known", "RA": "Crossref"}],
        {"DOI": "10.1234/known", "RA": "Crossref"},
    ]

    def fake_get(url):
        assert url.startswith("https://doi.org/doiRA/")
        return 200, json.dumps(responses.pop(0))

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()
    assert session.registration_agency("https://doi.org/10.1234/KNOWN") == {
        "status": "resolved", "via": "doi.org", "requested_doi": "10.1234/known",
        "registration_agency": "datacite", "request_url": "https://doi.org/doiRA/10.1234/known",
        "reason": None, "http_status": 200,
    }
    assert session.registration_agency("10.1234/other")["status"] == "unresolved"
    assert session.registration_agency("10.1234/malformed")["status"] == "unresolved"


def test_session_caches_per_normalized_key_returns_copies_and_scope_ends(monkeypatch):
    calls = []
    def fake_get(_url):
        calls.append(1)
        return 200, json.dumps({"responseCode": 1})

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()
    variants = ["https://doi.org/10.1234/x", "10.1234/X"] * 4
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(session.handle, variants))
    assert len(calls) == 1
    results[0]["status"] = "not_found"
    assert results[1]["status"] == "resolved"

    with identifiers.bind_doi_authority_session(session):
        identifiers._doi_handle("10.1234/X")
        identifiers._doi_handle("10.1234/x")
    assert len(calls) == 1
    identifiers._doi_handle("10.1234/x")
    assert len(calls) == 2


def test_handle_accepts_case_insensitive_echo(monkeypatch):
    monkeypatch.setattr(
        service,
        "_get",
        lambda _url: (200, json.dumps({"responseCode": 1, "handle": "10.1234/MiXeD"})),
    )
    result = identifiers.DoiAuthoritySession().handle("https://doi.org/10.1234/mixed")
    assert result["status"] == "resolved"
    assert result["requested_doi"] == "10.1234/mixed"


def test_conclusive_whichra_positive_is_the_only_authority_request(monkeypatch):
    calls = []

    def fake_get(url):
        calls.append(url)
        assert url == "https://doi.org/doiRA/10.1234/conclusive"
        return 200, json.dumps([{"DOI": "10.1234/conclusive", "RA": "Public"}])

    monkeypatch.setattr(service, "_get", fake_get)
    authority = identifiers.DoiAuthoritySession().authority("10.1234/conclusive")

    assert authority["status"] == "resolved"
    assert authority["authority_method"] == "doiRA"
    assert authority["registration_agency"] == "public"
    assert authority["request_url"] == calls[0]
    assert authority.get("resolved_identifier") is None
    assert len(calls) == 1


def test_exact_whichra_negative_is_typed_not_found_without_handle(monkeypatch):
    calls = []

    def fake_get(url):
        calls.append(url)
        assert url == "https://doi.org/doiRA/10.1234/absent"
        return 200, json.dumps([{
            "DOI": "10.1234/absent", "status": "DOI does not exist",
        }])

    monkeypatch.setattr(service, "_get", fake_get)
    authority = identifiers.DoiAuthoritySession().authority("10.1234/absent")

    assert authority["status"] == "not_found"
    assert authority["authority_method"] == "doiRA"
    assert authority["reason"] == "DOI does not exist"
    assert len(calls) == 1


def test_inconclusive_whichra_observations_fall_back_to_raw_handle(monkeypatch):
    doi = "10.1234/fallback"
    inconclusive = [
        [{"DOI": doi, "RA": "Unknown"}],
        [{"DOI": doi, "RA": "Invalid DOI"}],
        [{"DOI": doi, "RA": "DOI does not exist"}],
        [{"DOI": doi, "status": "Unknown"}],
        [{"DOI": doi, "status": "Invalid DOI"}],
        [{"DOI": "10.9999/mismatch", "RA": "Crossref"}],
        [{"DOI": doi, "RA": "Crossref", "status": "DOI does not exist"}],
        [{"DOI": doi, "RA": "Crossref", "error": "contradictory"}],
        {"DOI": doi, "RA": "Crossref"},
        [{"RA": "Crossref"}],
        [{"status": "DOI does not exist"}],
    ]

    for record in inconclusive:
        calls = []

        def fake_get(url):
            calls.append(url)
            if url.startswith("https://doi.org/doiRA/"):
                return 200, json.dumps(record)
            if url.startswith("https://doi.org/api/handles/"):
                return 200, json.dumps({"responseCode": 1, "handle": doi})
            raise AssertionError(f"unexpected URL: {url}")

        monkeypatch.setattr(service, "_get", fake_get)
        authority = identifiers.DoiAuthoritySession().authority(doi)

        assert authority["status"] == "resolved"
        assert authority["authority_method"] == "handle"
        assert authority["_registration_agency_observation"]["status"] == "unresolved"
        assert authority["_registration_agency_observation"]["request_url"] == calls[0]
        assert calls == [
            "https://doi.org/doiRA/10.1234/fallback",
            "https://doi.org/api/handles/10.1234/fallback",
        ]


def test_whichra_http_404_body_is_inconclusive_and_uses_handle_semantics(monkeypatch):
    calls = []

    def fake_get(url):
        calls.append(url)
        if url.startswith("https://doi.org/doiRA/"):
            return 404, json.dumps([{
                "DOI": "10.1234/http404", "RA": "Crossref",
            }])
        return 200, json.dumps({"responseCode": 100})

    monkeypatch.setattr(service, "_get", fake_get)
    authority = identifiers.DoiAuthoritySession().authority("10.1234/http404")

    assert authority["status"] == "not_found"
    assert authority["authority_method"] == "handle"
    assert authority["_registration_agency_observation"]["status"] == "unresolved"
    assert calls == [
        "https://doi.org/doiRA/10.1234/http404",
        "https://doi.org/api/handles/10.1234/http404",
    ]


def test_unresolved_whichra_is_retryable_and_routing_memo_is_not_authority_cache(monkeypatch):
    calls = []
    whichra_calls = 0

    def fake_get(url):
        nonlocal whichra_calls
        calls.append(url)
        if url.startswith("https://doi.org/doiRA/"):
            whichra_calls += 1
            if whichra_calls == 1:
                return 200, json.dumps([{"DOI": "10.1234/retry-ra", "RA": "Unknown"}])
            return 200, json.dumps([{"DOI": "10.1234/retry-ra", "RA": "Crossref"}])
        return 200, json.dumps({"responseCode": 1, "handle": "10.1234/retry-ra"})

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()
    first = session.authority("10.1234/retry-ra")
    routed = session.routing_authority("10.1234/retry-ra")

    assert first["authority_method"] == "handle"
    assert routed["_registration_agency_observation"]["registration_agency"] is None
    assert len(calls) == 2

    second = session.authority("10.1234/retry-ra")
    assert second["authority_method"] == "doiRA"
    assert second["registration_agency"] == "crossref"
    assert calls == [
        "https://doi.org/doiRA/10.1234/retry-ra",
        "https://doi.org/api/handles/10.1234/retry-ra",
        "https://doi.org/doiRA/10.1234/retry-ra",
    ]


def test_explicit_registration_agency_retry_does_not_use_routing_memo(monkeypatch):
    calls = []

    def fake_get(url):
        calls.append(url)
        record = (
            {"DOI": "10.1234/agency-retry", "RA": "Unknown"}
            if len(calls) == 1
            else {"DOI": "10.1234/agency-retry", "RA": "Crossref"}
        )
        return 200, json.dumps([record])

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()

    assert session.registration_agency("10.1234/agency-retry")["status"] == "unresolved"
    assert session.registration_agency("10.1234/agency-retry")["status"] == "resolved"
    assert len(calls) == 2


def test_authority_cache_reuses_one_request_and_maps_both_reference_ids(
    monkeypatch, tmp_path,
):
    doi = "10.1234/shared-authority"
    run_dir = tmp_path / "run"
    repo = RunRepository.create(
        str(run_dir),
        run_id="doi-authority-cache-mapping",
        input_path="citation.pdf",
        input_sha256="a" * 64,
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile="default",
        challenge_mode="off",
        fixture_fingerprint="doi-authority-cache-mapping",
    )
    repo.replace_parse_payload(
        claims=[],
        references=[
            {"id": "ref-1", "ref_number": 1, "raw_entry": "first", "doi": doi},
            {"id": "ref-2", "ref_number": 2, "raw_entry": "second", "doi": doi},
        ],
        citations=[],
    )
    repo.close()

    responses = [json.dumps([{"DOI": doi, "RA": "Crossref"}]).encode()]
    requests = []

    class Response:
        status = 200
        headers = {}

        def __init__(self, body):
            self.body = body
            self.offset = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, size=-1):
            if size < 0:
                size = len(self.body) - self.offset
            end = min(len(self.body), self.offset + size)
            chunk = self.body[self.offset:end]
            self.offset = end
            return chunk

    def fake_open_request(request, timeout=None):
        requests.append(request)
        return Response(responses.pop(0))

    monkeypatch.setattr(service, "open_request", fake_open_request)
    session = identifiers.DoiAuthoritySession()
    with transport_telemetry.bind_run(str(run_dir)):
        first = session.authority(doi, ref_id="ref-1")
        second = session.authority(doi, ref_id="ref-2")

    assert first["status"] == second["status"] == "resolved"
    assert len(requests) == 1
    repo = RunRepository.open(str(run_dir))
    try:
        operations = repo.list_resolve_transport_operations()
        attempts = repo.list_resolve_transport_attempts()
        mappings = repo.list_resolve_transport_ref_mappings()
    finally:
        repo.close()
    assert len(operations) == 1
    assert (operations[0]["provider"], operations[0]["operation"], operations[0]["mode"]) == (
        "resolve_http", "request", "scalar",
    )
    assert len(attempts) == 1
    assert attempts[0]["endpoint"] == "https://doi.org/doiRA/10.1234/shared-authority"
    assert [row["ref_id"] for row in mappings if row["operation_id"] == operations[0]["operation_id"]] == [
        "ref-1", "ref-2",
    ]


def test_distinct_dois_can_fetch_concurrently(monkeypatch):
    barrier = threading.Barrier(2)
    calls = []

    def fake_get(url):
        calls.append(url)
        barrier.wait(timeout=3)
        return 200, json.dumps({"responseCode": 1})

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(session.handle, ["10.1111/a", "10.2222/b"]))
    assert len(calls) == 2
    assert all(result["status"] == "resolved" for result in results)


def test_agency_is_singleflight_and_failed_loader_can_retry(monkeypatch):
    calls = []

    class InjectedAbort(BaseException):
        pass

    def fake_get(_url):
        calls.append(1)
        if len(calls) == 1:
            raise InjectedAbort()
        return 200, json.dumps([{"DOI": "10.1234/agency", "RA": "Crossref"}])

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()
    try:
        session._cached(session._agencies, "10.1234/agency", identifiers._doi_registration_agency_uncached)
    except InjectedAbort:
        pass
    else:
        raise AssertionError("loader exception should propagate")
    result = session.registration_agency("10.1234/agency")
    assert result["registration_agency"] == "crossref"
    assert session.registration_agency("https://doi.org/10.1234/agency") == result
    assert len(calls) == 2


def test_registration_agency_404_timeout_and_blank_are_unresolved(monkeypatch):
    responses = [
        urllib.error.HTTPError("url", 404, "missing", {}, None),
        TimeoutError("slow"),
        (200, json.dumps([{"DOI": "10.1234/blank", "RA": "  "}])),
    ]

    def fake_get(_url):
        response = responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()
    for doi in ("10.1234/missing", "10.1234/slow", "10.1234/blank"):
        result = session.registration_agency(doi)
        assert result["status"] == "unresolved"
        assert result["registration_agency"] is None


def test_handle_retries_temporary_unresolved_and_caches_later_proof(monkeypatch):
    calls = []

    def fake_get(_url):
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.HTTPError("url", 429, "limited", {}, None)
        return 200, json.dumps({"responseCode": 1})

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()
    assert session.handle("10.1234/retry")["status"] == "unresolved"
    assert session.handle("10.1234/retry")["status"] == "resolved"
    assert session.handle("10.1234/retry")["status"] == "resolved"
    assert len(calls) == 2


def test_handle_http_error_classification_preserves_operational_mapping(monkeypatch):
    cases = [
        (400, "not_found", "HTTP 400 operational mapping to not_found (not Handle responseCode 100 evidence)"),
        (404, "not_found", "DOI not found by DOI resolver (HTTP 404)"),
        (403, "unresolved", "HTTP 403"),
        (429, "unresolved", "rate_limited (HTTP 429) - NOT fabrication"),
    ]
    for index, (code, expected_status, expected_reason) in enumerate(cases):
        doi = f"10.1234/http-error-{index}"
        request_url = f"https://doi.org/api/handles/{doi}"

        def fake_get(_url):
            raise urllib.error.HTTPError(request_url, code, "error", {}, None)

        monkeypatch.setattr(service, "_get", fake_get)
        result = identifiers.DoiAuthoritySession().handle(doi)

        assert result["status"] == expected_status
        assert result["reason"] == expected_reason
        assert result["http_status"] == code
        assert result["request_url"] == request_url


def test_handle_provider_cooldown_is_typed_unresolved_and_retryable(monkeypatch):
    deferred = service._http.ProviderCooldownDeferred(not_before=10, provider="doi.org")
    calls = []

    def fake_get(_url):
        calls.append(1)
        if len(calls) == 1:
            raise deferred
        return 200, json.dumps({"responseCode": 1})

    monkeypatch.setattr(service, "_get", fake_get)
    session = identifiers.DoiAuthoritySession()
    first = session.handle("10.1234/cooldown")
    assert first["status"] == "unresolved"
    assert "ProviderCooldownDeferred" in first["reason"]
    assert session.handle("10.1234/cooldown")["status"] == "resolved"
    assert session.handle("10.1234/cooldown")["status"] == "resolved"
    assert len(calls) == 2
