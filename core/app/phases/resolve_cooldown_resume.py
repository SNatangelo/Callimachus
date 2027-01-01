#!/usr/bin/env python3
# core/app/phases/resolve_cooldown_resume.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""How the resolve phase resumes, or gives up, the works a provider cooldown suspended."""

from __future__ import annotations

import contextlib
import time
from importlib import import_module

from core.resolve import answer_cache, service as _resolve, transport_telemetry
from core.app.phases.resolve_cohorts import queue_if_deferred, sort_discovery, terminal
from core.app.phases.resolve_cooldown import ResolveProgress, _wait_for_deferred_provider
from core.app.phases.resolve_cooldown_state import CooldownQueue, ProviderCooldownLedger
from core.app.phases.resolve_discovery import BatchSessions, _bind_batch_sessions


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


def resume_discovery_due(
    run: str, *,
    cooldowns: ProviderCooldownLedger, deferred_discovery: CooldownQueue,
    sessions: BatchSessions,
) -> list[tuple[dict, dict]]:
    """Resume only continuations whose shared admission is due; return the ready states."""
    ready: list[tuple[dict, dict]] = []
    for provider, entry in deferred_discovery.due_heads(time.monotonic()):
        now = time.monotonic()
        ref, deferred = entry.ref, entry.work
        decision = cooldowns.decide_resume(provider, entry, now)
        if decision.reason is not None:
            try:
                with transport_telemetry.bind_run(run, ref_id=ref["id"]):
                    with contextlib.ExitStack() as stack:
                        _bind_batch_sessions(stack, **sessions.exhaust_kwargs)
                        state = _resolve.exhaust_provider_cooldown(
                            deferred, provider, reason=decision.reason,
                        )
            except _resolve._http.ProviderCooldownDeferred:
                deferred_discovery.pop_head(provider)
                continue
            deferred_discovery.pop_head(provider)
            if isinstance(state, dict) and state.get("_provider_deferred_cancelled"):
                continue
            sort_discovery(deferred_discovery, ready, ref, state)
            continue
        probe_context = cooldowns.open_probe(provider, decision)
        with transport_telemetry.bind_run(run, ref_id=ref["id"]):
            with contextlib.ExitStack() as stack:
                _bind_batch_sessions(stack, **sessions.all_kwargs)
                with probe_context as probe:
                    try:
                        state = _phase()._resume_discovery_continuation(ref, deferred, provider)
                    except _resolve._http.ProviderCooldownDeferred as next_deferred:
                        cooldowns.finish_probe(provider, probe)
                        if next_deferred is deferred and isinstance(deferred, _resolve.ProviderDeferredWork):
                            task = deferred.task(provider)
                            if task is not None:
                                deferred_discovery.retrack_head(provider, task["exc"])
                            else:
                                deferred_discovery.pop_head(provider)
                        else:
                            deferred_discovery.pop_head(provider)
                            sort_discovery(
                                deferred_discovery, ready, ref, next_deferred,
                                prior_entry=entry, prior_provider=provider,
                            )
                    else:
                        cooldowns.finish_probe(provider, probe)
                        deferred_discovery.pop_head(provider)
                        if isinstance(state, dict) and state.get("_provider_deferred_cancelled"):
                            continue
                        sort_discovery(deferred_discovery, ready, ref, state)
    return ready


def resume_deferred_work_due(
    st: dict, run: str, fetch_context, *,
    cooldowns: ProviderCooldownLedger, deferred_work: CooldownQueue,
    sessions: BatchSessions, progress: ResolveProgress,
) -> None:
    """Resume or give up the finalizations whose provider is due.

    Kept apart from the discovery resume: here a cooldown raised while giving up is
    the outcome, not the end of the entry, and a resumed work is always offered to
    the queues again.
    """
    deferred_work.prune_terminal_heads()
    answers = answer_cache.cache_for(run)
    shared_sessions = sessions
    for provider, entry in deferred_work.due_heads(time.monotonic()):
        now = time.monotonic()
        ref, deferred = entry.ref, entry.work
        sessions = (
            shared_sessions.for_live_answers()
            if answers is not None and answers.asks_live(ref["id"]) else shared_sessions
        )
        decision = cooldowns.decide_resume(provider, entry, now)
        if decision.reason is not None:
            try:
                with transport_telemetry.bind_run(run, ref_id=ref["id"]):
                    with contextlib.ExitStack() as stack:
                        _bind_batch_sessions(stack, **sessions.exhaust_kwargs)
                        outcome = _resolve.exhaust_provider_cooldown(
                            deferred, provider, reason=decision.reason,
                        )
            except _resolve._http.ProviderCooldownDeferred as next_deferred:
                # The same work while siblings stay queued, or a new deferral.
                outcome = next_deferred
            deferred_work.pop_head(provider)
            if (
                isinstance(outcome, dict)
                and outcome.get("_provider_deferred_cancelled") is True
            ):
                continue
            # Exhaustion is a completed Resolve outcome, not a
            # scheduler-only shortcut.  Send it through the same
            # persistence/materialisation path as every other
            # terminal resolution before reporting progress.  A
            # continuation deferred again goes back to the queue.
            outcome = _phase()._finalize_exhausted_continuation(
                ref, outcome, sessions.doi_authority_session,
            )
            if not terminal(outcome):
                queue_if_deferred(
                    deferred_work, ref, outcome, prior_entry=entry, prior_provider=provider,
                )
                continue
            outcome = _phase()._resolve_reference_pipeline(
                st, run, ref, fetch_context,
                **sessions.all_kwargs,
                resolution=outcome,
                freshly_resolved=True,
            )
            if (
                answers is not None and answers.asks_live(ref["id"])
                and not terminal(outcome)
            ):
                # Asking again without saved answers, which happens once, met a cooldown.
                queue_if_deferred(
                    deferred_work, ref, outcome, prior_entry=entry, prior_provider=provider,
                )
                continue
            progress.advance()
            continue
        if isinstance(deferred, _resolve.ProviderDeferredWork):
            deferred._resume_provider = provider
        probe_context = cooldowns.open_probe(provider, decision)
        with probe_context as probe:
            outcome = _phase()._resolve_reference_pipeline(
                st, run, ref, fetch_context,
                **sessions.all_kwargs,
                semantic_scholar_deferred=deferred,
            )
        cooldowns.finish_probe(provider, probe)
        if isinstance(outcome, dict) and outcome.get("_provider_deferred_cancelled"):
            deferred_work.pop_head(provider)
            continue
        next_deferred = outcome.get("_semantic_scholar_deferred") if isinstance(outcome, dict) else None
        task = (
            deferred.task(provider)
            if next_deferred is deferred and isinstance(deferred, _resolve.ProviderDeferredWork)
            else None
        )
        if task is not None:
            deferred_work.retrack_head(provider, task["exc"])
        else:
            deferred_work.pop_head(provider)
        # The same work may now also wait on a provider it had no task
        # for (identifier repair queues its validation): queue it there.
        queue_if_deferred(
            deferred_work, ref, outcome, prior_entry=entry, prior_provider=provider,
        )
        if terminal(outcome):
            progress.advance()


def drain_deferred_work(
    st: dict, run: str, fetch_context, *,
    cooldowns: ProviderCooldownLedger, deferred_work: CooldownQueue,
    sessions: BatchSessions, progress: ResolveProgress,
) -> None:
    """Preserve the old terminal drain when no batch cohort exists."""
    while deferred_work:
        deferred_work.prune_terminal_heads()
        if not deferred_work:
            return
        now = time.monotonic()
        provider, head = min(
            deferred_work.heads(),
            key=lambda item: cooldowns.wake_at(item[0], item[1], now),
        )
        wait = max(0.0, cooldowns.wake_at(provider, head, now) - now)
        if wait:
            _wait_for_deferred_provider(
                wait,
                head.ref,
                pending=deferred_work.pending,
                stage="finalization",
                provider=provider,
            )
        resume_deferred_work_due(
            st, run, fetch_context,
            cooldowns=cooldowns, deferred_work=deferred_work,
            sessions=sessions, progress=progress,
        )
