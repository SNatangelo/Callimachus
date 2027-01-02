#!/usr/bin/env python3
# core/app/phases/resolve_cooldown_state.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What the resolve phase remembers about providers in cooldown while it runs."""

from __future__ import annotations

import contextlib
import time
from typing import NamedTuple

from core.resolve import service as _resolve


# HTTP 429 answers after which a provider is given up, and the retries they allow in
# words.  Semantic Scholar refuses often and at random, and its pauses are short.
_REFUSALS_BEFORE_GIVING_UP = {"semantic_scholar": (8, "seven")}
_DEFAULT_REFUSALS = (3, "two")


class CooldownEntry(NamedTuple):
    """One deferred work waiting for one provider."""

    due_at: float
    order: int
    ref: dict
    work: object
    deadline: float
    is_recovery: bool


class ResumeDecision(NamedTuple):
    """Give up for ``reason``, or resume; ``probe_module`` makes that a recovery probe."""

    reason: str | None
    probe_module: object | None


def deferred_entries(deferred) -> tuple:
    """The (provider, cooldown) pairs one deferral waits on."""
    if isinstance(deferred, _resolve.ProviderDeferredWork):
        return tuple((provider, task["exc"]) for provider, task in deferred.tasks.items())
    return ((deferred.provider, deferred),)


def _recovery_probe_module(deferred, provider):
    if isinstance(deferred, _resolve.ProviderDeferredWork):
        task = deferred.task(provider)
        return task.get("module") if isinstance(task, dict) else None
    continuation = getattr(deferred, "continuation", None)
    return continuation.get("module") if isinstance(continuation, dict) else None


class ProviderCooldownLedger:
    """The cooldown window, the HTTP 429 count and the recovery probe of each provider.

    Process-local only: a restart starts a new Resolve attempt.  The provider
    endpoint, not a reference, owns its cooldown episode: a late reference
    inherits the initial deadline and cannot extend it.
    """

    def __init__(self):
        self._first_suspended_at: dict[str, float] = {}
        self._physical_429s: dict[str, int] = {}
        self._physical_429_tokens: dict[str, set[object]] = {}
        self._recovery_window_started_at: dict[str, float] = {}
        self._recovery_probe_used: set[str] = set()
        self._recovery_probe_failed: set[str] = set()

    def _record_physical_429s(self, provider, exc) -> None:
        physical = getattr(exc, "physical_429_count", 0)
        tokens = getattr(exc, "physical_429_tokens", ())
        if isinstance(tokens, tuple) and tokens:
            seen = self._physical_429_tokens.setdefault(provider, set())
            physical = sum(token not in seen for token in tokens)
            seen.update(tokens)
        if isinstance(physical, int) and not isinstance(physical, bool) and physical > 0:
            self._physical_429s[provider] = self._physical_429s.get(provider, 0) + physical

    def _refused_too_often(self, provider) -> bool:
        limit, _ = _REFUSALS_BEFORE_GIVING_UP.get(provider, _DEFAULT_REFUSALS)
        return self._physical_429s.get(provider, 0) >= limit

    def track(self, provider, exc, inherited: CooldownEntry | None = None) -> tuple:
        """Record a cooldown: when to resume, the deadline, and if it is a recovery window."""
        now = time.monotonic()
        if inherited is None:
            first = self._first_suspended_at.setdefault(provider, now)
            deadline = first + 600.0
            if now >= deadline and provider not in self._recovery_probe_used:
                recovery_started = self._recovery_window_started_at.setdefault(provider, now)
                is_recovery = True
                deadline = recovery_started + 600.0
            else:
                is_recovery = False
        else:
            deadline, is_recovery = inherited.deadline, inherited.is_recovery
        self._record_physical_429s(provider, exc)
        if provider in self._recovery_probe_failed:
            return now, deadline, is_recovery
        if self._refused_too_often(provider):
            if not is_recovery or provider in self._recovery_probe_used:
                return now, deadline, is_recovery
        return min(exc.not_before, deadline), deadline, is_recovery

    def exhaustion_reason(self, provider, now, entry: CooldownEntry) -> str | None:
        if provider in self._recovery_probe_failed:
            return "rate_limit_exhausted: provider recovery probe did not receive HTTP 2xx"
        if self._refused_too_often(provider) and (
            not entry.is_recovery or provider in self._recovery_probe_used
        ):
            _, retries = _REFUSALS_BEFORE_GIVING_UP.get(provider, _DEFAULT_REFUSALS)
            return (
                f"rate_limit_exhausted: provider returned more than {retries} retry "
                "HTTP 429 responses"
            )
        if now >= entry.deadline:
            if not entry.is_recovery:
                return "rate_limit_exhausted: Resolve cooldown exceeded 600 seconds"
            return "rate_limit_exhausted: provider recovery window exceeded 600 seconds"
        return None

    def wake_at(self, provider, head: CooldownEntry, now) -> float:
        """When the first work of a provider can run, within its shared window."""
        if self.exhaustion_reason(provider, now, head) is not None:
            return now
        return head.due_at

    def _probe_due(self, provider, is_recovery) -> bool:
        return (
            is_recovery
            and provider not in self._recovery_probe_used
            and provider not in self._recovery_probe_failed
        )

    def decide_resume(self, provider, entry: CooldownEntry, now) -> ResumeDecision:
        reason = self.exhaustion_reason(provider, now, entry)
        if reason is not None or not self._probe_due(provider, entry.is_recovery):
            return ResumeDecision(reason, None)
        probe_module = _recovery_probe_module(entry.work, provider)
        if probe_module is None:
            self._recovery_probe_used.add(provider)
            self._recovery_probe_failed.add(provider)
            reason = "rate_limit_exhausted: recovery probe has no provider continuation"
        return ResumeDecision(reason, probe_module)

    def open_probe(self, provider, decision: ResumeDecision):
        """The context to resume in, not entered yet; opening a probe spends it."""
        if decision.probe_module is None:
            return contextlib.nullcontext(None)
        probe_context = _resolve._http.provider_recovery_probe(decision.probe_module)
        self._recovery_probe_used.add(provider)
        return probe_context

    def finish_probe(self, provider, probe) -> None:
        if probe is None:
            return
        if not probe.completed_2xx:
            self._recovery_probe_failed.add(provider)
            return
        self._first_suspended_at.pop(provider, None)
        self._physical_429s.pop(provider, None)
        self._physical_429_tokens.pop(provider, None)


class CooldownQueue:
    """The deferred works of one stage: an independent FIFO for each provider.

    One provider's cooldown must never make another provider's work ineligible.
    A provider leaves when its FIFO empties and comes back last: that order breaks
    the ties between works due at the same moment.
    """

    def __init__(self, ledger: ProviderCooldownLedger):
        self._ledger = ledger
        self._queues: dict[str, list[CooldownEntry]] = {}
        self._order = 0

    def __bool__(self) -> bool:
        return bool(self._queues)

    @property
    def pending(self) -> int:
        return sum(len(queue) for queue in self._queues.values())

    def heads(self) -> list[tuple[str, CooldownEntry]]:
        return [(provider, queue[0]) for provider, queue in self._queues.items()]

    def due_heads(self, now) -> list[tuple[str, CooldownEntry]]:
        """The first work of every provider that can run now, collected once."""
        return [
            (provider, head) for provider, head in self.heads()
            if self._ledger.wake_at(provider, head, now) <= now
        ]

    def holds(self, provider, work) -> bool:
        return any(entry.work is work for entry in self._queues.get(provider, ()))

    def add(self, provider, exc, ref, work, *, prior_entry=None, prior_provider=None) -> None:
        """Queue a work; deferred again by the same provider, it keeps its window."""
        inherited = (
            prior_entry
            if (
                prior_entry is not None
                and provider == prior_provider
                and ref["id"] == prior_entry.ref["id"]
            )
            else None
        )
        due_at, deadline, is_recovery = self._ledger.track(provider, exc, inherited)
        self._queues.setdefault(provider, []).append(
            CooldownEntry(due_at, self._order, ref, work, deadline, is_recovery)
        )
        self._order += 1

    def pop_head(self, provider) -> None:
        self._queues[provider].pop(0)
        if not self._queues[provider]:
            self._queues.pop(provider, None)

    def retrack_head(self, provider, exc) -> None:
        """The first work waits again for the same provider: keep its place and window."""
        head = self._queues[provider][0]
        due_at, deadline, is_recovery = self._ledger.track(provider, exc, head)
        self._queues[provider][0] = head._replace(
            due_at=due_at, deadline=deadline, is_recovery=is_recovery,
        )

    def prune_terminal_heads(self) -> None:
        """Drop the works a sibling provider finished, so that none delays the next wake-up."""
        for provider, queue in list(self._queues.items()):
            while queue:
                work = queue[0].work
                if not isinstance(work, _resolve.ProviderDeferredWork):
                    break
                if not work.terminal and work.task(provider) is not None:
                    break
                queue.pop(0)
            if not queue:
                self._queues.pop(provider, None)
