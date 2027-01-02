#!/usr/bin/env python3
# core/app/phases/fetch_continuation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""One automatic Fetch attempt of a reference, and what the candidate ledger keeps of it.

An attempt is a first fetch, the replay of the frozen candidates that waited for
a cooldown, or the web search postponed until the retries were over.  Its actions
are ``(name, candidate id)`` pairs, recorded once the attempt's trace is stored.
"""

from __future__ import annotations

from importlib import import_module

from core.app.phases.fetch_deferral import (
    archive_circuit_candidate_ids,
    deferred_frozen_candidate_ids,
    unissued_candidate_ids,
)
from core.fetch import service as _fetch
from core.fetch.queue import FetchQueuePersistenceHooks
from core.fetch.transport.http import FetchAdmissionDeferred


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.fetch")


def _persistence_hooks(repo, ref_id, frozen_context):
    return FetchQueuePersistenceHooks(
        freeze_stage_segment=lambda stage, candidates: repo.freeze_fetch_candidate_stage(
            ref_id, stage, frozen_context, candidates,
        ),
        admit_batch=repo.admit_frozen_fetch_candidate_batch,
    )


def first_attempt(
    repo, *, run, ref_id, ref, resolve_result, evidence_payload, mailto, fetch_context, deadline,
):
    """Run the whole ladder; a provider that is not admitted is a deferral."""
    frozen_context = _fetch._frozen_fetch_context(
        ref, resolve_result, evidence_payload=evidence_payload,
    )
    try:
        return _fetch.fetch_fulltext(
            ref,
            run,
            resolve_result,
            mailto=mailto,
            fetch_context=fetch_context,
            evidence_payload=evidence_payload,
            queue_persistence_hooks=_persistence_hooks(repo, ref_id, frozen_context),
            **({"deadline": deadline} if deadline is not None else {}),
        )
    except FetchAdmissionDeferred as e:
        return {
            "status": "rate_limit_deferred",
            "method": "auto",
            "reason": "host cooldown deferred provider admission",
            "deferred_host": e.host,
            "deferred_until": e.not_before,
            "fetch_trace": {"execution": {"batches": [], "attempts": [{
                "queue_index": 0, "batch_index": 0,
                "method": "provider_callback", "url": f"https://{e.host}/",
                "kind": "document",
                "outcome": "rate_limit_deferred", "request": "none",
                "reason_code": "host_cooldown",
                "reason": f"host cooldown deferred {e.host} not-before {e.not_before:g}",
            }]}},
        }


def search_after_retries(
    repo, concluded, *, run, ref_id, ref, resolve_result, evidence_payload, mailto,
    fetch_context, deadline,
):
    """Run the postponed web search; ``concluded`` is what the retries ended with."""
    frozen_context = _fetch._frozen_fetch_context(
        ref, resolve_result, evidence_payload=evidence_payload,
    )
    return _fetch._search_web_after_retries(
        ref, run, resolve_result, concluded,
        tried_urls=[
            url for row in repo.list_fetch_attempts(ref_id)
            for url in (row.get("url"), row.get("final_url")) if url
        ],
        mailto=mailto, fetch_context=fetch_context,
        evidence_payload=evidence_payload,
        queue_persistence_hooks=_persistence_hooks(repo, ref_id, frozen_context),
        deadline=deadline,
    )


def replay_frozen_continuation(
    repo, continuation_ids, *, run, ref_id, ref, resolve_result, evidence_payload, mailto,
    fetch_context, deadline,
):
    """Replay the waiting candidates, each alone, until one is stored.

    Returns the merged result, the ledger actions and the candidates replayed.
    """
    replayed = []
    actions = []
    unclaimed = []
    claimed_ids = set()
    for candidate_id in continuation_ids:
        record = repo.get_frozen_fetch_candidate_record(candidate_id)
        if record.get("ref_id") != ref_id:
            raise RuntimeError("deferred fetch candidate belongs to another reference")
        if not repo.claim_frozen_fetch_candidate(candidate_id):
            raise RuntimeError("deferred fetch candidate is no longer eligible")
        claimed_ids.add(candidate_id)
        frozen_context = _fetch._frozen_fetch_context(
            ref, resolve_result, evidence_payload=evidence_payload,
        )
        fetched = _fetch._fetch_frozen_candidate(
            ref, run, resolve_result, record["candidate"], candidate_id,
            mailto=mailto, fetch_context=fetch_context,
            evidence_payload=evidence_payload,
            queue_persistence_hooks=_persistence_hooks(repo, ref_id, frozen_context),
            stage=record["stage"],
            **({"deadline": deadline} if deadline is not None else {}),
        )
        replayed.append(fetched)
        deferred_ids = deferred_frozen_candidate_ids(fetched)
        # A candidate its open circuit skipped gets its action from claim_circuit_candidates.
        if candidate_id not in archive_circuit_candidate_ids(fetched):
            if candidate_id in deferred_ids:
                action = "defer"
            elif candidate_id in unissued_candidate_ids(fetched):
                action = "invalidate_unissued"
            else:
                action = "complete"
            actions.append((action, candidate_id))
        # Landing parsing may deterministically discover a new
        # frozen child.  It was admitted and physically attempted
        # in this automatic continuation; claim it now so the
        # same persisted 429/cooldown trace can keep only that
        # child pending on the next wake.
        for deferred_id in deferred_ids:
            if deferred_id == candidate_id:
                continue
            if repo.claim_frozen_fetch_candidate(deferred_id):
                actions.append(("defer", deferred_id))
            else:
                unclaimed.append(deferred_id)
        if fetched.get("status") == "stored":
            break
    if not replayed:
        raise RuntimeError("deferred fetch continuation is empty")
    fetched, invalidated = merge_replayed(replayed, actions, continuation_ids)
    fetched["_unclaimed_candidate_ids"] = unclaimed
    return fetched, actions + invalidated, claimed_ids


def merge_replayed(replayed, actions, continuation_ids):
    """One result for all replays, and the actions that end what a stored text makes useless."""
    execution = []
    for replay in replayed:
        trace = replay.get("fetch_trace") if isinstance(replay, dict) else None
        execution.extend(
            ((trace.get("execution") or {}).get("attempts") or [])
            if isinstance(trace, dict) else []
        )
    invalidated = []
    # A successful sibling is conclusive; do not replay pending
    # candidates. Host cooldown state is owned by the limiter and is
    # intentionally left intact for later references.
    if any(item.get("status") == "stored" for item in replayed):
        fetched = next(item for item in replayed if item.get("status") == "stored")
        ended_ids = {
            candidate_id for action, candidate_id in actions
            if action in {"complete", "invalidate_unissued"}
        }
        for item in replayed:
            ended_ids.update(archive_circuit_candidate_ids(item))
        pending_ids = {candidate_id for action, candidate_id in actions if action == "defer"}
        pending_ids.update(continuation_ids)
        invalidated = [
            ("invalidate", candidate_id) for candidate_id in pending_ids
            if candidate_id not in ended_ids
        ]
    else:
        pending = [item for item in replayed if item.get("status") == "rate_limit_deferred"]
        fetched = min(
            pending, key=lambda item: item.get("deferred_until", float("inf")),
        ) if pending else replayed[-1]
    fetched = dict(fetched)
    fetched["fetch_trace"] = {"execution": {"batches": [], "attempts": execution}}
    candidate_results = {}
    for item in replayed:
        if item.get("status") != "rate_limit_deferred":
            continue
        detail = {
            key: item.get(key)
            for key in ("deferred_until", "deferred_host", "method", "reason")
        }
        for candidate_id in deferred_frozen_candidate_ids(item):
            candidate_results[candidate_id] = detail
    fetched["_deferred_candidate_results"] = candidate_results
    return fetched, invalidated


def claim_deferred_candidates(repo, fetched):
    """Claim what a first attempt or a search left waiting; returns the actions.

    A resumed run fetches a reference again, and its candidates keep the history
    of the run before: one already used up, or left claimed when the program was
    closed, is refused here and noted in ``fetched``. It cannot be replayed
    alone, so the reference waits as a whole.
    """
    actions = []
    unclaimed = []
    for candidate_id in deferred_frozen_candidate_ids(fetched):
        # Claim before the trace is persisted: after the no-request
        # trace is bound, the durable protocol correctly refuses a
        # new claim until it has a retry_deferred lifecycle event.
        if repo.claim_frozen_fetch_candidate(candidate_id):
            actions.append(("defer", candidate_id))
        else:
            unclaimed.append(candidate_id)
    fetched["_unclaimed_candidate_ids"] = unclaimed
    return actions


def claim_circuit_candidates(repo, fetched, claimed_ids):
    """Claim what an open circuit skipped, unless a replay did; returns the actions."""
    actions = []
    for candidate_id in archive_circuit_candidate_ids(fetched):
        # One refused here has the history of an earlier run, and no retry to end.
        if candidate_id in claimed_ids or repo.claim_frozen_fetch_candidate(candidate_id):
            actions.append(("invalidate_archive", candidate_id))
    return actions


def persist_lifecycle_actions(run, fetched, actions, frozen_attempt_ids):
    """Record the actions of an attempt whose trace is stored under ``frozen_attempt_ids``."""
    if not actions:
        return
    repo = _phase()._repo_open(run)
    if repo is None:
        raise RuntimeError("fetch continuation lifecycle repository is unavailable")
    try:
        for action, candidate_id in actions:
            if action == "invalidate":
                repo.record_frozen_fetch_candidate_event(
                    candidate_id, "retry_invalidated",
                    reason_code="sibling_fulltext_stored",
                    reason_detail="full text stored by another deferred candidate",
                )
                continue
            attempt_id = frozen_attempt_ids.get(candidate_id)
            if action == "invalidate_archive":
                # A replay was claimed before it was evaluated.  Its
                # circuit-open trace proves no request escaped; the
                # lifecycle protocol requires that exact attempt.
                if attempt_id is None:
                    raise RuntimeError("claimed circuit-open candidate trace was not persisted")
                repo.record_frozen_fetch_candidate_event(
                    candidate_id, "retry_invalidated",
                    fetch_attempt_id=attempt_id,
                    reason_code="archive_circuit_open",
                    reason_detail="Archive.org circuit opened before candidate admission",
                )
                continue
            if attempt_id is None:
                raise RuntimeError("deferred fetch candidate trace was not persisted")
            if action == "invalidate_unissued":
                repo.record_frozen_fetch_candidate_event(
                    candidate_id, "retry_invalidated",
                    fetch_attempt_id=attempt_id,
                    reason_code="replay_request_not_issued",
                    reason_detail="the replay ended before a request was issued",
                )
                continue
            if action == "complete":
                repo.record_frozen_fetch_candidate_event(
                    candidate_id, "retry_completed", fetch_attempt_id=attempt_id,
                )
                continue
            rate_limited = any(
                attempt.get("frozen_candidate_id") == candidate_id
                and attempt.get("status") == 429
                for attempt in (
                    (fetched.get("fetch_trace") or {}).get("execution", {}).get("attempts", [])
                )
                if isinstance(attempt, dict)
            )
            repo.record_frozen_fetch_candidate_event(
                candidate_id, "retry_deferred",
                fetch_attempt_id=attempt_id,
                reason_code="rate_limit_response" if rate_limited else "host_cooldown",
                reason_detail=(
                    "HTTP 429 requeued at limiter cooldown expiry" if rate_limited
                    else "candidate admission remained in host cooldown"
                ),
            )
    finally:
        repo.close()


def invalidate_continuations(run, candidate_ids, reason_code):
    """End the retries of these candidates: a rate-limit bound is spent."""
    if not candidate_ids:
        return
    repo = _phase()._repo_open(run)
    if repo is None:
        raise RuntimeError("fetch continuation lifecycle repository is unavailable")
    try:
        for candidate_id in candidate_ids:
            repo.record_frozen_fetch_candidate_event(
                candidate_id,
                "retry_invalidated",
                reason_code=reason_code,
                reason_detail="automatic Fetch rate-limit bound exhausted",
            )
    finally:
        repo.close()
