# core/resolve/providers/_credentials.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Provider credential descriptors and the explicit credential scope.

Split from the provider registry (``core.resolve.providers``), which
re-exports every name defined here."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import nullcontext
import os
import re


def credential_descriptors(module: object, channel: str | None = None) -> tuple[dict, ...]:
    """Return validated, value-free credentials declared by one provider."""
    if channel is not None and channel not in {"resolve", "fetch", "search"}:
        raise ValueError("invalid provider credential channel")
    raw = getattr(module, "CREDENTIAL_SPECS", ())
    if not isinstance(raw, tuple):
        raise ValueError("provider credential descriptors must be a tuple")
    out = []
    for item in raw:
        if not isinstance(item, Mapping) or set(item) != {
            "provider", "env_name", "channels", "label",
        }:
            raise ValueError("provider credential descriptor must be a mapping")
        provider = str(item.get("provider") or "").strip()
        env_name = str(item.get("env_name") or "").strip()
        channels = item.get("channels")
        label = str(item.get("label") or "").strip()
        if (not provider or not env_name or not label or "\r" in provider + env_name + label
                or "\n" in provider + env_name + label or not isinstance(channels, tuple)
                or not channels or len(set(channels)) != len(channels)
                or re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", provider) is None
                or re.fullmatch(r"[A-Z][A-Z0-9_]*", env_name) is None
                or any(value not in {"resolve", "fetch", "search"} for value in channels)):
            raise ValueError("invalid provider credential descriptor")
        if channel is not None and channel not in channels:
            continue
        out.append({"provider": provider, "env_name": env_name,
                    "channels": tuple(str(v) for v in channels),
                    "label": label})
    if len({(item["provider"], item["env_name"]) for item in out}) != len(out):
        raise ValueError("duplicate provider credential descriptor")
    return tuple(out)


def _credential_for_resolver(module: object) -> tuple[str, str] | None:
    """Return an explicit provider credential only when it is configured.

    The provider registry is the invocation boundary: these modules insert the
    corresponding key in their resolver request.  No hostname/header heuristic
    is used here.
    """
    for descriptor in credential_descriptors(module, "resolve"):
        binding = (descriptor["provider"], descriptor["env_name"])
        if (os.environ.get(binding[1]) or "").strip():
            return binding
    return None


def credential_scope_for_resolver(module: object):
    """Return the explicit credential scope for a resolver invocation.

    Resolver callers which are not routed through :func:`call_resolver` (the
    enrichment and batch accelerators) use this same boundary.  Entering the
    scope alone records nothing; an observation still requires a physical
    Resolve transport attempt.
    """
    binding = _credential_for_resolver(module)
    if binding is None:
        return nullcontext()
    from core.resolve import transport_telemetry

    return transport_telemetry.credential_scope(
        provider=binding[0], env_name=binding[1]
    )


def _credential_for_fetch_provider(
    module: object, environ: Mapping[str, str] | None,
) -> tuple[str, str] | None:
    env = os.environ if environ is None else environ
    for descriptor in credential_descriptors(module, "fetch"):
        binding = (descriptor["provider"], descriptor["env_name"])
        if str(env.get(binding[1]) or "").strip():
            return binding
    return None
