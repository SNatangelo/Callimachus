# core/gui/cli_status.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded, provider-keyed native CLI inspection for the Jury chooser."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
import threading
import time
from typing import Any

from .cli_presence import reports_missing
from .cli_setup import codex_setup_diagnostic

_STATUS_CACHE_TTL_SECONDS = 60.0
_UNCACHED_STATES = frozenset({"cancelled", "error", "network_error"})


@dataclass(frozen=True)
class _Request:
    provider: str
    snapshot: tuple[Any, ...]
    model: str
    updates: dict[str, str]
    generation: int


class CliStatusQueue:
    """Run at most one inspection at a time, coalescing pending work by provider."""

    def __init__(self, QtCore, parent, factory: Callable[..., Any], completed: Callable[[dict], None]):
        self._factory = factory
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="callimachus-cli-status",
        )
        self._pending: dict[str, _Request] = {}
        self._running: _Request | None = None
        self._running_future: Future | None = None
        self._sessions: set[Any] = set()
        self._cache: dict[str, tuple[tuple[Any, ...], dict[str, Any], int, float]] = {}
        self._generations: dict[str, int] = {}
        self._active_provider = ""
        self._closed = False

        class Signals(QtCore.QObject):
            result = QtCore.Signal(object)

            @QtCore.Slot(object)
            def deliver(signals, payload):
                completed(payload)

        self._signals = Signals(parent)
        self._signals.result.connect(self._signals.deliver)

    def activate(self, provider: str) -> None:
        with self._lock:
            self._active_provider = provider
            self._start_next_locked()

    def cached(self, provider: str, snapshot: tuple[Any, ...]) -> dict[str, Any] | None:
        with self._lock:
            item = self._cache.get(provider)
            if (
                item is None or item[0] != snapshot
                or time.monotonic() - item[3] > _STATUS_CACHE_TTL_SECONDS
            ):
                return None
            return dict(item[1])

    def is_current(self, provider: str, generation: int) -> bool:
        with self._lock:
            return not self._closed and self._generations.get(provider, 0) == generation

    def invalidate(self, provider: str) -> None:
        """Forget one provider's status without interrupting work already running."""
        with self._lock:
            self._generations[provider] = self._generations.get(provider, 0) + 1
            self._cache.pop(provider, None)
            # Pending work has not started, so it is safe to discard when an
            # explicit install/login action invalidates the observed status.
            self._pending.pop(provider, None)

    def forget_contrary(self, provider: str, *, missing: bool) -> None:
        """Drop a remembered answer that a newer presence answer contradicts."""
        with self._lock:
            item = self._cache.get(provider)
            if item is not None and reports_missing(item[1]) != missing:
                self._cache.pop(provider)

    def remember(
        self, provider: str, snapshot: tuple[Any, ...], result: Mapping[str, Any],
    ) -> None:
        """Store a trusted result supplied by that provider's setup session."""
        safe = self._safe_result(provider, result)
        with self._lock:
            generation = self._generations.get(provider, 0) + 1
            self._generations[provider] = generation
            self._cache[provider] = (snapshot, safe, generation, time.monotonic())
            self._pending.pop(provider, None)

    def request(
        self, provider: str, snapshot: tuple[Any, ...], *, model: str = "",
        updates: Mapping[str, str] | None = None,
    ) -> bool:
        with self._lock:
            if self._closed:
                return False
            generation = self._generations.get(provider, 0)
            current = self._running
            if (
                current is not None and current.provider == provider
                and current.snapshot == snapshot and current.generation == generation
            ):
                return False
            pending = self._pending.get(provider)
            if (
                pending is not None and pending.snapshot == snapshot
                and pending.generation == generation
            ):
                return False
            self._pending[provider] = _Request(
                provider=provider,
                snapshot=snapshot,
                model=str(model or ""),
                updates={str(key): str(value) for key, value in (updates or {}).items()},
                generation=generation,
            )
            self._start_next_locked()
            return True

    def shutdown(self) -> None:
        """Cancel only this queue's owned process on application shutdown."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._pending.clear()
            sessions = tuple(self._sessions)
            future = self._running_future
        if future is not None:
            future.cancel()
        for session in sessions:
            try:
                session.cancel()
            except Exception:
                pass
        self._executor.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def _safe_result(provider: str, value: Mapping[str, Any]) -> dict[str, Any]:
        state = str(value.get("state") or "error")
        if state not in {
            "missing", "login_required", "authenticated", "account_unverified",
            "update_required",
            "account_route_blocked", "unsupported", "error", "network_error",
            "quota_exhausted", "rate_limited", "model_unavailable", "account_denied",
            "verified", "model_required",
        }:
            state = "error"
        result: dict[str, Any] = {"provider": provider, "state": state}
        for key in ("installed", "authenticated"):
            if type(value.get(key)) is bool:
                result[key] = value[key]
        models = value.get("models")
        if isinstance(models, list):
            result["models"] = list(dict.fromkeys(
                item for item in models if isinstance(item, str) and item.strip()
            ))
        message_key = value.get("message_key")
        if isinstance(message_key, str) and message_key.replace("_", "").isalnum():
            result["message_key"] = message_key
        if provider == "codex_cli":
            result.update(codex_setup_diagnostic(value))
        return result

    def _inspect(self, request: _Request) -> dict[str, Any]:
        session = None
        try:
            session = self._factory(
                request.provider, request.model, dict(request.updates),
            )
            with self._lock:
                if self._closed:
                    try:
                        session.cancel()
                    except Exception:
                        pass
                    return {"state": "cancelled"}
                self._sessions.add(session)
            value = session.perform("inspect")
            if isinstance(value, Mapping) and value.get("state") == "cancelled":
                return {"provider": request.provider, "state": "cancelled"}
            return self._safe_result(request.provider, value if isinstance(value, Mapping) else {})
        except Exception:
            return {"provider": request.provider, "state": "error", "message_key": "cli_setup_error"}
        finally:
            if session is not None:
                with self._lock:
                    self._sessions.discard(session)

    def _start_next_locked(self) -> None:
        if self._closed or self._running is not None or not self._pending:
            return
        provider = (
            self._active_provider if self._active_provider in self._pending
            else next(iter(self._pending))
        )
        request = self._pending.pop(provider)
        self._running = request
        future = self._executor.submit(self._inspect, request)
        self._running_future = future
        future.add_done_callback(lambda completed, current=request: self._finished(current, completed))

    def _finished(self, request: _Request, future: Future) -> None:
        try:
            result = future.result()
        except Exception:
            result = {"provider": request.provider, "state": "error", "message_key": "cli_setup_error"}
        # A cancelled inspection produced no evidence: it is neither cached nor
        # reported as an error, so the next request is not answered from it.
        cancelled = isinstance(result, Mapping) and result.get("state") == "cancelled"
        if cancelled:
            result = {"provider": request.provider, "state": "cancelled"}
        else:
            result = self._safe_result(request.provider, result if isinstance(result, Mapping) else {})
        # Failed inspections are transient, so a retry must run immediately.
        cacheable = result["state"] not in _UNCACHED_STATES
        envelope = {
            "provider": request.provider,
            "snapshot": request.snapshot,
            "generation": request.generation,
            "result": result,
        }
        with self._lock:
            if self._running is request:
                self._running = None
                self._running_future = None
            if (
                cacheable and not self._closed
                and self._generations.get(request.provider, 0) == request.generation
            ):
                self._cache[request.provider] = (
                    request.snapshot, result, request.generation, time.monotonic(),
                )
            self._start_next_locked()
            closed = self._closed
        if not closed:
            try:
                self._signals.result.emit(envelope)
            except RuntimeError:
                pass
