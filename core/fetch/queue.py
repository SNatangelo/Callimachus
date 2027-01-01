#!/usr/bin/env python3
# core/fetch/queue.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Queue-processing pipeline for deterministic source fetches."""

from __future__ import annotations

import math
import time

from concurrent.futures import ThreadPoolExecutor

try:
    from core.resolve import sources as _sources
    from core.infra import perf as _perf
    from core.fetch import hosts as _hosts
except ImportError:
    import sources as _sources
    import perf as _perf
    import hosts as _hosts

from core.fetch.storage import web_revalidation as _web_revalidation
from core.fetch.handlers import web_located as _web_located
from core.fetch.handlers.contracts import (  # noqa: F401
    CandidateRequest,
    FetchPipelineDeps,
    FetchQueuePersistenceHooks,
    _candidate_context,
    _failure,
    _trace_attempt,
)
from core.fetch.handlers.auto_ocr import (  # noqa: F401
    AUTO_OCR_MAX_PAGES,
    ENV_AUTO_OCR_MAX_PAGES,
    _auto_ocr_enabled,
    _auto_ocr_page_limit,
    _automatic_ocr_limit_reason,
    _maybe_auto_ocr,
    _maybe_retry_identity_with_ocr,
    _ocr_backends_available,
)
from core.fetch.handlers.rejections import (  # noqa: F401
    _PDF_CONTENT_TYPES,
    _content_decoding_rejection,
    _is_access_denied_status,
    _looks_meaningful_low_text,
    _low_quality_verdict_earned,
    _low_quality_wrong_document,
    _pdf_response_rejection,
    _provider_auth_unavailable,
    _reject_pdf_response,
    _suspicious_text_identity_fail,
    _title_after_reference_marker,
    _transport_request_failure,
)
from core.fetch.handlers.pdf_parsing import (  # noqa: F401
    _aggregate_parser_identity,
    _extract_pdf_text,
    _retry_pdf_parser_variants,
)
from core.fetch.handlers.textual import (  # noqa: F401
    _abstract_fetch_status,
    _abstract_identity_ok,
    _html_library_metadata,
    _is_soft_dead_link_redirect,
    _maybe_handle_textual_response,
    _metadata_shell_abstract_ok,
    _redirect_route,
)
from core.fetch.handlers.pdf_candidate import (  # noqa: F401
    _handle_pdf_candidate,
)
from core.fetch.handlers.document_candidate import (  # noqa: F401
    _handle_document_candidate,
)


def _handle_cran_archive_candidate(**kwargs) -> dict:
    """Extract the one audited PDF from a versioned CRAN source archive."""
    candidate = kwargs["candidate"]
    fetched = kwargs["fetched"]
    failures = kwargs["failures"]
    method = candidate["method"]
    url = candidate["url"]
    if not fetched:
        failures.append(_failure(method, url, "download failed"))
        return {"return": None, "attempt": {"outcome": "download_failed", "reason": "download failed"}}
    transport_failure = _transport_request_failure(method, url, fetched)
    if transport_failure is not None:
        failures.append(transport_failure["failure"])
        return {"return": None, "attempt": transport_failure["attempt"]}
    status = fetched.get("status")
    final_url = fetched.get("url") or url
    if not isinstance(status, int) or not 200 <= status < 300:
        failures.append(_failure(method, final_url, "CRAN archive response was not a successful 2xx response", status=status))
        return {"return": None, "attempt": {"outcome": "http_non_success", "reason": "CRAN archive response was not a successful 2xx response"}}
    try:
        from core.fetch.extraction.cran_archive import CranArchiveError, extract_vegan_2_5_3_archive
    except ImportError:
        from extraction.cran_archive import CranArchiveError, extract_vegan_2_5_3_archive
    try:
        pdf_bytes, description = extract_vegan_2_5_3_archive(fetched.get("body") or b"")
    except CranArchiveError as exc:
        failures.append(_failure(method, final_url, str(exc), reason_code=exc.code))
        return {"return": None, "attempt": {"outcome": exc.code, "reason": str(exc), "reason_code": exc.code}}
    pdf_candidate = dict(candidate, kind="pdf", content_type="application/pdf")
    pdf_fetched = dict(fetched, body=pdf_bytes, content_type="application/pdf")
    identity_extract_prefix = "\n".join(
        f"{key}: {value}" for key, value in description.items()
    )
    return _handle_pdf_candidate(candidate=pdf_candidate, fetched=pdf_fetched, **{
        key: value for key, value in kwargs.items() if key not in {"candidate", "fetched"}
    }, identity_extract_prefix=identity_extract_prefix)


def prepare_candidate_request(deps: FetchPipelineDeps, candidate: dict) -> CandidateRequest | None:
    """Build both the GET and its deduplication inputs from one settings bundle."""
    kind = candidate.get("kind")
    headers_extra = (
        deps.candidate_headers(candidate)
        if callable(deps.candidate_headers) else None
    )
    # None means the provider does not require headers. An empty mapping
    # means it owns the candidate but cannot authorize the request.
    if headers_extra == {}:
        return None
    accept = (
        "application/pdf,text/html,application/xhtml+xml;q=0.9,*/*;q=0.8" if kind == "pdf" else
        "application/gzip,application/x-gzip,application/octet-stream;q=0.9,*/*;q=0.8" if kind == "cran_archive" else
        "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8"
    )
    options = {
        "accept": accept,
        "profile": "pdf" if kind == "pdf" else "document",
        "strategy": candidate.get("strategy") or candidate.get("method") or "auto",
        "referer": candidate.get("referer"),
    }
    if headers_extra is not None:
        options["headers_extra"] = headers_extra
    return CandidateRequest(candidate["url"], options)


def _candidate_request(deps: FetchPipelineDeps, candidate: dict) -> CandidateRequest | None:
    prepare = getattr(deps, "prepare_candidate_request", None)
    return (
        prepare(candidate) if prepare is not None
        else prepare_candidate_request(deps, candidate)
    )


def _fetch_candidate(deps: FetchPipelineDeps, candidate: dict) -> dict:
    request = _candidate_request(deps, candidate)
    if request is None:
        return {
            "candidate": candidate,
            "fetched": {
                "status": None,
                "url": candidate["url"],
                "body": b"",
                "provider_auth_unavailable": True,
            },
        }
    try:
        fetched = deps.fetch_url(request.url, **request.options)
    except Exception as exc:
        try:
            from core.fetch.transport.http import FetchAdmissionDeferred
        except ImportError:
            from http import FetchAdmissionDeferred
        if not isinstance(exc, FetchAdmissionDeferred):
            raise
        return {
            "candidate": candidate,
            "fetched": {
                "fetch_deferred": True,
                "deferred_host": exc.host,
                "deferred_until": exc.not_before,
                "deferred_wait_seconds": exc.wait_seconds,
                "deferred_reason_code": getattr(exc, "reason_code", "host_cooldown"),
            },
        }
    return {"candidate": candidate, "fetched": fetched}


def _prefetch_batch(
    deps: FetchPipelineDeps, batch: list[dict], candidate_workers: int
) -> list[dict]:
    workers = max(1, min(candidate_workers, len(batch)))
    if workers <= 1:
        return [_fetch_candidate(deps, candidate) for candidate in batch]
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_fetch_candidate, deps, candidate) for candidate in batch]
        return [future.result() for future in futures]


def process_queue(
    *,
    ref: dict,
    run_dir: str,
    resolve_result: dict,
    queue: list[dict],
    seen: set[str],
    tmp_path: str,
    max_fetch_candidates: int,
    candidate_workers: int,
    deps: FetchPipelineDeps,
    trace: dict | None = None,
    deadline: float | None = None,
    stage: str | None = None,
    persistence_hooks: FetchQueuePersistenceHooks | None = None,
    replay_frozen_candidate_ids: list[int] | None = None,
    allow_replay_queue_growth: bool = False,
) -> dict:
    if (
        persistence_hooks is not None
        and replay_frozen_candidate_ids is not None
        and not allow_replay_queue_growth
    ):
        raise ValueError("queue persistence hooks and replay IDs are mutually exclusive")
    if persistence_hooks is not None and stage is None:
        raise ValueError("stage is required with queue persistence hooks")

    frozen_candidate_ids: list[int] | None = None
    frozen_candidate_segments: list[tuple[int, int]] = []
    if replay_frozen_candidate_ids is not None:
        if (
            not isinstance(replay_frozen_candidate_ids, list)
            or len(replay_frozen_candidate_ids) != len(queue)
            or any(type(candidate_id) is not int or candidate_id <= 0 for candidate_id in replay_frozen_candidate_ids)
            or len(set(replay_frozen_candidate_ids)) != len(replay_frozen_candidate_ids)
        ):
            raise ValueError("invalid replay frozen candidate IDs")
        frozen_candidate_ids = list(replay_frozen_candidate_ids)

    def _scheduled_batch_index(
        queue_index: int,
        *,
        first_batch_index: int,
        batch_start_index: int,
        first_batch_capacity: int,
    ) -> int:
        first_batch_end = batch_start_index + first_batch_capacity
        if queue_index < first_batch_end:
            return first_batch_index
        return first_batch_index + 1 + (
            (queue_index - first_batch_end) // max(1, candidate_workers)
        )

    def _freeze_segment(
        start: int,
        end: int,
        *,
        first_batch_index: int,
        batch_start_index: int,
        first_batch_capacity: int,
    ) -> list[int]:
        assert persistence_hooks is not None
        records = []
        for queue_index in range(start, end):
            record = dict(queue[queue_index])
            record["queue_index"] = queue_index
            record["batch_index"] = _scheduled_batch_index(
                queue_index,
                first_batch_index=first_batch_index,
                batch_start_index=batch_start_index,
                first_batch_capacity=first_batch_capacity,
            )
            records.append(record)
        candidate_ids = persistence_hooks.freeze_stage_segment(stage, records)
        if (
            not isinstance(candidate_ids, list)
            or len(candidate_ids) != len(records)
            or any(type(candidate_id) is not int or candidate_id <= 0 for candidate_id in candidate_ids)
            or len(set(candidate_ids)) != len(candidate_ids)
        ):
            raise ValueError("invalid frozen candidate IDs")
        return candidate_ids

    if persistence_hooks is not None and frozen_candidate_ids is None:
        frozen_candidate_ids = _freeze_segment(
            0,
            len(queue),
            first_batch_index=0,
            batch_start_index=0,
            first_batch_capacity=1,
        )
        frozen_candidate_segments.append((0, len(frozen_candidate_ids)))

    def _admit_batch_segments(start: int, end: int) -> None:
        assert persistence_hooks is not None
        assert frozen_candidate_ids is not None
        for segment_start, segment_end in frozen_candidate_segments:
            admitted_start = max(start, segment_start)
            admitted_end = min(end, segment_end)
            if admitted_start < admitted_end:
                persistence_hooks.admit_batch(
                    frozen_candidate_ids[admitted_start:admitted_end]
                )

    def _frozen_candidate_id(queue_index: int) -> int | None:
        if frozen_candidate_ids is None:
            return None
        if not 0 <= queue_index < len(frozen_candidate_ids):
            raise RuntimeError("frozen candidate ID alignment is invalid")
        candidate_id = frozen_candidate_ids[queue_index]
        if type(candidate_id) is not int or candidate_id <= 0:
            raise RuntimeError("frozen candidate ID alignment is invalid")
        return candidate_id

    failures = []
    abstract_entry = None
    abstract_reason = None
    abstract_metadata = None
    abstract_method = None
    last_identity = None
    metadata_shell = None
    earliest_deferred = None
    # Resolver OA status is declared metadata, not an observation made by this
    # fetch run. Only an encountered paywall page may produce this outcome.
    paywalled_seen = False

    idx = 0
    next_batch_index = 0
    next_batch_capacity = 1
    while idx < len(queue) and idx < max_fetch_candidates:
        batch_index = next_batch_index
        if deadline is not None and time.monotonic() > deadline:
            # Per-reference wall-clock budget expired mid-stage. Stop starting
            # new batches — a batch already in flight (network I/O runs inside
            # the worker pool below) is left to finish, but nothing further is
            # attempted. Record the untried tail so the trace explains the gap
            # rather than looking like a silent drop.
            remaining_end = min(len(queue), max_fetch_candidates)
            for offset, candidate in enumerate(queue[idx:remaining_end]):
                _trace_attempt(
                    trace,
                    queue_index=idx + offset,
                    batch_index=_scheduled_batch_index(
                        idx + offset,
                        first_batch_index=next_batch_index,
                        batch_start_index=idx,
                        first_batch_capacity=next_batch_capacity,
                    ),
                    candidate=candidate,
                    fetched=None,
                    outcome="deadline_exceeded",
                    reason="per-reference fetch deadline exceeded before this candidate could be attempted",
                    frozen_candidate_id=_frozen_candidate_id(idx + offset),
                )
            break
        batch_start = idx
        batch_size = next_batch_capacity
        batch_end = min(len(queue), max_fetch_candidates, idx + batch_size)
        batch = queue[batch_start:batch_end]
        if trace is not None:
            trace.setdefault("batches", []).append(
                {
                    "batch_index": batch_index,
                    "start": batch_start,
                    "end": batch_end,
                    "candidate_count": len(batch),
                    "candidate_urls": [item.get("url") for item in batch],
                }
            )
        if persistence_hooks is not None:
            _admit_batch_segments(batch_start, batch_end)
        prefetched = _prefetch_batch(deps, batch, candidate_workers)
        idx = batch_end
        next_batch_index = batch_index + 1
        next_batch_capacity = max(1, candidate_workers)
        for offset, item in enumerate(prefetched):
            candidate = item["candidate"]
            fetched = item["fetched"]
            queue_index = batch_start + offset
            # A received 429 is an audited physical request, but its retry is
            # governed by the limiter's authoritative deadline.  Keep the
            # candidate pending instead of letting the generic failure path
            # terminally classify it as download_error.
            if isinstance(fetched, dict) and fetched.get("status") == 429:
                host, until = _hosts.answered_429_cooldown(candidate.get("url"), fetched)
                _trace_attempt(
                    trace,
                    queue_index=queue_index,
                    batch_index=batch_index,
                    candidate=candidate,
                    fetched=fetched,
                    outcome="rate_limit_deferred",
                    reason="HTTP 429; candidate requeued at limiter cooldown expiry",
                    reason_code="rate_limit_response",
                    frozen_candidate_id=_frozen_candidate_id(queue_index),
                )
                deferred_result = {
                    "status": "rate_limit_deferred",
                    "method": candidate.get("method") or "auto",
                    "reason": "HTTP 429; candidate requeued at limiter cooldown expiry",
                    "deferred_host": host,
                    "deferred_until": until,
                }
                if earliest_deferred is None or until < earliest_deferred["deferred_until"]:
                    earliest_deferred = deferred_result
                continue
            if isinstance(fetched, dict) and fetched.get("fetch_deferred"):
                deferred_host = fetched.get("deferred_host")
                deferred_until = fetched.get("deferred_until")
                deferred_reason_code = fetched.get("deferred_reason_code", "host_cooldown")
                if (
                    not isinstance(deferred_host, str)
                    or not deferred_host
                    or not isinstance(deferred_until, (int, float))
                    or isinstance(deferred_until, bool)
                    or not math.isfinite(deferred_until)
                ):
                    raise ValueError("invalid fetch candidate admission deferral")
                if deferred_reason_code == "archive_circuit_open":
                    _trace_attempt(
                        trace, queue_index=queue_index, batch_index=batch_index,
                        candidate=candidate, fetched=None, outcome="skipped",
                        reason="Archive.org circuit is open for this Fetch run",
                        reason_code=deferred_reason_code,
                        frozen_candidate_id=_frozen_candidate_id(queue_index),
                    )
                    continue
                _trace_attempt(
                    trace,
                    queue_index=queue_index,
                    batch_index=batch_index,
                    candidate=candidate,
                    fetched=None,
                    outcome="rate_limit_deferred",
                    reason=(
                        "host cooldown deferred this candidate until "
                        f"{deferred_host} not-before {deferred_until:g}"
                    ),
                    reason_code="host_cooldown",
                    frozen_candidate_id=_frozen_candidate_id(queue_index),
                )
                deferred_result = {
                    "status": "rate_limit_deferred",
                    "method": candidate.get("method") or "auto",
                    "reason": "host cooldown deferred candidate admission",
                    "deferred_host": deferred_host,
                    "deferred_until": deferred_until,
                }
                if (
                    earliest_deferred is None
                    or deferred_until < earliest_deferred["deferred_until"]
                ):
                    earliest_deferred = deferred_result
                continue
            if isinstance(fetched, dict) and fetched.get("signed_url_expired"):
                expires_at = fetched.get("signed_url_expires_at") or "an unknown time"
                _trace_attempt(
                    trace,
                    queue_index=queue_index,
                    batch_index=batch_index,
                    candidate=candidate,
                    fetched=None,
                    outcome="skipped",
                    reason=f"signed URL expired at {expires_at}; request not sent",
                    reason_code="signed_url_expired",
                    frozen_candidate_id=_frozen_candidate_id(queue_index),
                )
                continue
            queue_length_before_handle = len(queue)
            kind = candidate.get("kind")
            web_located = _web_located.is_web_located(candidate)
            handler_deps = _web_located.guard_deps(deps) if web_located else deps
            if kind == "pdf":
                handled = _handle_pdf_candidate(
                    deps=handler_deps,
                    ref=ref,
                    run_dir=run_dir,
                    resolve_result=resolve_result,
                    queue=queue,
                    seen=seen,
                    failures=failures,
                    candidate=candidate,
                    fetched=fetched,
                    tmp_path=tmp_path,
                )
            elif kind == "cran_archive":
                handled = _handle_cran_archive_candidate(
                    deps=handler_deps,
                    ref=ref,
                    run_dir=run_dir,
                    resolve_result=resolve_result,
                    queue=queue,
                    seen=seen,
                    failures=failures,
                    candidate=candidate,
                    fetched=fetched,
                    tmp_path=tmp_path,
                )
            else:
                handled = _handle_document_candidate(
                    deps=handler_deps,
                    ref=ref,
                    run_dir=run_dir,
                    resolve_result=resolve_result,
                    queue=queue,
                    seen=seen,
                    failures=failures,
                    candidate=candidate,
                    fetched=fetched,
                    tmp_path=tmp_path,
                )

            if web_located:
                handled = _web_located.guard_handled(handled)
                _web_located.mark_children(queue, queue_length_before_handle)
            if len(queue) < queue_length_before_handle:
                raise RuntimeError("candidate handler removed queue entries")
            if persistence_hooks is not None and len(queue) > queue_length_before_handle:
                assert frozen_candidate_ids is not None
                segment_start = len(frozen_candidate_ids)
                frozen_candidate_ids.extend(_freeze_segment(
                    queue_length_before_handle,
                    len(queue),
                    first_batch_index=next_batch_index,
                    batch_start_index=idx,
                    first_batch_capacity=next_batch_capacity,
                ))
                frozen_candidate_segments.append((segment_start, len(frozen_candidate_ids)))
            if (
                replay_frozen_candidate_ids is not None
                and len(queue) != queue_length_before_handle
                and not allow_replay_queue_growth
            ):
                raise RuntimeError("frozen replay candidate attempted queue growth")
            attempt = handled.get("attempt", {})
            if candidate.get("method") == _web_revalidation.STRATEGY:
                attempt = _web_revalidation.after_candidate(
                    run_dir, ref, lambda: _candidate_request(deps, candidate), fetched, handled)
            _trace_attempt(
                trace,
                queue_index=queue_index,
                batch_index=batch_index,
                candidate=candidate,
                fetched=fetched,
                frozen_candidate_id=_frozen_candidate_id(queue_index),
                **attempt,
            )

            landing_deferred = handled.get("landing_deferred")
            if landing_deferred is not None:
                deferred_host = landing_deferred.get("deferred_host") if isinstance(landing_deferred, dict) else None
                deferred_until = landing_deferred.get("deferred_until") if isinstance(landing_deferred, dict) else None
                if (
                    not isinstance(deferred_host, str)
                    or not deferred_host
                    or not isinstance(deferred_until, (int, float))
                    or isinstance(deferred_until, bool)
                    or not math.isfinite(deferred_until)
                ):
                    raise ValueError("invalid provider landing admission deferral")
                deferred_result = {
                    "status": "rate_limit_deferred",
                    "method": candidate.get("method") or "auto",
                    "reason": "provider landing expansion admission deferred",
                    "deferred_host": deferred_host,
                    "deferred_until": deferred_until,
                }
                if (
                    earliest_deferred is None
                    or deferred_until < earliest_deferred["deferred_until"]
                ):
                    earliest_deferred = deferred_result

            paywalled_seen = paywalled_seen or bool(handled.get("paywalled"))
            if handled.get("abstract_entry") is not None:
                abstract_entry = handled["abstract_entry"]
                abstract_reason = handled.get("abstract_reason")
                abstract_metadata = handled.get("abstract_metadata")
                abstract_method = handled.get("abstract_method")
            if handled.get("last_identity") is not None:
                last_identity = handled["last_identity"]
            if handled.get("metadata_shell") is not None and metadata_shell is None:
                metadata_shell = handled["metadata_shell"]
            if handled.get("return") is not None:
                # The complete admitted batch was already fetched concurrently.  Do not
                # run tail handlers after an earlier candidate satisfies the request,
                # but retain the response facts for every request that was issued.
                for tail_offset, tail_item in enumerate(prefetched[offset + 1:], start=offset + 1):
                    tail_candidate = tail_item["candidate"]
                    tail_fetched = tail_item["fetched"]
                    tail_queue_index = batch_start + tail_offset
                    if isinstance(tail_fetched, dict) and tail_fetched.get("signed_url_expired"):
                        expires_at = tail_fetched.get("signed_url_expires_at") or "an unknown time"
                        _trace_attempt(
                            trace,
                            queue_index=tail_queue_index,
                            batch_index=batch_index,
                            candidate=tail_candidate,
                            fetched=None,
                            outcome="skipped",
                            reason=f"signed URL expired at {expires_at}; request not sent",
                            reason_code="signed_url_expired",
                            frozen_candidate_id=_frozen_candidate_id(tail_queue_index),
                        )
                    else:
                        _trace_attempt(
                            trace,
                            queue_index=tail_queue_index,
                            batch_index=batch_index,
                            candidate=tail_candidate,
                            fetched=tail_fetched,
                            outcome="prefetched_not_processed",
                            reason="an earlier candidate in the prefetched batch satisfied the fetch",
                            frozen_candidate_id=_frozen_candidate_id(tail_queue_index),
                        )
                return handled["return"]
    if earliest_deferred is not None:
        earliest_deferred["failures"] = failures
        return earliest_deferred
    if abstract_entry:
        result = {
            "status": _abstract_fetch_status(resolve_result),
            "stored_as": abstract_entry.get("stored_as"),
            # Name the candidate the abstract actually came from. "landing" is the
            # right word for a publisher page read live, but a fallback stage reads
            # something else entirely — an archived snapshot, say — and a report that
            # says "landing" there misstates what was verified. Falls back to the
            # generic label only when no candidate recorded its method.
            "method": abstract_method or "landing",
            "reason": abstract_reason or "only abstract was deterministically reachable",
            "failures": failures,
        }
        for key, value in (abstract_metadata or {}).items():
            if value not in (None, [], ""):
                result[key] = value
        if paywalled_seen:
            result["paywalled"] = True
        return result
    if last_identity:
        last_identity["failures"] = failures
        return last_identity
    if metadata_shell:
        return {
            "status": "metadata_only",
            "method": metadata_shell.get("method") or "landing",
            "reason": metadata_shell.get("reason")
            or "only a metadata landing page was deterministically reachable",
            "url": metadata_shell.get("url"),
            "has_pdf_link": metadata_shell.get("has_pdf_link"),
            "shell_markers": metadata_shell.get("shell_markers"),
            "failures": failures,
        }
    if paywalled_seen:
        return {
            "status": _abstract_fetch_status(resolve_result) if resolve_result.get("abstract") else "skipped",
            "method": "landing",
            "reason": "full text appears paywalled; no open-access full text was retrievable",
            "failures": failures,
        }
    return {
        "status": "download_error" if failures else "not_found",
        "method": "auto",
        "reason": "no candidate yielded a corroborated full text",
        "failures": failures,
    }
