# core/fetch/orchestration/web_locate_stage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The last Fetch stage of ``standard_web``: search the web for the document."""

from __future__ import annotations

import time

from core.fetch.candidates import _finalize_specs
from core.fetch.fallbacks import web_locate
from core.fetch.orchestration.trace_records import _queue_trace, _record_web_locate_event
from core.fetch.refdata import _kind_from_url


POSTPONED = "web_search_postponed"


def web_search_concluded(fetched: dict) -> bool:
    """Whether this result records a web search done, or found impossible."""
    attempts = fetched
    for key, kind in (("fetch_trace", dict), ("execution", dict), ("attempts", list)):
        attempts = attempts.get(key)
        if not isinstance(attempts, kind):  # a malformed trace is judged by the caller
            return False
    return any(
        isinstance(item, dict) and item.get("method") == web_locate.METHOD
        and item.get("reason_code") != POSTPONED
        for item in attempts
    )


def run_web_locate_stage(
    *, fetch_context, trace: dict, ref: dict, resolve_result: dict,
    result: dict | None, deadline: float | None, specs: list[dict], run_stage,
    retry_pending: bool = False,
) -> dict | None:
    """Return the stage's stored result, else the result received.

    Without a locator on the run context, which is every regime but
    ``standard_web``, this does nothing and records nothing. A page the search
    found and the store refused says nothing about the source, so its outcome
    stays in the trace and never replaces what the normal chain concluded.
    ``retry_pending`` says that a normal source is only postponed by a host's
    cooldown: the search then waits for that retry, or a copy of lower
    reliability would take the place of the source itself.
    """
    locator = getattr(fetch_context, "web_locator", None)
    if locator is None or (result and result.get("status") == "stored"):
        return result
    if resolve_result.get("reference_status_tag") == "suspected_fabricated":
        return result
    if retry_pending:
        _record_web_locate_event(
            trace, outcome="skipped", reason_code=POSTPONED,
            reason="web search postponed: a normal source is still to be retried",
        )
        return result
    if deadline is not None and time.monotonic() > deadline:
        _record_web_locate_event(
            trace, outcome="skipped", reason_code="budget_expired",
            reason="web search not performed: per-reference fetch deadline exceeded",
        )
        return result
    located = locator.locate(ref)
    generation = trace["candidate_generation"]
    for backend, status in located.rejected_keys:
        # The same typed provider diagnostic a bibliographic key rejection
        # leaves, so the phase warning names the key.
        generation.setdefault("provider_candidates", []).append({
            "provider": backend, "status": "error", "error_type": "auth", "http_status": status,
            "error_reason": f"web-search key refused (HTTP {status}); not used again in this run",
            "error": None, "reason": None, "retryable": False, "items": [],
        })
    if located.outcome != "answered":
        _record_web_locate_event(
            trace, outcome="skipped", reason=located.reason, reason_code=located.reason_code,
        )
        return result
    tried = {item.get(key) for item in specs for key in ("url", "candidate_key")}
    tried |= {
        item.get(key) for item in trace["execution"]["attempts"] for key in ("url", "final_url")
    }
    # The ordinary candidate order decides which of the located pages come first.
    queue = [
        item for item in _finalize_specs(web_locate.candidate_specs(
            located.urls, kind_from_url=_kind_from_url,
        ))
        if not tried & {item["url"], item["candidate_key"]}
    ]
    queue = sorted(queue, key=lambda item: item["kind"] != "pdf")[:web_locate.MAX_CANDIDATES]
    if not queue:
        no_result = not located.urls
        _record_web_locate_event(
            trace, outcome="no_candidate",
            reason=located.reason if no_result else "the web search returned only pages already tried",
            reason_code=located.reason_code if no_result else "web_search_already_tried",
        )
        return result
    generation["web_locate_queue"] = _queue_trace(queue)
    located_result = run_stage(web_locate.STAGE, queue)
    if located_result and located_result.get("status") == "stored":
        return located_result
    return result
