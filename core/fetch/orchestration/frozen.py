#!/usr/bin/env python3
# core/fetch/orchestration/frozen.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Frozen single-candidate Fetch: execution contract and replay."""

from __future__ import annotations

import os
import tempfile
from dataclasses import replace

from core.fetch import queue as _fetch_pipeline
from core.fetch.hosts import MAX_FETCH_CANDIDATES, _pdf_timeout
from core.fetch.orchestration.archive_circuit import _archive_circuit_fetch_url
from core.fetch.orchestration.evidence_binding import _resolve_with_evidence_payload
from core.fetch.orchestration.pipeline_deps import _pipeline_deps, new_fetch_run_context
from core.fetch.orchestration.trace_records import _with_fetch_trace
from core.fetch.orchestration.web_locate_stage import run_web_locate_stage


def _fetch_frozen_candidate(
    ref: dict,
    run_dir: str,
    resolve_result: dict,
    candidate: dict,
    candidate_id: int,
    *,
    mailto: str | None = None,
    fetch_context=None,
    evidence_payload: dict | None = None,
    queue_persistence_hooks=None,
    stage: str | None = None,
    deadline: float | None = None,
) -> dict:
    """Resume one frozen candidate and any children it discovers."""
    resolve_result = _resolve_with_evidence_payload(
        resolve_result, evidence_payload, reference=ref,
    )
    cited_ref = dict(ref or {})
    email = mailto or os.environ.get("CITATION_VERIFIER_MAILTO")
    candidate = dict(candidate)
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".pdf")
    os.close(tmp_fd)
    trace = {"execution": {"candidate_workers": 1, "batches": [], "attempts": []}}
    try:
        fetch_context = fetch_context or new_fetch_run_context()
        attach_run = getattr(fetch_context, "attach_run", None)
        if callable(attach_run):
            attach_run(run_dir)
        deps = _pipeline_deps(
            email=email,
            fetch_context=fetch_context,
            enqueue_landing_candidates=(
                None if queue_persistence_hooks is not None
                else (lambda *args, **kwargs: None)
            ),
            ref=cited_ref,
            run_dir=run_dir,
            deadline=deadline,
        )
        deps = replace(
            deps,
            fetch_url=_archive_circuit_fetch_url(fetch_context, deps.fetch_url),
        )
        result = _fetch_pipeline.process_queue(
            ref=cited_ref,
            run_dir=run_dir,
            resolve_result=resolve_result,
            queue=[candidate],
            seen={str(candidate.get("url") or "")},
            tmp_path=tmp_path,
            max_fetch_candidates=(
                MAX_FETCH_CANDIDATES if queue_persistence_hooks is not None else 1
            ),
            candidate_workers=1,
            deps=deps,
            trace=trace["execution"],
            deadline=deadline,
            replay_frozen_candidate_ids=[candidate_id],
            persistence_hooks=queue_persistence_hooks,
            stage=stage,
            allow_replay_queue_growth=queue_persistence_hooks is not None,
        )
        return _with_fetch_trace(result, trace)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def _search_web_after_retries(
    ref: dict,
    run_dir: str,
    resolve_result: dict,
    result: dict,
    *,
    tried_urls: list[str],
    queue_persistence_hooks,
    mailto: str | None = None,
    fetch_context=None,
    evidence_payload: dict | None = None,
    deadline: float | None = None,
) -> dict:
    """Run the web search a pending retry had postponed.

    ``result`` is what the retries concluded. It stands unless the search stores
    a document, or finds one whose host asks to wait: that postponement is
    returned, so the document is retried like any other. The returned trace holds only the search's own records: those of
    the retries are already saved.
    """
    resolve_result = _resolve_with_evidence_payload(
        resolve_result, evidence_payload, reference=ref,
    )
    cited_ref = dict(ref or {})
    fetch_context.attach_run(run_dir)
    trace = {
        "candidate_generation": {},
        "execution": {"candidate_workers": 1, "batches": [], "attempts": []},
    }
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".pdf")
    os.close(tmp_fd)
    try:
        deps = _pipeline_deps(
            email=mailto or os.environ.get("CITATION_VERIFIER_MAILTO"),
            fetch_context=fetch_context, enqueue_landing_candidates=None,
            ref=cited_ref, run_dir=run_dir, deadline=deadline,
        )
        deps = replace(deps, fetch_url=_archive_circuit_fetch_url(fetch_context, deps.fetch_url))

        postponed = []

        def run_stage(stage, queue):
            located = _fetch_pipeline.process_queue(
                ref=cited_ref, run_dir=run_dir, resolve_result=resolve_result, queue=queue,
                seen={item["url"] for item in queue}, tmp_path=tmp_path,
                max_fetch_candidates=MAX_FETCH_CANDIDATES, candidate_workers=1, deps=deps,
                trace=trace["execution"], deadline=deadline, stage=stage,
                persistence_hooks=queue_persistence_hooks,
            )
            if located and located.get("status") == "rate_limit_deferred":
                postponed.append(located)
            return located

        found = run_web_locate_stage(
            fetch_context=fetch_context, trace=trace, ref=cited_ref,
            resolve_result=resolve_result, result=result, deadline=deadline,
            specs=[{"url": url} for url in tried_urls], run_stage=run_stage,
        )
        return _with_fetch_trace(dict(postponed[0] if postponed else found), trace)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def _frozen_fetch_context(
    ref: dict,
    resolve_result: dict | None,
    evidence_payload: dict | None = None,
    environ: dict[str, str] | None = None,
) -> dict:
    """Closed execution contract for one durable, deadline-skipped candidate."""
    env = os.environ if environ is None else environ
    effective_resolution = _resolve_with_evidence_payload(
        resolve_result, evidence_payload, reference=ref,
    )
    return {
        "version": 1,
        "reference": dict(ref or {}),
        "resolution": effective_resolution,
        "execution": {
            "contract": "frozen-single-candidate-v1",
            "max_candidates": 1,
            "candidate_workers": 1,
            "landing_discovery": False,
            "provider_generation": False,
            "perma": False,
            "wayback": False,
            "pdf_timeout": _pdf_timeout(env),
            "ocr_auto": _fetch_pipeline._auto_ocr_enabled(env),
            "ocr_max_pages": _fetch_pipeline._auto_ocr_page_limit(env),
            "ocr_language": (env.get("CITATION_VERIFIER_OCR_LANG") or "eng").strip(),
        },
    }
