#!/usr/bin/env python3
# core/resolve/resolver_fallback.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolver fallback ordering, discovery-state validation and fallback continuation."""

import importlib

try:
    from .identifier_repair import ProviderDeferredWork
    from .provider_attempts import _append_provider_attempt
    from . import http as _http
except ImportError:  # direct execution
    from resolve.identifier_repair import ProviderDeferredWork
    from resolve.provider_attempts import _append_provider_attempt
    _http = importlib.import_module("resolve.http")


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


_DISCOVERY_FALLBACK_STATE_KEYS = {
    "ref", "result", "attempts", "discovery_only",
    "publisher_uri_discovered_candidate_selected", "primary_module",
    "fallback_modules", "max_rounds", "round_idx", "stage",
    "primary_result", "blocked_preprint", "next_fallback_index",
    "deferred_fallback_index", "finish_current_round",
}


def _try_resolvers_with_fallback(
    primary_key: str,
    ref: dict,
    *,
    result: dict | None,
    attempts: list[dict],
    can_use_title_search: bool = True,
    max_rounds: int = 3,
    discovery_only: bool = False,
    publisher_uri_discovered_candidate_selected: bool = False,
) -> dict | None:
    """Try the primary resolver, falling back on retryable failures or legacy 429s."""
    _svc = _resolve_module()
    _load_fallback_order = _svc._load_fallback_order
    _resolver_registry = _svc._resolver_registry
    if not can_use_title_search:
        return None

    registry = _resolver_registry()
    primary_module = registry.get(primary_key)
    if primary_module is None:
        return None
    primary_supports = getattr(primary_module, "supports", None)
    if callable(primary_supports) and not primary_supports(ref):
        return None

    full_order = _load_fallback_order()
    fallback_order = [
        name for name in full_order
        if name != primary_key
        and name in registry
        and not getattr(registry[name], "LOCAL_ACCELERATOR", False)
    ]

    state = {
        "ref": ref,
        "result": result,
        "attempts": attempts,
        "discovery_only": discovery_only,
        "publisher_uri_discovered_candidate_selected": (
            publisher_uri_discovered_candidate_selected
        ),
        "primary_module": primary_module,
        "fallback_modules": [registry[name] for name in fallback_order],
        "max_rounds": max_rounds,
        "round_idx": 0,
        "stage": "primary",
        "primary_result": None,
        "blocked_preprint": False,
        "next_fallback_index": 0,
        "deferred_fallback_index": -1,
        "finish_current_round": False,
    }
    return _continue_resolver_fallback(state)


def _validate_discovery_fallback_state(state: dict) -> None:
    """Fail closed on malformed memory-only fallback continuation state."""
    if (
        type(state) is not dict
        or set(state) != _DISCOVERY_FALLBACK_STATE_KEYS
        or type(state["ref"]) is not dict
        or state["result"] is not None and type(state["result"]) is not dict
        or type(state["attempts"]) is not list
        or any(type(attempt) is not dict for attempt in state["attempts"])
        or type(state["discovery_only"]) is not bool
        or type(state["publisher_uri_discovered_candidate_selected"]) is not bool
        or not callable(getattr(state["primary_module"], "discover", None))
        or type(state["fallback_modules"]) is not list
        or any(not callable(getattr(module, "discover", None)) for module in state["fallback_modules"])
        or type(state["max_rounds"]) is not int
        or state["max_rounds"] < 1
        or type(state["round_idx"]) is not int
        or not 0 <= state["round_idx"] < state["max_rounds"]
        or type(state["stage"]) is not str
        or state["stage"] not in {"primary", "fallback", "fallback_resume"}
        or state["primary_result"] is not None and type(state["primary_result"]) is not dict
        or type(state["blocked_preprint"]) is not bool
        or type(state["next_fallback_index"]) is not int
        or not 0 <= state["next_fallback_index"] <= len(state["fallback_modules"])
        or type(state["deferred_fallback_index"]) is not int
        or not -1 <= state["deferred_fallback_index"] < len(state["fallback_modules"])
        or state["stage"] == "fallback_resume"
        and (
            state["deferred_fallback_index"] < 0
            or state["next_fallback_index"] != state["deferred_fallback_index"] + 1
        )
        or state["stage"] != "fallback_resume" and state["deferred_fallback_index"] != -1
        or type(state["finish_current_round"]) is not bool
    ):
        raise ValueError("invalid resolver fallback continuation")


def _continue_resolver_fallback(
    state: dict, *, deferred_work: ProviderDeferredWork | None = None,
) -> dict | None:
    """Resume one deterministic primary/fallback suffix without replaying attempts."""
    _svc = _resolve_module()
    _call_registry_resolver = _svc._call_registry_resolver
    _is_published_preprint_candidate = _svc._is_published_preprint_candidate
    time = _svc.time
    _validate_discovery_fallback_state(state)
    while True:
        if state["stage"] == "fallback_resume":
            index = state["deferred_fallback_index"]
            module = state["fallback_modules"][index]
            try:
                fallback_result = _call_registry_resolver(module, state["ref"])
            except _http.ProviderCooldownDeferred as exc:
                if deferred_work is not None:
                    raise
                raise ProviderDeferredWork(
                    kind="discovery_fallback", tasks=[(exc, module)], state=state,
                ) from exc
            if fallback_result is not None:
                _append_provider_attempt(state["attempts"], fallback_result)
            blocked = _is_published_preprint_candidate(
                state["ref"], fallback_result, state["attempts"],
            )
            state["stage"] = "fallback"
            state["deferred_fallback_index"] = -1
            if blocked:
                continue
            if fallback_result is not None and fallback_result.get("status") == "resolved":
                return fallback_result
            if (
                fallback_result is not None
                and fallback_result.get("status") == "unverified"
                and state["result"] is None
                and not (
                    state["primary_result"] is not None
                    and state["primary_result"].get("status") == "unresolved"
                    and state["primary_result"].get("retryable") is True
                )
            ):
                return fallback_result

        if state["stage"] == "primary":
            module = state["primary_module"]
            try:
                result = _call_registry_resolver(module, state["ref"])
            except _http.ProviderCooldownDeferred as exc:
                if deferred_work is not None:
                    raise
                raise ProviderDeferredWork(
                    kind="discovery_fallback", tasks=[(exc, module)], state=state,
                ) from exc
            if result is not None:
                _append_provider_attempt(state["attempts"], result)
            blocked_preprint = _is_published_preprint_candidate(
                state["ref"], result, state["attempts"],
            )
            if blocked_preprint:
                result = None
            state["primary_result"] = result
            state["blocked_preprint"] = blocked_preprint
            if result is not None and result.get("status") != "unresolved":
                return result
            if (
                result is not None
                and "rate_limited" not in str(result.get("reason") or "")
                and result.get("retryable") is not True
            ):
                return result
            state["stage"] = "fallback"
            state["next_fallback_index"] = 0

        while state["next_fallback_index"] < len(state["fallback_modules"]):
            index = state["next_fallback_index"]
            module = state["fallback_modules"][index]
            try:
                fallback_result = _call_registry_resolver(module, state["ref"])
            except _http.ProviderCooldownDeferred as exc:
                state["stage"] = "fallback_resume"
                state["deferred_fallback_index"] = index
                state["next_fallback_index"] = index + 1
                if deferred_work is not None:
                    raise
                raise ProviderDeferredWork(
                    kind="discovery_fallback", tasks=[(exc, module)], state=state,
                ) from exc
            if fallback_result is not None:
                _append_provider_attempt(state["attempts"], fallback_result)
            blocked = _is_published_preprint_candidate(
                state["ref"], fallback_result, state["attempts"],
            )
            if blocked:
                state["next_fallback_index"] += 1
                continue
            if fallback_result is not None and fallback_result.get("status") == "resolved":
                return fallback_result
            if (
                fallback_result is not None
                and fallback_result.get("status") == "unverified"
                and state["result"] is None
                and not (
                    state["primary_result"] is not None
                    and state["primary_result"].get("status") == "unresolved"
                    and state["primary_result"].get("retryable") is True
                )
            ):
                return fallback_result
            state["next_fallback_index"] += 1

        if state["blocked_preprint"] or state["finish_current_round"]:
            return state["primary_result"]
        if state["round_idx"] >= state["max_rounds"] - 1:
            return state["primary_result"]
        time.sleep(2.0 * (state["round_idx"] + 1))
        state["round_idx"] += 1
        state["stage"] = "primary"
        state["primary_result"] = None
        state["blocked_preprint"] = False
        state["next_fallback_index"] = 0
        state["deferred_fallback_index"] = -1
