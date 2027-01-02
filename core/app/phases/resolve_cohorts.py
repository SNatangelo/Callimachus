#!/usr/bin/env python3
# core/app/phases/resolve_cohorts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Discovery and finalization of whole groups of references in the resolve phase."""

from __future__ import annotations

import concurrent.futures
from importlib import import_module

from core.resolve import service as _resolve
from core.app.phases.resolve_cooldown import ResolveProgress
from core.app.phases.resolve_cooldown_state import CooldownQueue, deferred_entries
from core.app.phases.resolve_discovery import BatchSessions, _validate_discovery_state


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


def sort_discovery(
    deferred_discovery: CooldownQueue, ready: list, ref: dict, state,
    *, prior_entry=None, prior_provider=None,
) -> None:
    """Queue a deferred discovery with its providers, or add a finished one to ``ready``."""
    if isinstance(state, _resolve._http.ProviderCooldownDeferred):
        for provider, exc in deferred_entries(state):
            deferred_discovery.add(
                provider, exc, ref, state,
                prior_entry=prior_entry, prior_provider=prior_provider,
            )
    else:
        ready.append((ref, state))


def queue_if_deferred(
    deferred_work: CooldownQueue, ref: dict, outcome,
    *, prior_entry=None, prior_provider=None,
) -> None:
    """Queue a finalization that a provider cooldown suspended."""
    deferred = outcome.get("_semantic_scholar_deferred") if isinstance(outcome, dict) else None
    if deferred is None:
        return
    if not isinstance(deferred, _resolve._http.ProviderCooldownDeferred):
        return
    for provider, exc in deferred_entries(deferred):
        if deferred_work.holds(provider, deferred):
            continue  # a sibling task of this same work is already queued
        deferred_work.add(
            provider, exc, ref, deferred,
            prior_entry=prior_entry, prior_provider=prior_provider,
        )


def terminal(outcome) -> bool:
    return not (isinstance(outcome, dict) and isinstance(
        outcome.get("_semantic_scholar_deferred"), _resolve._http.ProviderCooldownDeferred,
    ))


def discover_batch(
    run: str, refs: list[dict], *,
    sessions: BatchSessions, worker_count: int, deferred_discovery: CooldownQueue,
) -> list[tuple[dict, dict]]:
    """Discover one ordered, bounded cohort; return the states that are ready."""
    ready: list[tuple[dict, dict]] = []
    if worker_count <= 1 or len(refs) <= 1:
        for ref in refs:
            try:
                state = _phase()._discover_reference(run, ref, **sessions.all_kwargs)
            except _resolve._http.ProviderCooldownDeferred as deferred:
                state = deferred
            sort_discovery(deferred_discovery, ready, ref, state)
        return ready
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=min(worker_count, len(refs))
    ) as pool:
        futures = {
            pool.submit(
                _phase()._discover_reference, run, ref, **sessions.all_kwargs,
            ): ref for ref in refs
        }
        for future, ref in futures.items():
            try:
                state = future.result()
            except _resolve._http.ProviderCooldownDeferred as deferred:
                state = deferred
            sort_discovery(deferred_discovery, ready, ref, state)
    return ready


def finalize_work_items(
    st: dict, run: str, fetch_context, work_items: list[tuple[dict, dict | None]], *,
    sessions: BatchSessions, worker_count: int, library_resolutions: dict[str, dict],
    deferred_work: CooldownQueue, progress: ResolveProgress,
) -> None:
    """Finalize a ready cohort without waiting on discovery cooldowns."""
    if worker_count <= 1 or len(work_items) <= 1:
        for ref, discovery_state in work_items:
            outcome = _phase()._resolve_reference_pipeline(
                st, run, ref, fetch_context,
                **sessions.all_kwargs,
                discovery_state=(
                    discovery_state
                    if ref["id"] not in library_resolutions else None
                ),
                resolution=library_resolutions.get(ref["id"]),
                resolution_from_library=ref["id"] in library_resolutions,
            )
            queue_if_deferred(deferred_work, ref, outcome)
            if terminal(outcome):
                progress.advance()
        return
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=min(worker_count, len(work_items))
    ) as pool:
        positions_by_future = {
            pool.submit(
                _phase()._resolve_reference_pipeline, st, run, ref, fetch_context,
                **sessions.all_kwargs,
                discovery_state=(
                    discovery_state
                    if ref["id"] not in library_resolutions else None
                ),
                resolution=library_resolutions.get(ref["id"]),
                resolution_from_library=ref["id"] in library_resolutions,
            ): (index, ref)
            for index, (ref, discovery_state) in enumerate(work_items)
        }
        outcomes = [None] * len(work_items)
        for future in concurrent.futures.as_completed(positions_by_future):
            index, _ref = positions_by_future[future]
            outcome = future.result()
            outcomes[index] = outcome
            if terminal(outcome):
                progress.advance()
        # Provider queues are deterministic corpus-order FIFOs even
        # though independent finalization work completes concurrently.
        for (ref, _discovery_state), outcome in zip(work_items, outcomes):
            queue_if_deferred(deferred_work, ref, outcome)


def finalize_discovery_cohort(
    st: dict, run: str, fetch_context, cohort: list[tuple[dict, dict]], *,
    persist: bool, snapshots: dict[str, dict],
    sessions: BatchSessions, worker_count: int, library_resolutions: dict[str, dict],
    deferred_work: CooldownQueue, progress: ResolveProgress,
) -> None:
    """Checkpoint, enrich and finalize one complete ready cohort."""
    if not cohort:
        return
    if persist:
        # Only completed workers enter this append-only boundary.  A
        # deferred admission has not produced a state yet.
        _phase()._persist_discovery_wave(st, run, cohort)
        snapshots.update({ref["id"]: state for ref, state in cohort})
    enrichment_refs = [
        _resolve._effective_enrichment_ref(ref, state["result"])
        for ref, state in cohort
        if _validate_discovery_state(state, ref_id=ref["id"]) == "discovered"
    ]
    _phase()._prime_phase_batch_sessions(
        run, enrichment_refs, **sessions.prime_kwargs, prime_pmc_idconv=True,
    )
    finalize_work_items(
        st, run, fetch_context, cohort,
        sessions=sessions, worker_count=worker_count,
        library_resolutions=library_resolutions,
        deferred_work=deferred_work, progress=progress,
    )
