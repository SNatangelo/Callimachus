#!/usr/bin/env python3
# core/app/phases/resolve_scheduler.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The resolve phase entry point and its provider-cooldown scheduler."""

from __future__ import annotations

import contextlib
import os
import time
from functools import partial
from importlib import import_module

from core.fetch import service as _fetch
from core.app.runtime.repository import _load_resolve_map, _now
from core.resolve import service as _resolve, sources as _resolve_sources
from core.app.phases.resolve_cohorts import (
    discover_batch, finalize_discovery_cohort, finalize_work_items, queue_if_deferred, terminal,
)
from core.app.phases.resolve_cooldown import ResolveProgress, _wait_for_deferred_provider
from core.app.phases.resolve_cooldown_resume import (
    drain_deferred_work, resume_deferred_work_due, resume_discovery_due,
)
from core.app.phases.resolve_cooldown_state import CooldownQueue, ProviderCooldownLedger
from core.app.phases.resolve_discovery import open_batch_sessions
from core.app.phases.resolve_manuscript import _record_cached_neurips_editions
from core.app.phases.resolve_resume import resolve_resume_plan, run_owed_repair


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


def phase_resolve(st):
    _phase()._progress("resolving references (DOI, PubMed, ISBN lookup)")
    phase_started_at = _now()
    run = st["run_dir"]
    _resolve_sources.reconcile_materialized_texts(run)
    parse = _phase()._load_parse_payload(run)
    refs_list = parse.get("references", [])
    if "debug_mode" not in st:
        repo = _phase()._repo_open(run)
        if repo is not None:
            try:
                st["debug_mode"] = bool(repo.get_run_setting("debug_mode", False))
                st["debug_labels"] = repo.get_run_setting("debug_labels", []) or []
            finally:
                repo.close()
    _resolve.set_contact(st.get("mailto") or os.environ.get("CITATION_VERIFIER_MAILTO"))
    _phase()._resolve_manuscript_title(run)
    # Back-references ("Id. at 96.", "X, supra note 10, at 331.") are not
    # standalone sources -- they inherit their antecedent's resolution
    # (Phase 2). Partition so antecedents resolve first; the map already
    # flattens chains to a real note, so a single serial pass over xref_refs
    # after all real_refs are done is enough to guarantee ordering.
    xmap = _phase().cross_reference_map(refs_list)
    # A stored Resolve result is durable: a later invocation neither resolves
    # it again nor replaces it with a Library copy.  It only retries transient
    # resolver failures and runs a repair an interruption cut off.
    parsed_ref_ids = {ref["id"] for ref in refs_list}
    stored_results = _load_resolve_map(run)
    plan = resolve_resume_plan(
        st, run, stored_results, xmap,
        retry_only=bool(st.get("_resolve_transient_retry_only")),
    )
    if parsed_ref_ids and parsed_ref_ids.issubset(plan.finished):
        st["_fetch_run_context"] = _fetch.new_fetch_run_context()
        return "fetch"
    total = len(refs_list)
    # A note pointing at one of the manuscript's own sections ("See supra Section
    # II.B.3.a.") names no work at all.  Resolving it means searching the web for a
    # string that cannot exist: the lookup always fails, the note is left looking
    # like a source that went missing, and the request still counts against the
    # rate limits the real references depend on -- sixteen such notes in one
    # law-review paper, whose removal took its OpenAlex 429s from 155 to 10.
    pointer_ids = _phase().manuscript_pointer_ids(refs_list)
    num_by_id = {r["id"]: r.get("ref_number") for r in refs_list}
    work_refs = [
        r for r in refs_list
        if r["id"] not in plan.finished and r["id"] not in plan.repair
    ]
    repair_refs = [r for r in refs_list if r["id"] in plan.repair]
    real_refs = [r for r in work_refs
                 if r["id"] not in xmap and r["id"] not in pointer_ids]
    asks_again = st.get("_resolve_recheck_refs") or st.get("ignore_saved_answers")
    library_resolutions = _phase()._library_resolutions_for_refs(run, [] if asks_again else real_refs)
    external_refs = [ref for ref in real_refs if ref["id"] not in library_resolutions]
    xref_refs = [r for r in work_refs if r["id"] in xmap]
    fetch_context = _fetch.new_fetch_run_context()
    session_stack = contextlib.ExitStack()
    try:
        sessions = open_batch_sessions(session_stack, fetch_context)
        _phase()._prime_phase_batch_sessions(run, external_refs, **sessions.prime_kwargs)
        snapshots = _phase()._load_discovery_snapshots(run) if external_refs else {}
        final_ids = (
            _phase()._final_resolve_ids(run)
            if external_refs and sessions.active else set()
        )
        discovery_refs = [
            ref for ref in external_refs
            if ref["id"] not in snapshots and ref["id"] not in final_ids
        ] if sessions.active else []
        cooldowns = ProviderCooldownLedger()
        deferred_discovery = CooldownQueue(cooldowns)

        worker_count = _phase()._resolve_worker_count(st, total=total)
        # The count spans every reference in the list, not only the ones looked up. A
        # manuscript pointer is recorded outright and a cross-reference inherits its
        # antecedent's result, but both are references this phase owes the
        # bibliography -- counting only real_refs left the phase reporting "386/418"
        # and looking as though it had stopped short of the list.
        progress = ResolveProgress(total, done=len(refs_list) - len(work_refs))
        for ref in (r for r in work_refs if r["id"] in pointer_ids):
            _phase()._record_manuscript_pointer(st, run, ref)
            progress.advance()
        deferred_work = CooldownQueue(cooldowns)

        discover = partial(
            discover_batch, run, sessions=sessions, worker_count=worker_count,
            deferred_discovery=deferred_discovery,
        )
        finalize_items = partial(
            finalize_work_items, st, run, fetch_context,
            sessions=sessions, worker_count=worker_count,
            library_resolutions=library_resolutions,
            deferred_work=deferred_work, progress=progress,
        )
        finalize_cohort = partial(
            finalize_discovery_cohort, st, run, fetch_context,
            snapshots=snapshots, sessions=sessions, worker_count=worker_count,
            library_resolutions=library_resolutions,
            deferred_work=deferred_work, progress=progress,
        )
        if sessions.active:
            saved_snapshot_ids = set(snapshots)
            first_batch = discovery_refs[:_phase()._DISCOVERY_CHECKPOINT_CHUNK_SIZE]
            finalize_cohort(discover(first_batch), persist=True)
            # Keep discovery states bounded in memory and checkpoint each
            # deterministic input-order cohort before starting the next one.
            # A process interruption can therefore resume from the last
            # completed cohort without redoing an entire manuscript's discovery.
            for start in range(
                _phase()._DISCOVERY_CHECKPOINT_CHUNK_SIZE,
                len(discovery_refs),
                _phase()._DISCOVERY_CHECKPOINT_CHUNK_SIZE,
            ):
                finalize_cohort(
                    discover(
                        discovery_refs[start:start + _phase()._DISCOVERY_CHECKPOINT_CHUNK_SIZE]
                    ),
                    persist=True,
                )

            # Existing snapshots are ready at phase entry, but are already
            # durable and therefore must not be appended a second time.  Delay
            # them until all new discovery cohorts have reached their own
            # durable final boundary, so an interruption leaves a resume with
            # the largest possible complete resolve map.
            saved_cohort = [
                (ref, snapshots[ref["id"]]) for ref in external_refs
                if ref["id"] in saved_snapshot_ids
            ]
            finalize_cohort(saved_cohort, persist=False)
            finalize_items([
                (ref, None) for ref in external_refs if ref["id"] in final_ids
            ])
            finalize_items([
                (ref, None) for ref in real_refs if ref["id"] in library_resolutions
            ])

            # Finish each ready discovery cohort before sleeping for an optional
            # provider continuation.  This releases useful Resolve and
            # inline-Fetch work even while another reference is rate-limited.
            ready = []
            while ready or deferred_discovery or deferred_work:
                # A shared reference continuation becomes terminal as soon as
                # any provider resolves it.  Remove its sibling queue heads
                # before choosing the next wake-up, otherwise a cancelled
                # provider can keep the whole phase asleep until its old
                # cooldown expires.
                deferred_discovery.prune_terminal_heads()
                deferred_work.prune_terminal_heads()
                if ready:
                    cohort, ready = ready, []
                    finalize_cohort(cohort, persist=True)
                    continue
                if not deferred_discovery and not deferred_work:
                    break
                candidates = []
                now = time.monotonic()
                candidates.extend(
                    (cooldowns.wake_at(provider, head, now), head.ref, "discovery", provider)
                    for provider, head in deferred_discovery.heads()
                )
                candidates.extend(
                    (cooldowns.wake_at(provider, head, now), head.ref, "finalization", provider)
                    for provider, head in deferred_work.heads()
                )
                not_before, next_ref, wait_stage, provider = min(
                    candidates, key=lambda item: item[0]
                )
                wait = max(0.0, not_before - now)
                if wait:
                    _wait_for_deferred_provider(
                        wait,
                        next_ref,
                        pending=deferred_discovery.pending + deferred_work.pending,
                        stage=wait_stage,
                        provider=provider,
                    )
                ready = resume_discovery_due(
                    run, cooldowns=cooldowns, deferred_discovery=deferred_discovery,
                    sessions=sessions,
                )
                # A finalization continuation must not block a discovery
                # continuation that becomes due earlier.  When both are due,
                # discovery creates the next durable cohort before its sibling
                # finalization work is resumed.
                if not ready:
                    resume_deferred_work_due(
                        st, run, fetch_context,
                        cooldowns=cooldowns, deferred_work=deferred_work,
                        sessions=sessions, progress=progress,
                    )
        else:
            # Preserve the pre-batch serial/parallel behaviour exactly.
            work_items = [
                (ref, snapshots[ref["id"]]) for ref in external_refs
                if ref["id"] in snapshots
            ]
            work_items.extend(
                (ref, None) for ref in external_refs if ref["id"] not in snapshots
            )
            finalize_items(work_items)
            finalize_items([
                (ref, None) for ref in real_refs if ref["id"] in library_resolutions
            ])
        drain_deferred_work(
            st, run, fetch_context,
            cooldowns=cooldowns, deferred_work=deferred_work,
            sessions=sessions, progress=progress,
        )
        # Counted as done above: only the repair the interruption cut off runs.
        for ref in repair_refs:
            run_owed_repair(st, run, ref, stored_results[ref["id"]], fetch_context)
        # Cross-references are always resolved serially, after every real_refs
        # entry has landed -- a cross-ref must never race its antecedent.
        for ref in xref_refs:
            antecedent_id, _pinpoint = xmap[ref["id"]]
            antecedent_number = num_by_id.get(antecedent_id)
            if not _phase()._inherit_cross_reference(st, run, ref, antecedent_id, antecedent_number):
                outcome = _phase()._resolve_reference_pipeline(
                    st, run, ref, fetch_context, **sessions.all_kwargs,
                )
                queue_if_deferred(deferred_work, ref, outcome)
                if not terminal(outcome):
                    continue
            progress.advance()
        # A back-reference looked up on its own may have met a provider cooldown.
        drain_deferred_work(
            st, run, fetch_context,
            cooldowns=cooldowns, deferred_work=deferred_work,
            sessions=sessions, progress=progress,
        )
        _record_cached_neurips_editions(run, refs_list, sessions.neurips_index_session)
    finally:
        session_stack.close()
    # This is intentionally process-local runtime state, never a run setting:
    # Fetch may replay only exact successful bytes obtained during this invocation.
    st["_fetch_run_context"] = fetch_context
    _phase()._print_phase_credential_warnings(
        run,
        "resolve",
        since=phase_started_at,
    )
    return "fetch"
