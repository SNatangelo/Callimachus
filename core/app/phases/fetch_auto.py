#!/usr/bin/env python3
# core/app/phases/fetch_auto.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Automatic deterministic full-text fetch for the fetch phase, with deferred-admission handling."""

from __future__ import annotations

import concurrent.futures
import heapq
import math
import time
from importlib import import_module

from core.fetch.fallbacks.web_locate import WebLocator
from core.fetch.orchestration.web_locate_stage import web_search_concluded
from core.fetch import service as _fetch
from core.app.fetch import completion as _fetch_completion
from core.app.phases.fetch_continuation import (
    claim_circuit_candidates,
    claim_deferred_candidates,
    first_attempt,
    invalidate_continuations,
    persist_lifecycle_actions,
    replay_frozen_continuation,
    search_after_retries,
)
from core.app.phases.fetch_deferral import (
    canonical_deferred_host,
    classify_no_request_provider_defer,
    deferred_frozen_candidate_ids,
    incomplete_rate_limit_result,
    rate_limited_candidate_ids,
    unclaimed_candidate_ids,
    trim_exhausted_continuations,
)
from core.app.phases.fetch_waiting import FetchBudget, RetryCycle
from core.infra import perf as _perf


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.fetch")


_FETCH_DEFERRED_WALL_SECONDS = 10 * 60


_FETCH_DEFERRED_RETRY_LIMIT = 2


_FETCH_DEFERRED_MAX_PHYSICAL_429S = 1 + _FETCH_DEFERRED_RETRY_LIMIT


def _auto_fetch_fulltexts(st, need, refs, *, resolve_fetch_context=None):
    """Best-effort deterministic OA fetch before asking the agent/human."""
    run = st["run_dir"]
    checkpointing = callable(st.get("_integrity_unit_checkpoint"))
    fetch_context = resolve_fetch_context
    if fetch_context is None:
        fetch_context = _fetch.new_fetch_run_context()
    else:
        # Resolve may have recorded host challenges or transient entries.  Only
        # exact completed 2xx responses are safe to replay in formal Fetch.
        begin_fetch_phase = getattr(fetch_context, "begin_fetch_phase", None)
        if callable(begin_fetch_phase):
            begin_fetch_phase()
    # The web search for documents belongs to standard_web; every other regime
    # runs the chain without it, also on a context inherited from Resolve.
    fetch_context.web_locator = WebLocator(run) if st.get("accuracy") == "standard_web" else None
    resolve_map = _phase()._load_resolve_map(run)
    jobs = []
    seen_ref_ids = set()
    for idx, item in enumerate(need):
        ref_id = item.get("ref_id") if isinstance(item, dict) else item
        if ref_id in seen_ref_ids:
            continue
        seen_ref_ids.add(ref_id)
        ref = refs.get(ref_id)
        if not ref:
            continue
        resolve_result = resolve_map.get(ref_id)
        if not resolve_result:
            continue
        jobs.append((idx, ref_id, ref, resolve_result))

    budget = _fetch._fetch_budget_seconds()
    fetch_budgets = {ref_id: FetchBudget() for _idx, ref_id, *_rest in jobs}
    retry_cycles = {}
    # standard_web: a reference that was deferred gets its web search only once
    # its retries are over. The values are what those retries concluded.
    deferred_ref_ids = set()
    web_searched_ref_ids = set()
    awaiting_web_search = {}
    concluded_by_retries = {}

    def waiting_candidate_ids(ref_id):
        cycle = retry_cycles.get(ref_id)
        return cycle.candidate_ids if cycle else []

    def invalidate_waiting_continuations(ref_id, reason_code):
        invalidate_continuations(run, waiting_candidate_ids(ref_id), reason_code)

    def run_one(job):
        idx, ref_id, ref, resolve_result = job
        # Here, not where the batch is woken: a reference may wait for its worker.
        deadline = fetch_budgets[ref_id].resume()
        worker_repo = _phase()._repo_open(run)
        if worker_repo is None:
            raise RuntimeError("fetch queue persistence repository is unavailable")
        lifecycle_actions = []
        replayed_ids = set()
        try:
            evidence_payload = _phase()._fetch_evidence_payload(resolve_result)
            continuation_ids = waiting_candidate_ids(ref_id)
            if ref_id in awaiting_web_search:
                fetched = search_after_retries(
                    worker_repo, awaiting_web_search.pop(ref_id),
                    run=run, ref_id=ref_id, ref=ref, resolve_result=resolve_result,
                    evidence_payload=evidence_payload, mailto=st.get("mailto"),
                    fetch_context=fetch_context, deadline=deadline,
                )
            elif continuation_ids:
                fetched, lifecycle_actions, replayed_ids = replay_frozen_continuation(
                    worker_repo, continuation_ids,
                    run=run, ref_id=ref_id, ref=ref, resolve_result=resolve_result,
                    evidence_payload=evidence_payload, mailto=st.get("mailto"),
                    fetch_context=fetch_context, deadline=deadline,
                )
            else:
                fetched = first_attempt(
                    worker_repo,
                    run=run, ref_id=ref_id, ref=ref, resolve_result=resolve_result,
                    evidence_payload=evidence_payload, mailto=st.get("mailto"),
                    fetch_context=fetch_context, deadline=deadline,
                )
            if not continuation_ids:
                lifecycle_actions += claim_deferred_candidates(worker_repo, fetched)
            lifecycle_actions += claim_circuit_candidates(worker_repo, fetched, replayed_ids)
        finally:
            worker_repo.close()
        fetched["ref_id"] = ref_id
        fetched["ref_number"] = ref.get("ref_number")
        frozen_attempt_ids = _phase()._record_fetch_attempts(run, ref_id, fetched, resolve_result)
        persist_lifecycle_actions(run, fetched, lifecycle_actions, frozen_attempt_ids)
        return idx, fetched

    all_jobs = list(jobs)
    results_by_index = {}
    persisted_by_ref, completion_counts = _fetch_completion._fetch_auto_completion_payloads(st)
    jobs = []
    for job in all_jobs:
        idx, ref_id, _ref, _resolve_result = job
        prior = persisted_by_ref.get(ref_id)
        if prior is not None and not _fetch_completion._fetch_auto_conclusion_is_retryable(
            prior, completion_counts.get(ref_id, 0),
        ):
            results_by_index[idx] = prior
        else:
            jobs.append(job)
    worker_count = (
        1 if jobs and checkpointing
        else min(len(jobs), 16, max(_phase()._fetch_worker_count(), (len(jobs) + 3) // 4)) if jobs
        else 0
    )
    ready = list(jobs)
    deferred = []
    deferred_sequence = 0
    completed_progress = 0
    started_ref_ids: set[str] = set()
    if jobs:
        _phase()._progress(
            "automatic full-text retrieval: "
            f"0/{len(jobs)} references completed "
            f"({worker_count} {'worker' if worker_count == 1 else 'workers'})"
        )

    def report_completion(fetched):
        nonlocal completed_progress
        completed_progress += 1
        status = fetched.get("status") or "unknown"
        if status == "stored":
            outcome = f"stored full text via {fetched.get('method') or 'unknown'}"
        else:
            outcome = f"no full text stored ({status})"
        _phase()._progress(
            "automatic full-text retrieval "
            f"{completed_progress}/{len(jobs)}: reference "
            f"[{fetched.get('ref_number')}] {outcome}"
        )

    def report_started(job):
        _idx, ref_id, ref, _resolve_result = job
        if ref_id in started_ref_ids:
            return
        started_ref_ids.add(ref_id)
        _phase()._progress(
            "automatic full-text retrieval: starting reference "
            f"[{ref.get('ref_number')}]"
        )

    def requeue_for_web_search(fetched, job):
        """Send a reference whose retries failed to its postponed web search."""
        ref_id = job[1]
        if (
            fetch_context.web_locator is None or fetched.get("status") == "stored"
            or ref_id not in deferred_ref_ids or ref_id in web_searched_ref_ids
        ):
            return False
        web_searched_ref_ids.add(ref_id)
        fetched = dict(fetched)
        for key in (
            "rate_limit_exhausted", "fetch_deadline", "_deferred_candidate_results",
            "_unclaimed_candidate_ids",
        ):
            fetched.pop(key, None)
        awaiting_web_search[ref_id] = concluded_by_retries[ref_id] = fetched
        ready.append(job)
        return True

    def conclude(idx, fetched, job):
        ref_id = job[1]
        # The retries are over, also when the web search is still to come.
        retry_cycles.pop(ref_id, None)
        if requeue_for_web_search(fetched, job):
            return
        if fetched.get("status") != "stored" and ref_id in concluded_by_retries:
            # What went wrong with a page the search found says nothing of the source.
            fetched = {**concluded_by_retries[ref_id], "fetch_trace": fetched.get("fetch_trace")}
        results_by_index[idx] = fetched
        # ``fetch_deadline`` is monotonic process-local scheduler state, never
        # a run payload or checkpoint fact. The persisted trace/reason records
        # the observable defer/deadline outcome instead.
        fetched.pop("fetch_deadline", None)
        fetched.pop("_deferred_candidate_results", None)
        fetched.pop("_unclaimed_candidate_ids", None)
        fetched["ref_id"] = ref_id
        fetched["ref_number"] = job[2].get("ref_number")
        _fetch_completion._bind_stored_fetch_auto_payload(run, fetched)
        _fetch_completion._append_fetch_auto_completion(st, ref_id, fetched, completion_counts.get(ref_id, 0))
        completion_counts[ref_id] = completion_counts.get(ref_id, 0) + 1
        persisted_by_ref[ref_id] = fetched
        report_completion(fetched)

    def finish_one(idx, fetched, job):
        nonlocal deferred_sequence
        if web_search_concluded(fetched):
            web_searched_ref_ids.add(job[1])
        if fetched.get("status") == "rate_limit_deferred":
            deferred_ref_ids.add(job[1])
            ref_id = job[1]
            fetch_budget = fetch_budgets[ref_id]
            cycle = retry_cycles.setdefault(ref_id, RetryCycle(time.monotonic()))
            unclaimed_ids = unclaimed_candidate_ids(fetched)
            continuation_ids = [
                candidate_id for candidate_id in deferred_frozen_candidate_ids(fetched)
                if candidate_id not in unclaimed_ids
            ]
            if continuation_ids or unclaimed_ids:
                cycle.candidate_ids = continuation_ids
            limited_ids = [
                candidate_id for candidate_id in rate_limited_candidate_ids(fetched)
                # While another candidate waits, one that cannot wait is not retried.
                if not continuation_ids or candidate_id not in unclaimed_ids
            ]
            # Count physical responses per candidate. A no-I/O preflight
            # cooldown consumes nothing; the first physical 429 plus two
            # physical retry 429s exhaust the candidate.
            exhausted_ids = cycle.record_physical_429s(
                limited_ids, _FETCH_DEFERRED_MAX_PHYSICAL_429S,
            )
            if exhausted_ids and continuation_ids:
                invalidate_continuations(run, exhausted_ids, "rate_limit_retry_exhausted")
                fetched, cycle.candidate_ids = trim_exhausted_continuations(
                    fetched, continuation_ids, exhausted_ids
                )
            elif exhausted_ids:
                fetched = incomplete_rate_limit_result(
                    fetched,
                    "fetch candidate rate-limit retry limit exhausted",
                )
            elif time.monotonic() - cycle.started_at >= _FETCH_DEFERRED_WALL_SECONDS:
                fetched = incomplete_rate_limit_result(
                    fetched,
                    "per-reference rate-limit wait limit exhausted",
                )
            if fetched.get("status") != "rate_limit_deferred":
                invalidate_waiting_continuations(
                    ref_id,
                    "rate_limit_retry_exhausted"
                    if "retry limit" in str(fetched.get("reason") or "")
                    else "rate_limit_wait_exhausted",
                )
                conclude(idx, fetched, job)
                return
            due = fetched.get("deferred_until")
            active_deadline = fetch_budget.adopt(fetched.get("fetch_deadline"))
            typed_no_request_defer, malformed_defer_trace = (
                classify_no_request_provider_defer(fetched)
            )
            deadline = active_deadline
            if deadline is None:
                deadline = fetch_budget.start_admission(budget)
            waits = False
            if (
                not isinstance(due, (int, float))
                or isinstance(due, bool)
                or not math.isfinite(due)
            ):
                fetched = dict(fetched)
                fetched.update({
                    "status": "download_error",
                    "reason": "candidate admission deferred without a finite not-before time",
                })
            elif due >= cycle.started_at + _FETCH_DEFERRED_WALL_SECONDS:
                fetched = incomplete_rate_limit_result(
                    fetched, "per-reference rate-limit wait limit exhausted"
                )
            elif malformed_defer_trace and active_deadline is not None:
                fetched = dict(fetched)
                fetched.update({
                    "status": "download_error",
                    "reason": "candidate admission defer has a malformed fetch trace",
                })
            elif (
                isinstance(active_deadline, (int, float))
                and not isinstance(active_deadline, bool)
                and math.isfinite(active_deadline)
                and typed_no_request_defer
            ):
                # Before the host is known: a search that follows starts from this rest.
                fetch_budget.pause()
                waits = True
            elif deadline is not None and due >= deadline:
                fetched = dict(fetched)
                fetched.update({
                    "status": "download_error",
                    "reason": (
                        "per-reference fetch deadline expired while candidate admission was deferred"
                        if active_deadline is not None
                        else "provider admission deadline expired while candidate admission was deferred"
                    ),
                })
            else:
                waits = True
            if waits:
                canonical_host = canonical_deferred_host(fetched)
                if not canonical_host:
                    fetched = dict(fetched)
                    fetched.update({
                        "status": "download_error",
                        "reason": "candidate admission deferred without a host",
                    })
                else:
                    deferred_sequence += 1
                    heapq.heappush(
                        deferred, (float(due), deferred_sequence, canonical_host, job)
                    )
                    return
        if fetched.get("rate_limit_exhausted"):
            invalidate_waiting_continuations(
                job[1],
                "rate_limit_retry_exhausted"
                if "retry limit" in str(fetched.get("reason") or "")
                else "rate_limit_wait_exhausted",
            )
        conclude(idx, fetched, job)

    while ready or deferred:
        now = time.monotonic()
        while deferred and deferred[0][0] <= now:
            _due, _sequence, _host, job = heapq.heappop(deferred)
            ready.append(job)
        if not ready:
            # The coordinator (never a Fetch worker) waits for the earliest
            # authoritative cooldown expiry. No request is sent before re-admission.
            due, _sequence, host, deferred_job = deferred[0]
            wait_seconds = max(0.0, due - time.monotonic())
            _phase()._progress(
                "automatic full-text retrieval: reference "
                f"[{deferred_job[2].get('ref_number')}] waiting "
                f"{max(1, math.ceil(wait_seconds))}s for {host or 'provider'} cooldown"
            )
            with _perf.span("fetch_wait", (host or "").lower()):
                time.sleep(max(0.0, due - time.monotonic()))
            continue
        batch, ready = ready, []
        if checkpointing or worker_count <= 1:
            for job in batch:
                report_started(job)
                idx, fetched = run_one(job)
                finish_one(idx, fetched, job)
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as pool:
                future_map = {}
                for job in batch:
                    report_started(job)
                    future_map[pool.submit(run_one, job)] = job
                for fut in concurrent.futures.as_completed(future_map):
                    job = future_map[fut]
                    idx, fetched = fut.result()
                    finish_one(idx, fetched, job)
    results = [
        results_by_index[idx]
        for idx, *_rest in all_jobs
        if idx in results_by_index
    ]
    if all(ref_id in persisted_by_ref for _idx, ref_id, *_rest in all_jobs):
        st["auto_fetch_attempted"] = True
    _phase()._save_state(st)
    if checkpointing:
        st["_integrity_unit_checkpoint"]("fetch_auto_complete", "all")
    return results
