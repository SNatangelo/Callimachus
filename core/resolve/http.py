#!/usr/bin/env python3
# core/resolve/http.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP helpers for the resolve package."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar

from core.shared import http_body_limits as _http_body_limits
from . import answer_cache as _answer_cache
from . import transport_telemetry as _transport_telemetry
from .crossref_pacing import crossref_turn as _crossref_turn
from .github_quota import seconds_until_reset as _seconds_until_reset

try:
    from core.fetch.transport import host_limiter as _host_limiter
    from core.fetch.transport import public_http as _public_http
    from core.infra import perf as _perf
    from core.fetch.transport.http_headers import (
        configured_user_agent,
        open_request,
        request_headers,
        user_agent_with_mailto,
    )
except ImportError:  # direct execution
    import host_limiter as _host_limiter
    import public_http as _public_http
    import perf as _perf
    from http_headers import configured_user_agent, open_request, request_headers, user_agent_with_mailto


BASE_UA = configured_user_agent()
_UA = BASE_UA          # default: no email => polite pool inactive
_CONTACT_EMAIL = None
TIMEOUT = 12
# Total budget for a full-document body transfer (decode=False requests); mirrors
# core.fetch.transport.http.TIMEOUT_DOCUMENT_TRANSFER. API/JSON bodies keep TIMEOUT
# as their total deadline.
TIMEOUT_DOCUMENT_TRANSFER = 300
MAX_RETRY_AFTER = 300  # honour a server Retry-After up to the limiter's escalation
                       # ceiling; the host limiter caps and escalates from there
MAX_ATTEMPTS = 3
MAX_LIMITER_WAIT_SECONDS = 5.0
RETRYABLE_SERVER_CODES = {502, 503, 504}

ENV_HTTP_MEMO = "CITATION_VERIFIER_HTTP_MEMO"
_response_memo: dict[tuple[str, str, bool], tuple[int, str | bytes]] = {}
_memo_lock = threading.Lock()
_provider_failure_scope: ContextVar[dict | None] = ContextVar(
    "provider_failure_scope", default=None
)
_provider_recovery_probe: ContextVar["_ProviderRecoveryProbe | None"] = ContextVar(
    "provider_recovery_probe", default=None
)


class ProviderCooldownDeferred(RuntimeError):
    """Provider-local admission deferred before a second physical request."""

    provider = ""

    def __init__(self, *, not_before: float, provider: str | None = None,
                 physical_429_count: int = 0,
                 physical_429_tokens: tuple[object, ...] = ()) -> None:
        self.provider = provider or self.provider
        self.not_before = float(not_before)
        self.physical_429_count = max(0, int(physical_429_count))
        # These opaque, process-local identities distinguish one physical HTTP
        # 429 from multiple references observing its shared provider cooldown.
        self.physical_429_tokens = tuple(physical_429_tokens)
        super().__init__(f"{self.provider} admission deferred by active cooldown")


class SemanticScholarCooldownDeferred(ProviderCooldownDeferred):
    """Semantic Scholar work declined before I/O because a shared cooldown is live.

    This is intentionally distinct from a received HTTP 429: the latter is a
    completed provider attempt, while this signal carries no network response
    and lets the resolve phase resume the same in-memory continuation later.
    """

    provider = "semantic_scholar"


@contextmanager
def provider_failure_scope(*, module=None):
    """Capture the last HTTP failure swallowed by a provider invocation.

    The registry enables this only around provider calls.  ``ContextVar`` keeps
    concurrent provider workers isolated and leaves ordinary resolver HTTP use
    untouched.
    """
    state: dict = {"module": module}
    token = _provider_failure_scope.set(state)
    try:
        yield state
    finally:
        _provider_failure_scope.reset(token)


class _ProviderRecoveryProbe:
    """One physical request budget for one resolver module invocation."""

    def __init__(self, module) -> None:
        self.module = module
        self._lock = threading.Lock()
        self._physical_requests = 0
        self._completed_2xx = False

    @property
    def physical_requests(self) -> int:
        with self._lock:
            return self._physical_requests

    @property
    def completed_2xx(self) -> bool:
        with self._lock:
            return self._completed_2xx

    def claim_request(self) -> bool:
        with self._lock:
            if self._physical_requests:
                return False
            self._physical_requests = 1
            return True

    def record_response(self, status: int) -> None:
        if 200 <= status < 300:
            with self._lock:
                self._completed_2xx = True


@contextmanager
def provider_recovery_probe(module):
    """Limit one target resolver module to one uncached physical request."""
    state = _ProviderRecoveryProbe(module)
    token = _provider_recovery_probe.set(state)
    try:
        yield state
    finally:
        _provider_recovery_probe.reset(token)


class _ProviderRecoveryProbeSpent(RuntimeError):
    """The provider already used this phase's one physical recovery request."""


def _recovery_probe_for_active_module():
    probe = _provider_recovery_probe.get()
    failure_scope = _provider_failure_scope.get()
    if (
        probe is not None
        and failure_scope is not None
        and failure_scope.get("module") is probe.module
    ):
        return probe
    return None


def _record_provider_failure(exc: BaseException) -> None:
    state = _provider_failure_scope.get()
    if state is not None:
        state["exception"] = exc


def error_category(exc: BaseException) -> str:
    """Return the conservative provider/fetch category for *exc*.

    This deliberately classifies only signals that are safe to act on.  An
    unknown exception remains ``provider_error`` rather than being guessed to
    be transient.
    """
    if isinstance(exc, MemoryError):
        return "resource_exhausted"
    if isinstance(exc, _http_body_limits.HTTPBodyLimitError):
        return "resource_exhausted"
    if isinstance(exc, _host_limiter.HostCooldownExceeded):
        return "rate_limit"
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return "auth"
        if exc.code == 429:
            return "rate_limit"
        if 500 <= exc.code <= 599:
            return "transient_server"
        return "http_error"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return "timeout"
        return "network"
    if isinstance(exc, (ConnectionError, OSError)):
        return "network"
    return "provider_error"


def error_reason(exc: BaseException) -> str:
    """Produce a short readable diagnostic while retaining the exception detail."""
    category = error_category(exc)
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 429:
            wait = _retry_after_seconds(exc)
            return f"{category} (HTTP 429; Retry-After {wait:g}s)"
        return f"{category} (HTTP {exc.code})"
    if isinstance(exc, _host_limiter.HostCooldownExceeded):
        return f"{category}: host cooldown requires {exc.wait_seconds:g}s"
    detail = str(exc).strip()
    return f"{category}: {detail}" if detail else category


def is_retryable(exc: BaseException) -> bool:
    """Only retry bounded transient failures; auth and resource failures stop."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code in RETRYABLE_SERVER_CODES
    if isinstance(exc, _host_limiter.HostCooldownExceeded):
        return True
    return error_category(exc) in {"network", "timeout"}


def _memo_enabled() -> bool:
    return str(os.environ.get(ENV_HTTP_MEMO) or "").strip().lower() in ("1", "true", "yes", "on")


def reset_response_memo() -> None:
    """Clear the in-process GET response memo (used by tests / between runs)."""
    with _memo_lock:
        _response_memo.clear()


def set_contact(mailto: str | None):
    """Set the User-Agent with the polite-pool contact email (or without one, if None)."""
    global _UA, _CONTACT_EMAIL
    _UA = user_agent_with_mailto(mailto)
    _CONTACT_EMAIL = (mailto or "").strip() or None


def _shared_host_limiter():
    return _host_limiter.get_shared_limiter()


def _get(
    url: str,
    accept: str = "application/json",
    headers_extra: dict[str, str] | None = None,
    *,
    preserve_cooldown_after_429: bool = False,
):
    binding = getattr(url, "credential_binding", None)
    scope = (
        _transport_telemetry.credential_scope(
            provider=binding[0], env_name=binding[1]
        ) if binding else contextlib.nullcontext()
    )
    with scope:
        with _transport_telemetry.physical_request(method="GET", url=url):
            return _get_recorded(url, accept, headers_extra, preserve_cooldown_after_429)


def _get_with_final_url(
    url: str,
    accept: str = "application/json",
    headers_extra: dict[str, str] | None = None,
    *,
    preserve_cooldown_after_429: bool = False,
):
    """GET while retaining the final URL after redirects for authority checks."""
    binding = getattr(url, "credential_binding", None)
    scope = (
        _transport_telemetry.credential_scope(
            provider=binding[0], env_name=binding[1]
        ) if binding else contextlib.nullcontext()
    )
    with scope:
        with _transport_telemetry.physical_request(method="GET", url=url):
            return _get_recorded(
                url, accept, headers_extra, preserve_cooldown_after_429,
                include_final_url=True,
            )


def _get_bytes(
    url: str,
    accept: str = "application/octet-stream",
    headers_extra: dict[str, str] | None = None,
    *,
    preserve_cooldown_after_429: bool = False,
):
    """GET a binary authority artefact through the audited resolve transport."""
    binding = getattr(url, "credential_binding", None)
    scope = (
        _transport_telemetry.credential_scope(
            provider=binding[0], env_name=binding[1]
        ) if binding else contextlib.nullcontext()
    )
    with scope:
        with _transport_telemetry.physical_request(method="GET", url=url):
            return _get_recorded(
                url,
                accept,
                headers_extra,
                preserve_cooldown_after_429,
                decode=False,
            )


def _get_bytes_with_final_url(
    url: str,
    accept: str = "application/octet-stream",
    headers_extra: dict[str, str] | None = None,
    *,
    preserve_cooldown_after_429: bool = False,
):
    """Binary GET variant retaining the redirect target for authority checks."""
    binding = getattr(url, "credential_binding", None)
    scope = (
        _transport_telemetry.credential_scope(
            provider=binding[0], env_name=binding[1]
        ) if binding else contextlib.nullcontext()
    )
    with scope:
        with _transport_telemetry.physical_request(method="GET", url=url):
            return _get_recorded(
                url,
                accept,
                headers_extra,
                preserve_cooldown_after_429,
                include_final_url=True,
                decode=False,
            )


def _cool_answering_host(limiter, err, url, host, wait, admission_token) -> str | None:
    """Cool the host that answered a 429; return it when it is not the requested one.

    A foreign answering host was never admitted by this request, so it has no
    admission token: it is cooled without escalating an episode that is already
    open, which keeps one concurrent wave a single episode. The caller admits
    that host on the retry so the wait is honoured there too.
    """
    answering = (urllib.parse.urlparse(err.geturl() or url).netloc or "").lower() or host
    if _host_limiter.normalize_host(answering) == _host_limiter.normalize_host(host):
        limiter.cooldown(host, wait, admission_token=admission_token)
        return None
    limiter.cooldown(answering, wait, escalate_open_episode=False)
    return answering


def _report_success(limiter, host, response) -> None:
    """Credit a clean response to the requested host and the final host reached."""
    limiter.report_success(host)
    geturl = getattr(response, "geturl", None)
    response_url = geturl() if callable(geturl) else None
    final = (
        (urllib.parse.urlparse(response_url).netloc or "").lower()
        if isinstance(response_url, str) else ""
    )
    if final and _host_limiter.normalize_host(final) != _host_limiter.normalize_host(host):
        limiter.report_success(final)


def _get_recorded(
    url, accept, headers_extra, preserve_cooldown_after_429=False,
    *, include_final_url=False, decode=True,
):
    def send():
        with _crossref_turn(url):
            return _get_recorded_admitted(
                url, accept, headers_extra, preserve_cooldown_after_429,
                include_final_url=include_final_url, decode=decode,
            )

    return _answered(
        send, method="GET", url=url, accept=accept, headers_extra=headers_extra,
        shape=f"text={bool(decode)} final_url={bool(include_final_url)}",
    )


def _answered(send, **request):
    """Send a request, unless the answer cache already holds its answer."""
    if _recovery_probe_for_active_module() is not None:
        return send()  # a probe asks whether the provider answers now
    try:
        return _answer_cache.answer_for(**request, contact=_CONTACT_EMAIL, send=send)
    except urllib.error.HTTPError as exc:
        _record_provider_failure(exc)  # a stored "not found" has not recorded it yet
        raise


def _get_recorded_admitted(
    url, accept, headers_extra, preserve_cooldown_after_429=False,
    *, include_final_url=False, decode=True,
):
    headers = request_headers(url=url, accept=accept, profile="api")
    # `_UA` is applied before the caller's extras so a provider can override the
    # User-Agent when a host demands one (the same order `_post_json` already
    # uses). No caller overrode it before; the default `_UA` is unchanged.
    headers["User-Agent"] = _UA
    if headers_extra:
        headers.update(headers_extra)
    req = urllib.request.Request(url, headers=headers)
    host = (urllib.parse.urlparse(url).netloc or "").lower()
    probe = _recovery_probe_for_active_module()

    memo_key = None
    if _memo_enabled() and not headers_extra and not include_final_url and not _answer_cache.active():
        memo_key = (url, accept, bool(decode))
        with _memo_lock:
            cached = _response_memo.get(memo_key)
        if cached is not None and probe is None:
            return cached

    last_exc: Exception | None = None
    physical_429_count = 0
    physical_429_tokens: list[object] = []
    limiter_wait_deadline = time.monotonic() + MAX_LIMITER_WAIT_SECONDS
    limiter = _shared_host_limiter()
    redirect_host: str | None = None  # host that answered a 429 after a redirect
    for attempt in range(MAX_ATTEMPTS):
        if probe is not None and probe.physical_requests:
            if last_exc is not None:
                break
            raise _ProviderRecoveryProbeSpent(
                "provider recovery probe already used its physical request"
            )
        try:
            with _perf.span("resolve_wait", host):
                admission_token = limiter.acquire(
                    host,
                    max_wait_seconds=max(0.0, limiter_wait_deadline - time.monotonic()),
                )
                if redirect_host:
                    # A 429 from the redirect target must also gate the retry.
                    limiter.acquire(
                        redirect_host,
                        max_wait_seconds=max(0.0, limiter_wait_deadline - time.monotonic()),
                    )
        except _host_limiter.HostCooldownExceeded as e:
            failure = (
                e if preserve_cooldown_after_429 else last_exc
                if isinstance(last_exc, urllib.error.HTTPError) and last_exc.code == 429
                else e
            )
            failure.physical_429_count = physical_429_count
            failure.physical_429_tokens = tuple(physical_429_tokens)
            _record_provider_failure(failure)
            raise failure
        if probe is not None and not probe.claim_request():
            if last_exc is not None:
                break
            raise _ProviderRecoveryProbeSpent(
                "provider recovery probe already used its physical request"
            )
        try:
            started = time.monotonic()
            started_at_ms = int(time.time() * 1000)
            response_status = None
            with _perf.span("http", host):
                with open_request(req, timeout=TIMEOUT) as r:
                    response_status = r.status
                    final_url = r.geturl() if include_final_url else None
                    response_headers = getattr(r, "headers", {})
                    body_limit = _http_body_limits.response_body_limit(
                        response_headers,
                        profile="api",
                        accept=accept,
                        force_document=not decode,
                    )
                    raw_body = _http_body_limits.read_limited_body(
                        r, limit_bytes=body_limit, headers=response_headers,
                        deadline=_http_body_limits.total_read_deadline(
                            started, TIMEOUT, body_limit, TIMEOUT_DOCUMENT_TRANSFER
                        ),
                    )
                    body = raw_body.decode("utf-8", errors="replace") if decode else raw_body
                    if probe is not None:
                        probe.record_response(response_status)
                    if memo_key is not None and 200 <= response_status < 300:
                        with _memo_lock:
                            _response_memo[memo_key] = (response_status, body)
            _report_success(limiter, host, r)
            _transport_telemetry.record_attempt(
                method="GET",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                status=response_status,
            )
            if include_final_url:
                return response_status, body, final_url
            return response_status, body
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = _retry_after_seconds(e)
                redirect_host = _cool_answering_host(
                    limiter, e, url, host, wait, admission_token
                ) or redirect_host
                physical_429_count += 1
                physical_429_tokens.append(object())
                last_exc = e
            elif e.code in RETRYABLE_SERVER_CODES:
                last_exc = e
            else:
                _record_provider_failure(e)
            _transport_telemetry.record_attempt(
                method="GET",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                status=e.code,
                error=e,
                retry_after_seconds=(
                    _retry_after_header_seconds(e) if e.code == 429 else _seconds_until_reset(e)
                ),
            )
            if e.code == 429:
                continue
            if e.code in RETRYABLE_SERVER_CODES:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise
        except _public_http.PublicFetchPolicyError as e:
            # A policy refusal is decided before any socket opens: never retry it.
            _transport_telemetry.record_attempt(
                method="GET",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                error=e,
            )
            _record_provider_failure(e)
            raise
        except (TimeoutError, socket.timeout, urllib.error.URLError, OSError) as e:
            last_exc = e
            _transport_telemetry.record_attempt(
                method="GET",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                error=e,
            )
            time.sleep(1.0 * (attempt + 1))
            continue
        except Exception as e:
            if isinstance(e, _http_body_limits.HTTPBodyLimitError):
                _record_provider_failure(e)
            _transport_telemetry.record_attempt(
                method="GET",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                status=response_status,
                error=e,
            )
            raise
    # Out of retries: re-raise the actual last failure (preserving its detail)
    # rather than masking it behind a generic error.
    failure = last_exc if last_exc is not None else OSError("_get failed after 3 attempts")
    _record_provider_failure(failure)
    raise failure


def _ncbi_url(base: str, params: dict[str, str]) -> str:
    query = dict(params)
    selected_env_name = None
    query.setdefault("tool", "CitationVerifier")
    if _CONTACT_EMAIL:
        query.setdefault("email", _CONTACT_EMAIL)
    if (
        (urllib.parse.urlparse(base).hostname or "").lower()
        == "eutils.ncbi.nlm.nih.gov"
        and "api_key" not in query
    ):
        for env_name in ("NCBI_API_KEY", "ENTREZ_API_KEY"):
            api_key = (os.environ.get(env_name) or "").strip()
            if api_key:
                query["api_key"] = api_key
                selected_env_name = env_name
                break
    url = base + urllib.parse.urlencode(query)
    # Carry only the selected environment variable to the immediate HTTP
    # boundary.  ``str`` compatibility keeps this private carrier out of
    # persisted request data; the telemetry endpoint strips the query anyway.
    if selected_env_name is not None:
        class _CredentialURL(str):
            pass
        value = _CredentialURL(url)
        value.credential_binding = ("ncbi", selected_env_name)
        return value
    return url


def _retry_after_seconds(err) -> float:
    """Read Retry-After from a 429 error (integer seconds); default 2s, capped at MAX."""
    try:
        val = float((getattr(err, "headers", None) or {}).get("Retry-After", "2"))
    except (TypeError, ValueError):
        val = 2.0
    return max(0.0, min(val, MAX_RETRY_AFTER))


def _retry_after_header_seconds(err) -> float | None:
    """Return a parseable Retry-After only when the server actually supplied it."""
    headers = getattr(err, "headers", None) or {}
    raw = headers.get("Retry-After")
    if raw is None:
        return None
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        return None
    return max(0.0, seconds) if seconds < float("inf") else None


def _post_json(
    url: str,
    payload: dict,
    *,
    accept: str = "application/json",
    headers_extra: dict[str, str] | None = None,
    preserve_cooldown_after_429: bool = False,
):
    with _transport_telemetry.physical_request(method="POST", url=url):
        return _answered(
            lambda: _post_json_recorded(
                url, payload, accept=accept, headers_extra=headers_extra,
                preserve_cooldown_after_429=preserve_cooldown_after_429,
            ),
            method="POST", url=url, accept=accept, headers_extra=headers_extra,
            shape="text=True", body=json.dumps(payload).encode("utf-8"),
        )


def _post_json_recorded(url, payload, *, accept, headers_extra, preserve_cooldown_after_429=False):
    headers = request_headers(url=url, accept=accept, profile="api")
    headers["User-Agent"] = _UA
    headers["Content-Type"] = "application/json"
    if headers_extra:
        headers.update(headers_extra)
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")

    host = (urllib.parse.urlparse(url).netloc or "").lower()
    probe = _recovery_probe_for_active_module()
    last_exc: Exception | None = None
    physical_429_count = 0
    physical_429_tokens: list[object] = []
    limiter_wait_deadline = time.monotonic() + MAX_LIMITER_WAIT_SECONDS
    limiter = _shared_host_limiter()
    redirect_host: str | None = None  # host that answered a 429 after a redirect
    for attempt in range(MAX_ATTEMPTS):
        if probe is not None and probe.physical_requests:
            if last_exc is not None:
                break
            raise _ProviderRecoveryProbeSpent(
                "provider recovery probe already used its physical request"
            )
        try:
            with _perf.span("resolve_wait", host):
                admission_token = limiter.acquire(
                    host,
                    max_wait_seconds=max(0.0, limiter_wait_deadline - time.monotonic()),
                )
                if redirect_host:
                    # A 429 from the redirect target must also gate the retry.
                    limiter.acquire(
                        redirect_host,
                        max_wait_seconds=max(0.0, limiter_wait_deadline - time.monotonic()),
                    )
        except _host_limiter.HostCooldownExceeded as e:
            failure = (
                e if preserve_cooldown_after_429 else last_exc
                if isinstance(last_exc, urllib.error.HTTPError) and last_exc.code == 429
                else e
            )
            failure.physical_429_count = physical_429_count
            failure.physical_429_tokens = tuple(physical_429_tokens)
            _record_provider_failure(failure)
            raise failure
        if probe is not None and not probe.claim_request():
            if last_exc is not None:
                break
            raise _ProviderRecoveryProbeSpent(
                "provider recovery probe already used its physical request"
            )
        try:
            started = time.monotonic()
            started_at_ms = int(time.time() * 1000)
            response_status = None
            with _perf.span("http", host):
                with open_request(req, timeout=TIMEOUT) as r:
                    response_status = r.status
                    response_headers = getattr(r, "headers", {})
                    body_limit = _http_body_limits.response_body_limit(
                        response_headers, profile="api", accept=accept
                    )
                    body = _http_body_limits.read_limited_body(
                        r, limit_bytes=body_limit, headers=response_headers,
                        deadline=started + TIMEOUT,
                    ).decode("utf-8", errors="replace")
            if probe is not None:
                probe.record_response(response_status)
            _report_success(limiter, host, r)
            _transport_telemetry.record_attempt(
                method="POST",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                status=response_status,
            )
            return response_status, body
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = _retry_after_seconds(e)
                redirect_host = _cool_answering_host(
                    limiter, e, url, host, wait, admission_token
                ) or redirect_host
                physical_429_count += 1
                physical_429_tokens.append(object())
                last_exc = e
            elif e.code in RETRYABLE_SERVER_CODES:
                last_exc = e
            else:
                _record_provider_failure(e)
            _transport_telemetry.record_attempt(
                method="POST",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                status=e.code,
                error=e,
                retry_after_seconds=_retry_after_header_seconds(e) if e.code == 429 else None,
            )
            if e.code == 429:
                continue
            if e.code in RETRYABLE_SERVER_CODES:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise
        except _public_http.PublicFetchPolicyError as e:
            # A policy refusal is decided before any socket opens: never retry it.
            _transport_telemetry.record_attempt(
                method="POST",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                error=e,
            )
            _record_provider_failure(e)
            raise
        except (TimeoutError, socket.timeout, urllib.error.URLError, OSError) as e:
            last_exc = e
            _transport_telemetry.record_attempt(
                method="POST",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                error=e,
            )
            time.sleep(1.0 * (attempt + 1))
            continue
        except Exception as e:
            if isinstance(e, _http_body_limits.HTTPBodyLimitError):
                _record_provider_failure(e)
            _transport_telemetry.record_attempt(
                method="POST",
                url=url,
                attempt_number=attempt + 1,
                started=started,
                started_at_ms=started_at_ms,
                status=response_status,
                error=e,
            )
            raise
    failure = last_exc if last_exc is not None else OSError("_post_json failed after 3 attempts")
    _record_provider_failure(failure)
    raise failure
