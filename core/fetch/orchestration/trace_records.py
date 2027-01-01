#!/usr/bin/env python3
# core/fetch/orchestration/trace_records.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed-format Fetch trace records shared by the orchestration steps."""

from __future__ import annotations

from core.fetch.fallbacks import web_locate


def _with_fetch_trace(result: dict, trace: dict) -> dict:
    result["fetch_trace"] = trace
    return result


def _queue_trace(specs):
    return [
        {"queue_index": idx, "method": item.get("method"),
         "url": item.get("url"), "kind": item.get("kind"),
         "candidate_key": item.get("candidate_key"),
         "discovery_reason": item.get("discovery_reason"),
         "fallback_stage": item.get("fallback_stage")}
        for idx, item in enumerate(specs)
    ]


def _record_wayback_skip(
    trace: dict,
    *,
    url: str,
    kind: str,
    reason: str,
    reason_code: str,
) -> None:
    """Record a Wayback snapshot fetch that the deterministic gate did not issue."""
    execution = trace["execution"]
    execution["attempts"].append({
        "queue_index": len(execution["attempts"]),
        "batch_index": len(execution["batches"]),
        "method": "wayback",
        "url": url,
        "kind": kind,
        "outcome": "skipped",
        "request": "none",
        "reason": reason,
        "reason_code": reason_code,
    })


def _record_web_locate_event(trace: dict, *, outcome: str, reason: str, reason_code: str) -> None:
    """Record a web search that was not performed, or that gave nothing to fetch."""
    execution = trace["execution"]
    execution["attempts"].append({
        "queue_index": len(execution["attempts"]),
        "batch_index": len(execution["batches"]),
        "method": web_locate.METHOD,
        "url": web_locate.SEARCH_URN,
        "kind": "html",
        "outcome": outcome,
        "request": "none",
        "reason": reason,
        "reason_code": reason_code,
    })


def _record_internet_archive_items_event(
    trace: dict, *, url: str, outcome: str, request: str | None, reason: str,
    reason_code: str, status: int | None = None,
) -> None:
    """Persist a catalogue lookup decision without conflating it with Wayback."""
    execution = trace["execution"]
    event = {
        "queue_index": len(execution["attempts"]),
        "batch_index": len(execution["batches"]),
        "method": "internet_archive_item",
        "url": url,
        "kind": "pdf",
        "outcome": outcome,
        "reason": reason,
        "reason_code": reason_code,
    }
    if request is not None:
        event["request"] = request
    else:
        # A lookup response has the same closed trace shape as any other
        # attempted Fetch request, even though it never enters the download queue.
        event.update({"status": status, "final_url": url, "content_type": "application/json"})
    execution["attempts"].append(event)
