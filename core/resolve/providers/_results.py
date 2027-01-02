# core/resolve/providers/_results.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed provider results and their failure diagnostics.

Split from the provider registry (``core.resolve.providers``), which
re-exports every name defined here."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import re

try:
    from .. import http as resolve_http
except ImportError:  # pragma: no cover - direct execution fallback
    from resolve import http as resolve_http


@dataclass(frozen=True)
class ProviderResult:
    """Normalized provider outcome used at registry boundaries.

    Fetch provider functions return a list of candidate dictionaries. Providers
    that need to report an operational failure may return this object (or its
    dictionary form). ``items`` deliberately stays
    separate from diagnostics so an empty successful search cannot be mistaken for
    an unavailable provider.
    """

    items: list[dict]
    status: str = "ok"
    error_type: str | None = None
    error_reason: str | None = None
    retryable: bool | None = None
    http_status: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _http_status_from_exception(exc: BaseException) -> int | None:
    status = getattr(exc, "code", None)
    return status if isinstance(status, int) else None


def _diagnostics_from_exception(exc: BaseException) -> dict:
    return {
        "error_type": resolve_http.error_category(exc),
        "error_reason": resolve_http.error_reason(exc),
        "retryable": resolve_http.is_retryable(exc),
        "http_status": _http_status_from_exception(exc),
    }


def _diagnostics_from_result(result: Mapping[str, object]) -> dict:
    """Fill diagnostics for provider-reported failures that caught their own error."""
    out = {
        key: result.get(key)
        for key in ("error_type", "error_reason", "retryable", "http_status")
        if result.get(key) is not None
    }
    reason = str(result.get("reason") or "")
    match = re.search(r"\bHTTP\s+(\d{3})\b", reason, re.I)
    if match:
        status = int(match.group(1))
        out.setdefault("http_status", status)
        if status in (401, 403):
            category, retryable = "auth", False
        elif status == 429:
            category, retryable = "rate_limit", True
        elif 500 <= status <= 599:
            category, retryable = "transient_server", status in resolve_http.RETRYABLE_SERVER_CODES
        else:
            category, retryable = "http_error", False
        out.setdefault("error_type", category)
        out.setdefault("error_reason", f"{category} (HTTP {status})")
        out.setdefault("retryable", retryable)
    elif str(result.get("status") or "") == "unresolved" and reason.lower().startswith("network:"):
        out.setdefault("error_type", "network")
        out.setdefault("error_reason", reason)
        out.setdefault("retryable", True)
    return out


def normalize_provider_result(value: object) -> ProviderResult:
    """Normalize the current fetch-provider list or structured result."""
    if isinstance(value, ProviderResult):
        return value
    if isinstance(value, Mapping) and "items" in value:
        raw_items = value.get("items")
        items = list(raw_items) if isinstance(raw_items, (list, tuple)) else []
        return ProviderResult(
            items=[item for item in items if isinstance(item, dict)],
            status=str(value.get("status") or "ok"),
            error_type=value.get("error_type") if isinstance(value.get("error_type"), str) else None,
            error_reason=value.get("error_reason") if isinstance(value.get("error_reason"), str) else None,
            retryable=value.get("retryable") if isinstance(value.get("retryable"), bool) else None,
            http_status=value.get("http_status") if isinstance(value.get("http_status"), int) else None,
        )
    if isinstance(value, (list, tuple)):
        return ProviderResult(items=[item for item in value if isinstance(item, dict)])
    return ProviderResult(
        items=[], status="error", error_type="invalid_provider_result",
        error_reason=f"expected a list or ProviderResult, got {type(value).__name__}", retryable=False,
    )


def _with_scoped_failure(result: ProviderResult, scope: Mapping[str, object]) -> ProviderResult:
    exc = scope.get("exception")
    if not isinstance(exc, BaseException):
        return result
    diagnostics = _diagnostics_from_exception(exc)
    return ProviderResult(
        items=result.items,
        status=result.status if result.status not in {"ok", "skipped"} else (
            "partial" if result.items else "error"
        ),
        error_type=result.error_type or diagnostics["error_type"],
        error_reason=result.error_reason or diagnostics["error_reason"],
        retryable=result.retryable if result.retryable is not None else diagnostics["retryable"],
        http_status=result.http_status if result.http_status is not None else diagnostics["http_status"],
    )


def _provider_label(mod) -> str:
    return str(getattr(mod, "NAME", getattr(mod, "__name__", "provider")))
