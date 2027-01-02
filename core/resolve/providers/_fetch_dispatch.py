# core/resolve/providers/_fetch_dispatch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fetch-side provider dispatch: candidate, landing and direct-text collection.

Registry lookups go through the package module (``_registry``) at call time,
so a name patched on ``core.resolve.providers`` is seen here exactly as before
the split.  The package re-exports every name defined here."""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
import os
import urllib.parse

from .. import providers as _registry
from ._credentials import _credential_for_fetch_provider
from ._results import (
    ProviderResult,
    _diagnostics_from_exception,
    _provider_label,
    _with_scoped_failure,
    normalize_provider_result,
)

try:
    from .. import http as resolve_http
except ImportError:  # pragma: no cover - direct execution fallback
    from resolve import http as resolve_http


def _provider_workers(modules: list, environ: dict[str, str]) -> int:
    if len(modules) <= 1:
        return len(modules)
    raw = (environ.get(_registry.ENV_FETCH_PROVIDER_WORKERS) or "").strip()
    if raw:
        try:
            return max(1, min(len(modules), int(raw)))
        except ValueError:
            pass
    return min(4, len(modules))


def _is_fetch_admission_deferred(exc: BaseException) -> bool:
    """Keep a Fetch-side admission defer out of provider error normalization."""
    try:
        from core.fetch.transport.http import FetchAdmissionDeferred
    except ImportError:
        return False
    return isinstance(exc, FetchAdmissionDeferred)


def _callback_fetch_admission_deferred(kwargs: dict):
    callback = kwargs.get("get_fn")
    getter = getattr(callback, "fetch_admission_deferred", None)
    return getter() if callable(getter) else None


def _provider_kwargs(kwargs: dict) -> dict:
    """Give each provider an independent Fetch-admission callback latch."""
    callback = kwargs.get("get_fn")
    factory = getattr(callback, "for_provider", None)
    if not callable(factory):
        return kwargs
    scoped = dict(kwargs)
    scoped["get_fn"] = factory()
    return scoped


class _ProviderItems(list):
    """Private list carrier retaining a provider admission deferral."""

    def __init__(self, items=(), *, deferred=None):
        super().__init__(items)
        self.fetch_admission_deferred = deferred


def _earliest_deferred(batches) -> BaseException | None:
    deferred = [
        getattr(batch, "fetch_admission_deferred", None)
        for batch in batches
    ]
    deferred = [item for item in deferred if _is_fetch_admission_deferred(item)]
    if not deferred:
        return None
    return min(deferred, key=lambda item: getattr(item, "not_before", float("inf")))


def _deferred_row(provider: str, exc: BaseException) -> dict:
    return {
        "provider": provider,
        "items": [],
        "status": "rate_limit_deferred",
        "error": None,
        "reason": str(exc),
        "error_type": "rate_limit",
        "error_reason": str(exc),
        "retryable": True,
        "http_status": None,
        "deferred_host": getattr(exc, "host", None),
        "deferred_until": getattr(exc, "not_before", None),
    }


def _call_provider_fn(mod, fn_name: str, kwargs: dict) -> list[dict]:
    fn = getattr(mod, fn_name, None)
    if not callable(fn):
        return []
    try:
        provider_kwargs = _provider_kwargs(kwargs)
        with resolve_http.provider_failure_scope() as scope:
            binding = _credential_for_fetch_provider(mod, provider_kwargs.get("environ"))
            if binding:
                from core.fetch.transport import transport_telemetry
                with transport_telemetry.credential_scope(
                    provider=binding[0], env_name=binding[1]
                ):
                    raw = fn(**provider_kwargs)
            else:
                raw = fn(**provider_kwargs)
        deferred = _callback_fetch_admission_deferred(provider_kwargs) or scope.get("exception")
        items = _with_scoped_failure(normalize_provider_result(raw), scope).items
        return _ProviderItems(items, deferred=deferred if _is_fetch_admission_deferred(deferred) else None)
    except Exception as exc:
        if _is_fetch_admission_deferred(exc):
            return _ProviderItems(deferred=exc)
        return []


def _provider_row(mod, fn_name: str, kwargs: dict) -> dict:
    provider = _provider_label(mod)
    fn = getattr(mod, fn_name, None)
    if not callable(fn):
        return {
            "provider": provider, "items": [], "status": "skipped",
            "error": "fn_not_available", "reason": f"{fn_name} not available",
        }
    try:
        provider_kwargs = _provider_kwargs(kwargs)
        with resolve_http.provider_failure_scope() as scope:
            binding = _credential_for_fetch_provider(mod, provider_kwargs.get("environ"))
            if binding:
                from core.fetch.transport import transport_telemetry
                with transport_telemetry.credential_scope(
                    provider=binding[0], env_name=binding[1]
                ):
                    raw = fn(**provider_kwargs)
            else:
                raw = fn(**provider_kwargs)
        deferred = _callback_fetch_admission_deferred(provider_kwargs) or scope.get("exception")
        normalized = _with_scoped_failure(normalize_provider_result(raw), scope)
        raw_items = raw.items if isinstance(raw, ProviderResult) else (
            raw.get("items") if isinstance(raw, Mapping) and "items" in raw else raw
        )
        item_count = len(raw_items) if isinstance(raw_items, (list, tuple)) else 0
        invalid_count = item_count - len(normalized.items)
        row = {
            "provider": provider,
            **normalized.to_dict(),
            "status": normalized.status if not invalid_count else "partial",
            "error": None,
        }
        if _is_fetch_admission_deferred(deferred):
            row.update(_deferred_row(provider, deferred))
            row["items"] = normalized.items
            if normalized.items:
                row["status"] = "partial"
        # A provider may use this private list subclass carrier to describe an
        # already-issued API lookup without changing the list return contract.
        attempts = getattr(raw, "_fetch_execution_attempts", None)
        if isinstance(attempts, list):
            row["execution_attempts"] = [dict(item) for item in attempts if isinstance(item, dict)]
        provider_error = getattr(raw, "_provider_error", None)
        if isinstance(provider_error, Mapping):
            row.update({
                key: provider_error.get(key)
                for key in ("status", "error_type", "error_reason", "retryable", "http_status")
                if key in provider_error
            })
        if normalized.error_type == "invalid_provider_result":
            row["reason"] = f"{fn_name} returned {type(raw).__name__}, expected a list"
            row["error"] = "invalid_provider_result"
        elif invalid_count:
            row["reason"] = f"ignored {invalid_count} non-object item(s)"
        elif normalized.error_reason:
            row["reason"] = normalized.error_reason
        return row
    except Exception as exc:
        if _is_fetch_admission_deferred(exc):
            return _deferred_row(provider, exc)
        return {
            "provider": provider, "items": [], "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
            "reason": f"{fn_name} raised an exception",
            **_diagnostics_from_exception(exc),
        }


def canonical_candidate_key(
    url: object,
    *,
    normalize_doi=None,
) -> str:
    """Stable, conservative identity for logical candidate URL de-duplication.

    It intentionally keeps paths and query strings untouched: repository query
    parameters often select a particular file.  DOI resolver aliases are the
    one semantic rewrite we make, because they identify the same DOI rather than
    different HTTP resources.
    """
    text = str(url or "").strip()
    if not text:
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
        host = (parsed.hostname or "").lower()
    except ValueError:
        # urllib rejects the URL; keep it verbatim so the fetch fails per reference.
        return text
    doi_hosts = {"doi.org", "dx.doi.org", "www.doi.org", "www.dx.doi.org"}
    if host in doi_hosts:
        raw_doi = urllib.parse.unquote(parsed.path.lstrip("/"))
        normalized_doi = normalize_doi(raw_doi) if callable(normalize_doi) else raw_doi.strip()
        if normalized_doi:
            # DOI matching is case-insensitive; preserve original URL spelling
            # separately as an alias rather than splitting one logical DOI.
            return f"doi:{str(normalized_doi).lower()}"
    scheme = parsed.scheme.lower()
    if not scheme or not host:
        return text
    try:
        port = parsed.port
    except ValueError:
        return text
    netloc = host
    if port and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        netloc = f"{host}:{port}"
    return urllib.parse.urlunsplit((scheme, netloc, parsed.path or "/", parsed.query, ""))


def _collect_provider_items(modules: list, fn_name: str, kwargs: dict, environ: dict[str, str]):
    workers = _provider_workers(modules, environ)
    if workers <= 1:
        return [_call_provider_fn(mod, fn_name, kwargs) for mod in modules]
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_call_provider_fn, mod, fn_name, kwargs) for mod in modules]
        return [future.result() for future in futures]


def _collect_provider_rows(modules: list, fn_name: str, kwargs: dict, environ: dict[str, str]):
    workers = _provider_workers(modules, environ)
    if workers <= 1:
        return [_provider_row(mod, fn_name, kwargs) for mod in modules]
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_provider_row, mod, fn_name, kwargs) for mod in modules]
        return [future.result() for future in futures]


def status_rows(*, ref=None, email=None, environ=None) -> list[dict]:
    env = environ or os.environ
    rows = []
    for name in _registry.configured_names(env):
        mod = _registry.load_module(name)
        if mod is None:
            rows.append({"name": name, "enabled": False, "reason": "module not loadable"})
            continue
        enabled = _registry._enabled(mod, ref=ref, email=email, environ=env)
        rows.append(
            {
                "name": getattr(mod, "NAME", name),
                "enabled": enabled,
                "reason": None if enabled else _registry._disabled_reason(
                    mod, ref=ref, email=email, environ=env
                ),
            }
        )
    rows.sort(key=lambda row: row["name"])
    return rows


def candidate_items(
    ref: dict,
    *,
    email=None,
    normalize_doi,
    kind_from_url,
    get_fn,
    environ: dict[str, str] | None = None,
    preprint_resolvers: bool = False,
) -> list[dict]:
    env = environ or os.environ
    out = []
    seen: dict[tuple[str, tuple[str, str]], dict] = {}
    modules = _registry.enabled_modules(
        ref=ref, email=email, environ=env, preprint_resolvers=preprint_resolvers
    )
    batches = _collect_provider_items(
        modules,
        "candidate_items",
        {
            "ref": ref,
            "email": email,
            "normalize_doi": normalize_doi,
            "kind_from_url": kind_from_url,
            "get_fn": get_fn,
            "environ": env,
        },
        env,
    )
    for items in batches:
        for item in items:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            key = canonical_candidate_key(url, normalize_doi=normalize_doi)
            scope = (item.get("profile") or item.get("fetch_profile") or "",
                     item.get("strategy") or item.get("fetch_strategy") or "")
            if not url or not key:
                continue
            dedup_key = (key, scope)
            current = seen.get(dedup_key)
            if current is not None:
                aliases = list(current.get("url_aliases") or [])
                for alias in (current.get("url"), url, *(item.get("url_aliases") or [])):
                    if alias and alias not in aliases:
                        aliases.append(alias)
                if len(aliases) > 1:
                    current["url_aliases"] = aliases
                provenance = list(current.get("provenance") or [])
                for value in (current.get("discovered_via"), item.get("discovered_via"),
                              current.get("method"), item.get("method"), *(item.get("provenance") or [])):
                    if value and value not in provenance:
                        provenance.append(value)
                if provenance:
                    current["provenance"] = provenance
                continue
            row = dict(item)
            row.setdefault("candidate_key", key)
            seen[dedup_key] = row
            out.append(row)
    return _ProviderItems(out, deferred=_earliest_deferred(batches))


def preprint_candidate_items(
    ref: dict,
    *,
    email=None,
    normalize_doi,
    kind_from_url,
    get_fn,
    environ: dict[str, str] | None = None,
) -> list[dict]:
    return _registry.candidate_items(
        ref,
        email=email,
        normalize_doi=normalize_doi,
        kind_from_url=kind_from_url,
        get_fn=get_fn,
        environ=environ,
        preprint_resolvers=True,
    )


def landing_items(
    url: str,
    *,
    ref: dict | None = None,
    email=None,
    kind_from_url,
    get_fn,
    environ: dict[str, str] | None = None,
) -> list[dict]:
    """Expand an already-fetched landing through provider-specific APIs.

    Landing expansion is intentionally separate from ``candidate_items``: it
    must not cause every provider to pre-fetch arbitrary publisher pages while
    the initial candidate queue is being assembled.
    """
    env = environ or os.environ
    modules = _registry.enabled_modules(ref=ref, email=email, environ=env)
    batches = _collect_provider_items(
        modules,
        "landing_items",
        {
            "url": url,
            "ref": ref,
            "email": email,
            "kind_from_url": kind_from_url,
            "get_fn": get_fn,
            "environ": env,
        },
        env,
    )
    out = []
    seen = set()
    for items in batches:
        for item in items:
            if not isinstance(item, dict):
                continue
            candidate_url = item.get("url")
            if not candidate_url or candidate_url in seen:
                continue
            seen.add(candidate_url)
            out.append(item)
    return _ProviderItems(out, deferred=_earliest_deferred(batches))


def candidate_rows(
    ref: dict,
    *,
    email=None,
    normalize_doi,
    kind_from_url,
    get_fn,
    environ: dict[str, str] | None = None,
) -> list[dict]:
    env = environ or os.environ
    modules = _registry.enabled_modules(ref=ref, email=email, environ=env)
    return _collect_provider_rows(
        modules,
        "candidate_items",
        {
            "ref": ref,
            "email": email,
            "normalize_doi": normalize_doi,
            "kind_from_url": kind_from_url,
            "get_fn": get_fn,
            "environ": env,
        },
        env,
    )


def direct_text_items(
    ref: dict,
    *,
    email=None,
    normalize_doi,
    get_fn,
    environ: dict[str, str] | None = None,
) -> list[dict]:
    env = environ or os.environ
    out = []
    seen = set()
    modules = _registry.enabled_modules(ref=ref, email=email, environ=env)
    batches = _collect_provider_items(
        modules,
        "direct_text_items",
        {
            "ref": ref,
            "email": email,
            "normalize_doi": normalize_doi,
            "get_fn": get_fn,
            "environ": env,
        },
        env,
    )
    for items in batches:
        for item in items:
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            source_ref = item.get("source_ref") or item.get("url") or item.get("method")
            key = (item.get("method"), source_ref, text)
            if not text or key in seen:
                continue
            seen.add(key)
            out.append(item)
    return _ProviderItems(out, deferred=_earliest_deferred(batches))


def direct_text_rows(
    ref: dict,
    *,
    email=None,
    normalize_doi,
    get_fn,
    environ: dict[str, str] | None = None,
) -> list[dict]:
    env = environ or os.environ
    modules = _registry.enabled_modules(ref=ref, email=email, environ=env)
    return _collect_provider_rows(
        modules,
        "direct_text_items",
        {
            "ref": ref,
            "email": email,
            "normalize_doi": normalize_doi,
            "get_fn": get_fn,
            "environ": env,
        },
        env,
    )
