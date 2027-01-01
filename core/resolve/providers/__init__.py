#!/usr/bin/env python3
# core/resolve/providers/__init__.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Unified provider registry for resolve and fetch capabilities.

Provider modules may expose a resolve capability (`RESOLVE_NAME` or `NAME`, `supports`,
`discover`) and/or a fetch capability (`enabled`, `disabled_reason`, `candidate_items`,
`candidate_rows`, `direct_text_items`, `direct_text_rows`). `core.resolve` consumes the
resolve-side helpers here, while `core.fetch` consumes the fetch-side helpers.

Note: `core/resolve/providers.json` is the external config file for ordering/rates, while this
`core/resolve/providers/` package holds the Python provider modules themselves.

This module keeps discovery, ordering and resolver invocation.  The rest lives in private
sibling modules and is re-exported here: `_credentials` (credential descriptors and
scopes), `_results` (typed provider results and diagnostics), `_contracts` (issue
attestation, coordinate occupancy, journal coverage, article lookups, authoritative
identifiers) and `_fetch_dispatch` (fetch-side candidate collection).
"""

from __future__ import annotations

import importlib
import os
import pkgutil
from types import ModuleType
from collections.abc import Mapping

try:
    from .. import http as resolve_http
except ImportError:  # pragma: no cover - direct execution fallback
    from resolve import http as resolve_http

try:
    from .. import provider_config
except ImportError:  # pragma: no cover - direct execution fallback
    from resolve import provider_config

from ._credentials import (  # noqa: F401 - re-exported registry API
    credential_descriptors,
    _credential_for_fetch_provider,
    _credential_for_resolver,
    credential_scope_for_resolver,
)

from ._results import (  # noqa: F401 - re-exported registry API
    _diagnostics_from_exception,
    _diagnostics_from_result,
    _http_status_from_exception,
    normalize_provider_result,
    _provider_label,
    ProviderResult,
    _with_scoped_failure,
)

from ._contracts import (  # noqa: F401 - re-exported registry API
    article_lookup_capable,
    _ARTICLE_LOOKUP_COMPLETIONS,
    article_lookups,
    attest_issues,
    authoritative_identifier_capable,
    authoritative_identifier_via,
    coordinate_occupancy_capable,
    coordinate_occupancy_via,
    _incomplete_issue_attestation,
    _inconclusive_coordinate_occupancy,
    issue_attestation_capable,
    _ISSUE_STATUSES,
    _ISSUE_TARGET_STATUSES,
    _module_enabled,
    _normalize_coordinate_occupancy,
    _normalize_issue_attestation,
    _OCCUPANCY_STATUSES,
    occupy_coordinates,
    superseded_identifier_schemes,
    _occupancy_identity_bases,
)

from ._fetch_dispatch import (  # noqa: F401 - re-exported registry API
    _call_provider_fn,
    _callback_fetch_admission_deferred,
    candidate_items,
    candidate_rows,
    canonical_candidate_key,
    _collect_provider_items,
    _collect_provider_rows,
    _deferred_row,
    direct_text_items,
    direct_text_rows,
    _earliest_deferred,
    _is_fetch_admission_deferred,
    landing_items,
    preprint_candidate_items,
    _provider_kwargs,
    _provider_row,
    _provider_workers,
    _ProviderItems,
    status_rows,
)


ENV_FETCH_PROVIDERS = provider_config.ENV_FETCH_PROVIDERS
ENV_FETCH_PROVIDER_ORDER = provider_config.ENV_FETCH_PROVIDER_ORDER
ENV_FETCH_PROVIDER_WORKERS = "CITATION_VERIFIER_FETCH_PROVIDER_WORKERS"

_FETCH_CAPABILITY_ATTRS = (
    "enabled",
    "disabled_reason",
    "candidate_items",
    "candidate_rows",
    "landing_items",
    "direct_text_items",
    "direct_text_rows",
)
_REGISTRY_CACHE: dict[str, ModuleType] | None = None


def _manifest(module: object) -> dict[str, object]:
    raw = getattr(module, "MANIFEST", None)
    return raw if isinstance(raw, dict) else {}


def origin_name(module: object | None) -> str:
    if module is None:
        return ""
    manifest = _manifest(module)
    origin = str(manifest.get("origin") or getattr(module, "NAME", "") or "").strip().lower()
    return origin


def _via_aliases(module: object) -> set[str]:
    aliases = set()
    manifest = _manifest(module)
    for value in manifest.get("via_aliases") or []:
        text = str(value or "").strip().lower()
        if text:
            aliases.add(text)
    for value in (
        origin_name(module),
        getattr(module, "NAME", ""),
        getattr(module, "RESOLVE_NAME", ""),
    ):
        text = str(value or "").strip().lower()
        if text:
            aliases.add(text)
    return aliases


def _resolve_name(module: object) -> str:
    return str(
        getattr(module, "RESOLVE_NAME", None)
        or getattr(module, "NAME", "")
        or ""
    ).strip()


def _resolve_capable(module: object) -> bool:
    return bool(
        _resolve_name(module)
        and callable(getattr(module, "supports", None))
        and callable(getattr(module, "discover", None))
    )


def call_resolver(
    module: object, ref: dict, *, mode: str | None = None,
    identifier: Mapping[str, object] | None = None,
) -> dict | None:
    """Invoke a resolver while preserving structured provider diagnostics.

    Current resolver modules return one result mapping or ``None``.
    """
    via = _resolve_name(module) or _provider_label(module)
    supports = getattr(module, "supports", None)
    if mode is None:
        invoke = getattr(module, "discover", None)
        invoke_args = (ref,)
    elif mode == "identifier_fallback":
        supports = getattr(module, "supports_identifier_fallback", None)
        invoke = getattr(module, "discover_identifier_fallback", None)
        invoke_args = (ref,)
    elif mode == "identifier_validation":
        supports = getattr(module, "supports_identifier_validation", None)
        invoke = getattr(module, "validate_discovered_identifier", None)
        invoke_args = (ref, identifier)
        if not isinstance(identifier, Mapping):
            raise ValueError("identifier-validation mode requires a typed identifier")
    else:
        raise ValueError("unsupported resolver invocation mode")
    try:
        if callable(supports) and not supports(ref):
            return None
        if not callable(invoke):
            return None
        with resolve_http.provider_failure_scope(module=module) as scope:
            with credential_scope_for_resolver(module):
                raw = invoke(*invoke_args)
    except resolve_http.ProviderCooldownDeferred:
        raise
    except Exception as exc:
        return {
            "status": "unresolved", "via": via,
            "reason": f"provider failure: {resolve_http.error_reason(exc)}",
            **{
                key: value
                for key, value in _diagnostics_from_exception(exc).items()
                if value is not None
            },
        }

    if raw is None:
        scoped = _with_scoped_failure(ProviderResult(items=[]), scope)
        if not scoped.error_type:
            return None
        return {
            "status": "unresolved", "via": via,
            "reason": scoped.error_reason,
            # The registry outcome status ("error") is not a resolver status.
            **{key: value for key, value in scoped.to_dict().items()
               if key not in {"items", "status"} and value is not None},
        }
    if isinstance(raw, Mapping):
        result = dict(raw)
        result.setdefault("via", via)
        result.update({key: value for key, value in _diagnostics_from_result(result).items()
                       if result.get(key) is None})
        scoped = _with_scoped_failure(ProviderResult(items=[]), scope)
        if scoped.error_type:
            result.setdefault("error_type", scoped.error_type)
            result.setdefault("error_reason", scoped.error_reason)
            result.setdefault("retryable", scoped.retryable)
            if scoped.http_status is not None:
                result.setdefault("http_status", scoped.http_status)
        return result

    raise TypeError("resolver must return a mapping or None")


def _fetch_capable(module: object) -> bool:
    if bool(getattr(module, "PREPRINT_RESOLVER", False)):
        return True
    for attr in _FETCH_CAPABILITY_ATTRS:
        if callable(getattr(module, attr, None)):
            return True
    return False


def _discover_modules() -> dict[str, ModuleType]:
    registry: dict[str, ModuleType] = {}
    for module_info in pkgutil.iter_modules(__path__):
        name = str(module_info.name or "").strip().lower()
        if not name or name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{name}")
        registry[name] = module
    return registry


def get_registry() -> dict[str, ModuleType]:
    global _REGISTRY_CACHE
    if _REGISTRY_CACHE is None:
        _REGISTRY_CACHE = _discover_modules()
    return dict(_REGISTRY_CACHE)


def get(name: str | None) -> ModuleType | None:
    normalized = str(name or "").strip().lower()
    if not normalized:
        return None
    registry = get_registry()
    module = registry.get(normalized)
    if module is not None:
        return module
    for candidate in registry.values():
        resolve_name = _resolve_name(candidate).lower()
        if resolve_name == normalized:
            return candidate
    return None


def _resolve_key(module: object) -> str:
    module_name = str(getattr(module, "__name__", "") or "")
    return module_name.rsplit(".", 1)[-1].strip().lower()


def merge_order(
    registry: dict[str, object],
    configured: list[str] | None = None,
) -> list[str]:
    aliases: dict[str, str] = {}
    for name, module in registry.items():
        normalized_name = str(name).strip().lower()
        aliases[normalized_name] = name
        resolve_name = _resolve_name(module)
        if resolve_name:
            aliases[resolve_name.strip().lower()] = name
        module_key = _resolve_key(module)
        if module_key:
            aliases[module_key] = name
    requested: list[str] = []
    for item in configured or provider_config.load().get("resolve_order") or []:
        normalized = str(item).strip().lower()
        resolved = aliases.get(normalized)
        if resolved is None and f"{normalized}_search" in registry:
            resolved = f"{normalized}_search"
        requested.append(resolved if resolved is not None else normalized)
    return provider_config.merge_order(
        list(registry.keys()),
        requested,
        label="provider resolve",
        warn_unknown=False,
    )


def load_order(registry: dict[str, object] | None = None) -> list[str]:
    return merge_order(registry or REGISTRY)


def resolve_capable() -> dict[str, ModuleType]:
    registry = get_registry()
    modules_by_name: dict[str, ModuleType] = {}
    for module in registry.values():
        if not _resolve_capable(module):
            continue
        resolve_name = _resolve_name(module)
        if resolve_name:
            modules_by_name[resolve_name] = module
    ordered_names = load_order(modules_by_name)
    return {name: modules_by_name[name] for name in ordered_names if name in modules_by_name}


def resolve_enrichers() -> list[ModuleType]:
    enrichers: list[ModuleType] = []
    for module in resolve_capable().values():
        if callable(getattr(module, "enrich", None)):
            enrichers.append(module)
    return enrichers


def provider_name_for_via(via: str | None) -> str | None:
    via_text = str(via or "").strip().lower()
    if not via_text:
        return None
    for module in get_registry().values():
        aliases = _via_aliases(module)
        if via_text in aliases:
            return origin_name(module) or _resolve_key(module)
        if any(via_text.startswith(f"{alias}:") for alias in aliases):
            return origin_name(module) or _resolve_key(module)
    return None


def is_weak_abstract_origin(via: str | None) -> bool:
    via_text = str(via or "").strip().lower()
    if not via_text:
        return False
    for module in get_registry().values():
        if not _manifest(module).get("weak_abstract_origin"):
            continue
        aliases = _via_aliases(module)
        if via_text in aliases or any(via_text.startswith(f"{alias}:") for alias in aliases):
            return True
    return False


def load_module(name: str):
    module = get_registry().get(str(name or "").strip().lower())
    if module is None or not _fetch_capable(module):
        return None
    return module


def request_headers_for_candidate(
    candidate: Mapping[str, object], *, environ: dict[str, str] | None = None
) -> dict[str, str] | None:
    """Obtain provider credentials only at the outbound-request boundary.

    Candidate rows are persisted and traced, so credentials must never be put
    on them.  A provider may instead expose ``request_headers(candidate,
    environ)``; this narrow hook is invoked immediately before the standard
    fetch transport sends the candidate URL.
    """
    if not isinstance(candidate, Mapping):
        return None
    claims = []
    for candidate_module in get_registry().values():
        owns = getattr(candidate_module, "owns_request_url", None)
        if callable(owns):
            try:
                if owns(candidate):
                    claims.append(candidate_module)
            except Exception:
                claims.append(candidate_module)
    if len(claims) > 1:
        return {}
    if claims:
        module = claims[0]
        claimed = True
    else:
        module = load_module(str(candidate.get("method") or ""))
        claimed = False
    hook = getattr(module, "request_headers", None) if module is not None else None
    if not callable(hook):
        return {} if claimed else None
    try:
        raw = hook(candidate, environ=os.environ if environ is None else environ)
    except Exception:
        return {}
    if raw is None and not claimed:
        return None
    if not isinstance(raw, Mapping):
        return {}
    headers: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key or "").strip()
        text = str(value or "").strip()
        if name and text and "\r" not in name + text and "\n" not in name + text:
            headers[name] = text
    binding = (
        _credential_for_fetch_provider(module, environ)
        if module is not None
        else None
    )
    if binding and headers:
        # A dict subclass carries only the public env name/provider, never the
        # header value.  The transport consumes it at the physical-call scope.
        class _CredentialHeaders(dict):
            pass
        result = _CredentialHeaders(headers)
        result.credential_binding = binding
        return result
    return headers


def discover_names() -> list[str]:
    discovered = [
        name for name, module in get_registry().items()
        if _fetch_capable(module)
    ]
    return sorted(discovered)


def fetch_capable(environ: dict[str, str] | None = None) -> dict[str, ModuleType]:
    modules_by_name = {
        name: module for name, module in get_registry().items() if _fetch_capable(module)
    }
    ordered_names = provider_config.merge_order(
        list(modules_by_name.keys()),
        provider_config.load(environ=environ).get("fetch_order") or [],
        label="provider fetch",
        warn_unknown=False,
    )
    return {name: modules_by_name[name] for name in ordered_names if name in modules_by_name}


def configured_names(environ: dict[str, str] | None = None) -> list[str]:
    env = environ or os.environ
    discovered = discover_names()
    config_order = provider_config.load().get("fetch_order") or []
    configured = provider_config.merge_order(
        discovered,
        list(config_order),
        label="fetch provider",
        warn_unknown=False,
    )
    raw = (env.get(ENV_FETCH_PROVIDERS) or "auto").strip()
    if not raw or raw.lower() == "auto":
        return configured
    requested = []
    known = set(discovered)
    for name in provider_config.load(environ=env).get("fetch_order") or []:
        if name in known and name not in requested:
            requested.append(name)
    return requested


def ordered_names(environ: dict[str, str] | None = None) -> list[str]:
    env = environ or os.environ
    configured = configured_names(env)
    raw = (env.get(ENV_FETCH_PROVIDER_ORDER) or "").strip()
    if raw:
        return provider_config.merge_order(
            configured,
            provider_config.load(environ=env).get("fetch_order") or [],
            label="fetch provider",
        )
    config_order = provider_config.load().get("fetch_order") or []
    return provider_config.merge_order(
        configured,
        list(config_order),
        label="fetch provider",
        warn_unknown=False,
    )


def _enabled(module, *, ref=None, email=None, environ=None) -> bool:
    fn = getattr(module, "enabled", None)
    if callable(fn):
        return bool(fn(ref=ref, email=email, environ=environ or os.environ))
    return True


def _disabled_reason(module, *, ref=None, email=None, environ=None) -> str | None:
    fn = getattr(module, "disabled_reason", None)
    if callable(fn):
        return fn(ref=ref, email=email, environ=environ or os.environ)
    return None


def is_preprint_resolver(module) -> bool:
    return bool(getattr(module, "PREPRINT_RESOLVER", False))


def enabled_modules(*, ref=None, email=None, environ=None, preprint_resolvers=False) -> list:
    env = environ or os.environ
    modules = []
    for name in ordered_names(env):
        mod = load_module(name)
        if mod is None:
            continue
        if is_preprint_resolver(mod) != bool(preprint_resolvers):
            continue
        if _enabled(mod, ref=ref, email=email, environ=env):
            modules.append(mod)
    return modules


def reset_for_tests() -> None:
    global _REGISTRY_CACHE, REGISTRY, ORDER
    _REGISTRY_CACHE = None
    REGISTRY = resolve_capable()
    ORDER = load_order(REGISTRY)


REGISTRY = resolve_capable()
ORDER = load_order(REGISTRY)
