#!/usr/bin/env python3
# core/fetch/handlers/contracts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Dependency, hook and request contracts shared by the fetch queue handlers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FetchPipelineDeps:
    fetch_url: object
    pdf_extract: object
    text_ok: object
    looks_pdf_url: object
    body_looks_html: object
    decode_html: object
    decode_textual_body: object
    meta_map: object
    enqueue_landing_candidates: object
    extract_page_text: object
    is_paywalled_html: object
    is_challenge_html: object
    html_fulltext_ok: object
    classify_html_content: object
    identity_corroboration_text: object
    origin_for_method: object
    extract_abstract_text: object
    store_if_new_abstract: object
    try_store_fulltext: object
    park_unreadable: object
    remember_challenge_host: object | None = None
    pdf_extract_variants: object | None = None
    pdf_extract_with_quality: object | None = None
    pdf_structure_flags: object | None = None
    pdf_extract_native: bool = False
    is_challenge_url: object | None = None
    landing_identity_profile: object | None = None
    abstract_corroborate: object | None = None
    candidate_headers: object | None = None
    sustained_paragraph_profile: object | None = None
    explicit_cited_route_ok: object | None = None
    prepare_candidate_request: object | None = None


@dataclass(frozen=True)
class FetchQueuePersistenceHooks:
    """Optional durable queue hooks, kept outside the fetch core's DB boundary."""

    freeze_stage_segment: object
    admit_batch: object

    def __post_init__(self) -> None:
        if not callable(self.freeze_stage_segment):
            raise TypeError("freeze_stage_segment must be callable")
        if not callable(self.admit_batch):
            raise TypeError("admit_batch must be callable")


@dataclass(frozen=True, repr=False)
class CandidateRequest:
    """Process-local request settings; may include provider credentials."""

    url: str
    options: dict

    def identity(self) -> tuple[str, str, str, str]:
        from core.fetch.storage.fetch_cache import FetchRunContext

        return FetchRunContext.request_identity(self.url, **self.options)


def _candidate_context(candidate: dict | None) -> dict | None:
    """Selected per-link identity plus conflict metadata retained by URL dedup."""
    candidate = candidate or {}
    raw = candidate.get("identity_context")
    context = dict(raw) if isinstance(raw, dict) else {}
    if candidate.get("identity_context_conflict"):
        context["context_conflict"] = True
    if candidate.get("cited_landing_pdf") is True:
        parent = candidate.get("cited_landing_url")
        if isinstance(parent, str) and parent:
            context["cited_landing_pdf"] = True
            context["cited_landing_url"] = parent
    return context or None


def _failure(method: str, url: str, reason: str, **extra) -> dict:
    row = {"method": method, "url": url, "reason": reason}
    for key, value in extra.items():
        if value is not None:
            row[key] = value
    return row


def _trace_attempt(
    trace: dict | None,
    *,
    queue_index: int,
    batch_index: int,
    candidate: dict,
    fetched: dict | None,
    outcome: str,
    reason: str | None = None,
    frozen_candidate_id: int | None = None,
    **extra,
):
    if trace is None:
        return
    row = {
        "queue_index": queue_index,
        "batch_index": batch_index,
        "method": candidate.get("method"),
        "url": candidate.get("url"),
        "kind": candidate.get("kind"),
        "outcome": outcome,
    }
    if frozen_candidate_id is not None:
        if type(frozen_candidate_id) is not int or frozen_candidate_id <= 0:
            raise ValueError("invalid frozen candidate ID")
        row["frozen_candidate_id"] = frozen_candidate_id
    if fetched is None:
        row["request"] = "none"
    else:
        row["status"] = fetched.get("status")
        row["final_url"] = fetched.get("url")
        row["content_type"] = fetched.get("content_type")
        if fetched.get("headers"):
            row["headers"] = fetched.get("headers")
        if fetched.get("body_head"):
            row["body_head"] = fetched.get("body_head")
        if fetched.get("challenge_markers"):
            row["challenge_markers"] = list(fetched.get("challenge_markers") or [])
        if fetched.get("cached_challenge"):
            row["cached_challenge"] = True
    if reason is not None:
        row["reason"] = reason
    for key, value in extra.items():
        if value is not None:
            row[key] = value
    trace.setdefault("attempts", []).append(row)
