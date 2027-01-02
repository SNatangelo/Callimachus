#!/usr/bin/env python3
# core/fetch/service.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
fetch.py - deterministic OA full-text fetcher (per reference).

For a reference with a DOI and a non-paywalled OA status, ask deterministic
sources for candidate PDF URLs, download the first viable one, extract its text,
and store the parsed text in the run.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Internal imports (core.fetch.* sub-modules and resolve)
# ---------------------------------------------------------------------------

if not __package__:
    _REPOSITORY_ROOT = str(Path(__file__).resolve().parents[2])
    _SCRIPT_DIRECTORY = str(Path(__file__).resolve().parent)
    # ``queue.py`` is a Fetch module.  Leaving this script directory first would
    # shadow the standard-library ``queue`` needed by concurrent.futures.
    sys.path = [path for path in sys.path if path != _SCRIPT_DIRECTORY]
    if _REPOSITORY_ROOT not in sys.path:
        sys.path.insert(0, _REPOSITORY_ROOT)

from core.fetch.storage import fetch_cache as _fetch_cache
from core.fetch.extraction import fetch_html as _fetch_html
from core.fetch import queue as _fetch_pipeline
from core.fetch import hosts as _fetch_hosts
from core.fetch.fallbacks import wayback as _wayback
from core.fetch.fallbacks import perma as _perma
from core.fetch.fallbacks import internet_archive_items as _internet_archive_items
from core.resolve import provider_config as _provider_config
from core.fetch.extraction import pdf as _pdf
from core.fetch.storage import fetch_store as _fetch_store
from core.resolve import sources as _sources
from core.resolve import providers as _provider_registry
from core.infra import perf as _perf

# http.py
from core.fetch.transport.http import (
    FetchAdmissionDeferred,
    TIMEOUT_API,
    TRACE_BODY_HEAD_LIMIT,
    TRACE_HEADER_VALUE_LIMIT,
    TRACE_HEADER_EXCLUDE,
    _body_head_text,
    _body_looks_html,
    _challenge_markers,
    _download,
    _fetch_url,
    _get,
    _response_headers_snapshot,
    _retry_after_seconds,
)

# refdata.py
from core.fetch.refdata import (
    _effective_fetch_ref,
    _extract_doi_from_resolve,
    _extract_title_from_resolve,
    _extract_url_from_resolve,
    _extract_year_from_resolve,
    _host,
    _is_doi_url,
    _kind_from_url,
    _looks_pdf_url,
    _metadata_link_items,
    _metadata_urls,
    _normalize_doi,
    _origin_for_method,
    _title_key,
)

# hosts.py
from core.fetch.hosts import (
    DEFAULT_FETCH_BUDGET_S,
    DEFAULT_FETCH_CANDIDATE_WORKERS,
    DEFAULT_FETCH_HOST_CONCURRENCY,
    DEFAULT_FETCH_HOST_MIN_INTERVAL,
    DEFAULT_TIMEOUT_PDF,
    ENV_FETCH_BUDGET,
    ENV_FETCH_CANDIDATE_WORKERS,
    ENV_FETCH_HOST_CONCURRENCY,
    ENV_FETCH_HOST_MIN_INTERVAL,
    ENV_FETCH_PDF_TIMEOUT,
    ENV_OA_ALTERNATES,
    MAX_FETCH_CANDIDATES,
    MAX_OA_ALTERNATE_CANDIDATES,
    TIMEOUT_PDF,
    _candidate_worker_count,
    _challenge_prone_host,
    _citation_declares_preprint,
    _fetch_budget_seconds,
    _oa_alternates_enabled,
    _pdf_timeout,
    _preprint_marker_config,
    _shared_host_limiter,
    _trusted_fetch_host,
    fetch_host_concurrency_limit,
    fetch_host_min_interval,
    fetch_provider_status_rows,
)

# candidates.py
from core.fetch.candidates import (
    _STAGE_STATUS_RANK,
    _candidate_priority,
    _candidate_specs,
    _candidate_urls,
    _finalize_specs,
    _merge_stage_results,
    _method_priority,
    _oa_alternate_queue,
    _preprint_resolver_specs,
    _provider_candidate_items_from_rows,
    _provider_candidate_rows,
    _provider_direct_text_items,
    _provider_direct_text_rows,
    _provider_get_fn,
    _provider_landing_to_pdf,
    _provider_pdf_url_from_doi,
    _with_provider_callback_context,
    _split_oa_fallback_specs,
)


# validate.py
from core.fetch.extraction.validate import _html_fulltext_ok, _text_ok


# ---------------------------------------------------------------------------
# HTML classification
# ---------------------------------------------------------------------------

from core.fetch.extraction.html_classification import (
    classify_html_content,
    _extract_page_text,
)

# ---------------------------------------------------------------------------
# Orchestration (core/fetch/orchestration/): the names below are re-exported so
# this module stays the public Fetch entry point.  Orchestration code looks the
# patchable ones up on this module at call time (``facade.service_module``).
# ---------------------------------------------------------------------------

from core.fetch.orchestration.archive_circuit import (
    _archive_circuit_deferred,
    _archive_circuit_fetch_url,
)
from core.fetch.orchestration.evidence_binding import _resolve_with_evidence_payload
from core.fetch.orchestration.frozen import (
    _fetch_frozen_candidate,
    _search_web_after_retries,
    _frozen_fetch_context,
)
from core.fetch.orchestration.html_adapters import (
    _abstract_corroborate,
    _decode_html,
    _decode_textual_body,
    _extract_abstract_text,
    _identity_corroboration_text,
    _is_challenge_html,
    _is_challenge_url,
    _is_paywalled_html,
    _landing_identity_profile,
    _meta_map,
    _store_if_new_abstract,
)
from core.fetch.orchestration.deadlines import (
    _preprint_fallback_eligible,
    _primary_stage_deadline,
)
from core.fetch.orchestration.pipeline_deps import (
    _enqueue_landing_candidates,
    _pipeline_deps,
    new_fetch_run_context,
)
from core.fetch.orchestration.fulltext_impl import _fetch_fulltext_impl
from core.fetch.orchestration.stall_diagnostic import (
    _FETCH_STALL_DIAGNOSTIC_GRACE_S,
    _FETCH_STALL_DIAGNOSTIC_MIN_DELAY_S,
    _fetch_stall_diagnostic_delay,
    arm_stall_diagnostic,
    disarm_stall_diagnostic,
)
from core.fetch.orchestration.store_adapters import (
    _arxiv_version_callback_kwargs,
    _arxiv_version_get_callback,
    _trusted_springer_jats_identity_extract,
    _try_store_fulltext,
)
from core.fetch.orchestration.trace_records import (
    _record_internet_archive_items_event,
    _record_wayback_skip,
    _with_fetch_trace,
)


def fetch_fulltext(
    ref: dict,
    run_dir: str,
    resolve_result: dict,
    mailto: str | None = None,
    fetch_context=None,
    evidence_payload: dict | None = None,
    queue_persistence_hooks: _fetch_pipeline.FetchQueuePersistenceHooks | None = None,
    deadline: float | None = None,
) -> dict:
    """Fetch and store the OA full text for a single reference.

    Status values:
      already_stored - fulltext already in manifest
      skipped        - no fetchable identifier/URL, or fulltext_exists=False
      not_found      - no deterministic OA URL
      download_error - HTTP download failed for all candidates
      quality_error  - a PDF downloaded but extracted text was below threshold
      ocr_needed     - a PDF was parked in the OCR queue (OCR backends are available)
      ocr_backend_unavailable - a PDF was parked in the OCR queue (no OCR backends
                               installed; retryable degradation, not an accusation)
      wrong_document - a PDF/HTML was readable enough to inspect but identified as a different work
      identity_mismatch - a candidate text was fetched but did not match the cited source
      metadata_only - only a metadata landing page was reachable (no abstract/full text)
      abstract_only  - the source itself is abstract-only (no full text exists)
      abstract_fallback - only an abstract was reachable, but a fuller text may exist
      stored         - downloaded, extracted, and stored successfully
    """
    with _perf.span("fetch", ref.get("id")):
        started_at = time.monotonic()
        configured_budget = _fetch_budget_seconds()
        effective_deadline = deadline
        if effective_deadline is None and configured_budget > 0:
            effective_deadline = started_at + configured_budget
        capture_finished, timer = arm_stall_diagnostic(
            ref=ref,
            run_dir=run_dir,
            started_at=started_at,
            deadline=deadline,
            configured_budget=configured_budget,
            effective_deadline=effective_deadline,
        )
        try:
            return _fetch_fulltext_impl(
                ref,
                run_dir,
                resolve_result,
                mailto,
                fetch_context,
                evidence_payload,
                queue_persistence_hooks=queue_persistence_hooks,
                deadline=deadline,
            )
        finally:
            disarm_stall_diagnostic(capture_finished, timer)


def main():
    from core.app.runtime.fetch_audit import _record_fetch_attempts
    from core.infra.db import RunRepository

    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="run directory (runs/<ts>)")
    ap.add_argument("--ref-id", required=True, help="reference id from the run database")
    ap.add_argument(
        "--mailto",
        help="contact email for Unpaywall (or CITATION_VERIFIER_MAILTO env)",
    )
    args = ap.parse_args()

    repo = RunRepository.open_readonly(args.run)
    try:
        matches = [
            ref for ref in repo.effective_parse_payload().get("references", [])
            if ref.get("id") == args.ref_id
        ]
        resolve_result = repo.resolve_payload_map().get(args.ref_id)
    finally:
        repo.close()
    if len(matches) != 1:
        raise SystemExit(
            f"reference {args.ref_id!r} is not present exactly once in the run"
        )
    if not isinstance(resolve_result, dict):
        raise SystemExit(f"reference {args.ref_id!r} has no persisted resolve result")
    ref = matches[0]
    result = fetch_fulltext(
        ref,
        args.run,
        resolve_result,
        mailto=args.mailto or os.environ.get("CITATION_VERIFIER_MAILTO"),
    )
    _record_fetch_attempts(args.run, args.ref_id, result, resolve_result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
