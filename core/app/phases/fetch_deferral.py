#!/usr/bin/env python3
# core/app/phases/fetch_deferral.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What a deferred Fetch result says: which candidates wait, and why."""

from __future__ import annotations

from core.fetch.transport import host_limiter as _host_limiter


def _frozen_candidate_ids(fetched, keep):
    """Frozen candidates of the attempts ``keep`` accepts, once each, in trace order."""
    trace = fetched.get("fetch_trace") if isinstance(fetched, dict) else None
    execution = trace.get("execution") if isinstance(trace, dict) else None
    attempts = execution.get("attempts") if isinstance(execution, dict) else None
    if not isinstance(attempts, list):
        return []
    ids = []
    for attempt in attempts:
        if not isinstance(attempt, dict) or not keep(attempt):
            continue
        candidate_id = attempt.get("frozen_candidate_id")
        if type(candidate_id) is int and candidate_id > 0 and candidate_id not in ids:
            ids.append(candidate_id)
    return ids


def deferred_frozen_candidate_ids(fetched):
    return _frozen_candidate_ids(fetched, lambda attempt: (
        attempt.get("outcome") == "rate_limit_deferred"
        and attempt.get("reason_code") in {"host_cooldown", "rate_limit_response"}
    ))


def unclaimed_candidate_ids(fetched):
    """Candidates an earlier run of the program already used: they cannot wait on their own."""
    return fetched.get("_unclaimed_candidate_ids") or []


def rate_limited_candidate_ids(fetched):
    return _frozen_candidate_ids(fetched, lambda attempt: attempt.get("status") == 429)


def archive_circuit_candidate_ids(fetched):
    return _frozen_candidate_ids(
        fetched, lambda attempt: attempt.get("reason_code") == "archive_circuit_open",
    )


def unissued_candidate_ids(fetched):
    """Candidates no request left for, such as one reached after the time was spent."""
    return _frozen_candidate_ids(fetched, lambda attempt: attempt.get("request") == "none")


def incomplete_rate_limit_result(fetched, reason):
    result = dict(fetched)
    result.update({
        # ``download_error`` is the established terminal Fetch outcome for
        # an unavailable transport.  The reason is explicit so reporting
        # cannot mistake the bounded rate-limit conclusion for not_found.
        "status": "download_error",
        "reason": reason,
        "rate_limit_exhausted": True,
    })
    return result


def classify_no_request_provider_defer(fetched):
    trace = fetched.get("fetch_trace")
    if trace is None:
        return False, False
    if not isinstance(trace, dict):
        return False, True
    execution = trace.get("execution")
    if execution is None:
        return False, False
    if not isinstance(execution, dict):
        return False, True
    attempts = execution.get("attempts")
    if attempts is None:
        return False, False
    if not isinstance(attempts, list) or any(
        not isinstance(attempt, dict) for attempt in attempts
    ):
        return False, True
    return any(
        isinstance(attempt, dict)
        and attempt.get("request") == "none"
        and attempt.get("outcome") == "rate_limit_deferred"
        and attempt.get("reason_code") == "host_cooldown"
        for attempt in attempts
    ), False


def trim_exhausted_continuations(fetched, continuation_ids, exhausted_ids):
    """Drop the exhausted candidates: the result to go on with, and who still waits."""
    remaining_ids = [
        candidate_id for candidate_id in continuation_ids
        if candidate_id not in exhausted_ids
    ]
    if not remaining_ids:
        return incomplete_rate_limit_result(
            fetched, "fetch candidate rate-limit retry limit exhausted",
        ), remaining_ids
    results_by_candidate = fetched.get("_deferred_candidate_results")
    if isinstance(results_by_candidate, dict):
        remaining = [
            results_by_candidate.get(candidate_id)
            for candidate_id in remaining_ids
            if isinstance(results_by_candidate.get(candidate_id), dict)
            and isinstance(
                results_by_candidate[candidate_id].get("deferred_until"), (int, float),
            )
        ]
        if remaining:
            # The merged result may carry the wait of a candidate just dropped.
            fetched = dict(fetched)
            fetched.update(min(remaining, key=lambda item: item["deferred_until"]))
    return fetched, remaining_ids


def canonical_deferred_host(fetched):
    """The host a deferral waits for, or "" when the result names none."""
    host = fetched.get("deferred_host")
    if not isinstance(host, str) or not host.strip():
        return ""
    return _host_limiter.host_for_url("//" + host)
