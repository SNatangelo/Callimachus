#!/usr/bin/env python3
# core/fetch/orchestration/fulltext_impl.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Per-reference Fetch implementation, moved verbatim out of core.fetch.service.

Names that tests patch on ``core.fetch.service`` are read through ``_svc`` (the
live service module, resolved when the function runs), so every patch stays
effective exactly as when this function lived in that module.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
import threading
import time
import urllib.parse
from dataclasses import replace

from core.fetch import queue as _fetch_pipeline
from core.fetch.orchestration.facade import service_module
from core.fetch.orchestration.web_locate_stage import run_web_locate_stage
from core.shared.url_text import without_unreadable_url


def _fetch_fulltext_impl(
    ref: dict,
    run_dir: str,
    resolve_result: dict,
    mailto: str | None = None,
    fetch_context=None,
    evidence_payload: dict | None = None,
    queue_persistence_hooks: _fetch_pipeline.FetchQueuePersistenceHooks | None = None,
    deadline: float | None = None,
) -> dict:
    _svc = service_module()
    resolve_result = _svc._resolve_with_evidence_payload(
        resolve_result, evidence_payload, reference=ref,
    )
    rid = ref["id"]
    email = mailto or os.environ.get("CITATION_VERIFIER_MAILTO")
    trace = {
        "provider_status": _svc.fetch_provider_status_rows(email),
        "direct_text": {"providers": [], "attempts": []},
        "candidate_generation": {
            "metadata_links": [],
            "provider_candidates": [],
            "reference_url": ref.get("url"),
            "doi_landing": None,
            "final_queue": [],
        },
        "execution": {
            "candidate_workers": _svc._candidate_worker_count(),
            "batches": [],
            "attempts": [],
        },
    }

    man = _svc._sources.load_manifest(run_dir)
    existing = [
        e
        for e in man.get("entries", [])
        if e.get("ref_id") == rid and e.get("tier") == "fulltext"
    ]
    if existing:
        existing_url = str(ref.get("url") or "").strip()
        if not existing_url:
            doi = _svc._normalize_doi(ref.get("doi"))
            existing_url = (
                f"https://doi.org/{urllib.parse.quote(doi, safe='')}"
                if doi else "urn:callimachus:wayback:no-source-url"
            )
        _svc._record_wayback_skip(
            trace,
            url=existing_url,
            kind=_svc._kind_from_url(existing_url),
            reason="full text already registered; Wayback snapshot request not sent",
            reason_code="already_stored",
        )
        return _svc._with_fetch_trace({
            "status": "already_stored",
            "stored_as": existing[0].get("stored_as"),
            "method": "cached",
            "reason": "fulltext already registered in manifest",
        }, trace)

    raw_ref_url = str(ref.get("url") or "").strip()
    auxiliary_links = [
        item for item in (resolve_result.get("auxiliary_fulltext_links") or [])
        if isinstance(item, dict) and item.get("url")
    ]
    cited_ref = dict(ref or {})
    discovery_ref = _svc._effective_fetch_ref(ref, resolve_result)
    doi = discovery_ref.get("doi")
    ref_url = discovery_ref.get("url")

    fulltext_exists = resolve_result.get("fulltext_exists", "unknown")
    availability = resolve_result.get("fulltext_availability") or {}
    unavailable_for_work = (
        availability.get("status") == "not_available"
        and availability.get("scope") == "work"
    )
    unscoped_work_negative = fulltext_exists is False and not availability
    primary_fetchable = any(
        isinstance(item, dict)
        and item.get("url")
        and not _svc._is_doi_url(item.get("url"))
        for item in (resolve_result.get("fulltext_links") or [])
    )
    contradictory_candidate = bool(raw_ref_url or auxiliary_links or primary_fetchable)
    if (unavailable_for_work or unscoped_work_negative) and not contradictory_candidate:
        return _svc._with_fetch_trace({
            "status": "skipped",
            "method": None,
            "reason": "work-scoped availability says no full text exists",
        }, trace)
    fetch_context = fetch_context or _svc.new_fetch_run_context()
    # Resolve-inline and the later fetch phase create separate in-memory
    # contexts.  Attach both to the run-scoped response cache so an inconclusive
    # identity check can be reparsed without downloading the same bytes again.
    attach_run = getattr(fetch_context, "attach_run", None)
    if callable(attach_run):
        attach_run(run_dir)
    _budget = _svc._fetch_budget_seconds()
    _started_at = time.monotonic()
    _deadline = deadline if deadline is not None else (
        _started_at + _budget if _budget > 0 else None
    )
    arxiv_version_get = _svc._arxiv_version_get_callback(
        run_dir=run_dir,
        ref_id=rid,
        fetch_context=fetch_context,
        deadline=_deadline,
    )
    cited_is_preprint = _svc._citation_declares_preprint(cited_ref, resolve_result)
    cited_arxiv_id = None
    if cited_is_preprint:
        structured_arxiv_ids, textual_arxiv_ids = (
            _svc._sources._arxiv_citation_identifier_scope(without_unreadable_url(cited_ref))
        )
        for value in (cited_ref.get("doi"), without_unreadable_url(cited_ref).get("url")):
            cited_arxiv_id = _svc._fetch_store._arxiv_id(value)
            if cited_arxiv_id:
                break
        if not cited_arxiv_id:
            structured_ids = {arxiv_id for arxiv_id, _version in structured_arxiv_ids}
            if len(structured_ids) == 1:
                cited_arxiv_id = next(iter(structured_ids))
            elif not structured_ids and textual_arxiv_ids:
                cited_arxiv_id = textual_arxiv_ids[0][0]
        if not cited_arxiv_id and _svc._citation_declares_preprint(cited_ref, {}):
            identity = resolve_result.get("identity")
            identity_value = (
                str(identity.get("value") or "").strip()
                if isinstance(identity, dict) else ""
            )
            identity_state = str(resolve_result.get("identity_state") or "").strip()
            resolved_arxiv_id = _svc._fetch_store._arxiv_id(identity_value)
            if (
                str(resolve_result.get("status") or "").strip().lower() == "resolved"
                and identity_state in {
                    "resolved_strong_declared", "resolved_strong_discovered",
                }
                and isinstance(identity, dict)
                and str(identity.get("scheme") or "").strip().lower() == "arxiv_id"
                and identity.get("is_strong") is True
                and str(identity.get("class_") or "").strip().lower() == "global"
                and resolved_arxiv_id
                and re.fullmatch(
                    rf"{re.escape(resolved_arxiv_id)}(?:v[1-9]\d*)?",
                    identity_value,
                    flags=re.IGNORECASE,
                )
            ):
                cited_arxiv_id = resolved_arxiv_id

    def _is_exact_cited_arxiv_candidate(candidate: dict) -> bool:
        if not cited_arxiv_id:
            return False
        source_url = str(candidate.get("url") or "")
        if _svc._host(source_url) not in {"arxiv.org", "export.arxiv.org"}:
            return False
        source_id = _svc._fetch_store._arxiv_id(source_url)
        if not source_id or source_id.casefold() != cited_arxiv_id.casefold():
            return False
        return _svc._fetch_store._exact_arxiv_source_identity(
            cited_ref,
            resolve_result,
            candidate.get("identity_context"),
            source_url,
        ) == source_id

    cited_arxiv_candidate_skips: set[tuple[str, str]] = set()

    def _filter_unlinked_cited_arxiv_candidates(
        candidates: list[dict], *, direct_text: bool = False,
    ) -> None:
        if not cited_arxiv_id or cited_arxiv_published_relation:
            return
        retained = []
        for candidate in candidates:
            if _is_exact_cited_arxiv_candidate(candidate):
                retained.append(candidate)
                continue
            url = str(candidate.get("url") or "")
            if not url:
                continue
            method = str(candidate.get("method") or "candidate_filter")
            key = (method, url)
            if key not in cited_arxiv_candidate_skips:
                cited_arxiv_candidate_skips.add(key)
                position = {
                    "queue_index": len(trace["execution"]["attempts"]),
                    "batch_index": len(trace["execution"]["batches"]),
                }
                if direct_text:
                    trace["execution"]["attempts"].append({
                        **position,
                        "method": method,
                        "url": url,
                        "kind": "api",
                        "outcome": "skipped",
                        "status": None,
                        "final_url": url,
                        "content_type": "text/plain",
                        "reason_code": "cited_preprint_version_relation_unproven",
                        "reason": (
                            "provider text was retrieved but not stored; version relation "
                            "to the cited arXiv record is unproven"
                        ),
                    })
                else:
                    trace["execution"]["attempts"].append({
                        **position,
                        "method": method,
                        "url": url,
                        "kind": candidate.get("kind") or _svc._kind_from_url(url),
                        "outcome": "skipped",
                        "request": "none",
                        "reason_code": "cited_preprint_version_relation_unproven",
                        "reason": (
                            "candidate does not identify the cited arXiv route and no "
                            "validated arXiv-to-published relation is present; request not sent"
                        ),
                    })
        candidates[:] = retained

    cited_arxiv_published_relation = False
    resolved_identifier = resolve_result.get("resolved_identifier")
    if (
        cited_arxiv_id
        and isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == "crossref:arxiv_published_journal_unit_certificate"
    ):
        from core.resolve.providers import arxiv as arxiv_provider

        cited_arxiv_published_relation = bool(
            arxiv_provider._published_relation_proof_is_valid(
                cited_ref, resolve_result, resolve_result.get("attempts"),
            )
        )

    preprint_fallback_eligible = _svc._preprint_fallback_eligible(discovery_ref, email)
    # A cited preprint is itself the requested record.  Reserve a fallback tail
    # only when an enabled preprint adapter can handle the cited work.
    _primary_deadline = (
        _svc._primary_stage_deadline(_deadline, started_at=_started_at)
        if not cited_is_preprint and preprint_fallback_eligible
        else _deadline
    )
    provider_ref = _svc._with_provider_callback_context(
        discovery_ref, run_dir=run_dir, ref_id=rid, fetch_context=fetch_context,
        cited_ref=cited_ref, deadline=_primary_deadline,
    )
    direct_failures = []
    direct_rows = _svc._provider_direct_text_rows(provider_ref, email)
    discovery_budget_exhausted = bool(
        (_deadline is not None and time.monotonic() > _deadline)
        or getattr(direct_rows, "fetch_budget_exhausted", False)
    )
    trace["direct_text"]["providers"] = [
        {
            "provider": row.get("provider"),
            "status": row.get("status"),
            "item_count": len([item for item in (row.get("items") or []) if isinstance(item, dict)]),
            "error": row.get("error"),
            "reason": row.get("reason"),
            "error_type": row.get("error_type"),
            "error_reason": row.get("error_reason"),
            "retryable": row.get("retryable"),
            "http_status": row.get("http_status"),
            "items": [
                {
                    "method": item.get("method"),
                    "source_ref": item.get("source_ref") or item.get("url"),
                    "extract_method": item.get("extract_method"),
                    "candidate_key": item.get("candidate_key"),
                    "discovery_reason": item.get("discovery_reason"),
                    "chars": len(item.get("text") or ""),
                }
                for item in (row.get("items") or [])
                if isinstance(item, dict)
            ],
        }
        for row in direct_rows
    ]
    direct_items = []
    seen_direct = set()
    for row in direct_rows:
        for item in row.get("items") or []:
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            source_ref = item.get("source_ref") or item.get("url") or item.get("method")
            key = (item.get("method"), source_ref, text)
            if not text or key in seen_direct:
                continue
            seen_direct.add(key)
            direct_item = dict(item)
            direct_item["_direct_provider"] = row.get("provider")
            direct_items.append(direct_item)
    if cited_arxiv_id and not cited_arxiv_published_relation:
        direct_candidates = [
            {
                **item,
                "url": item.get("source_ref") or item.get("url") or item.get("method") or "api",
            }
            for item in direct_items
        ]
        original_candidates = list(direct_candidates)
        _filter_unlinked_cited_arxiv_candidates(direct_candidates, direct_text=True)
        retained_candidate_ids = {id(candidate) for candidate in direct_candidates}
        allowed_direct_ids = {
            id(item)
            for item, candidate in zip(direct_items, original_candidates)
            if id(candidate) in retained_candidate_ids
        }
        direct_items[:] = [
            item for item in direct_items if id(item) in allowed_direct_ids
        ]
    for item in direct_items:
        text = item.get("text") or ""
        identity_extract_text, identity_extract_method = (
            _svc._trusted_springer_jats_identity_extract(
                item,
                cited_ref,
                resolved_doi=discovery_ref.get("doi"),
            )
        )
        if not _svc._text_ok(text):
            direct_failures.append(
                {
                    "method": item.get("method") or "api",
                    "reason": "direct API fulltext below quality threshold",
                    "chars": len(text),
                    "source_ref": item.get("source_ref"),
                }
            )
            trace["direct_text"]["attempts"].append(
                {
                    "method": item.get("method") or "api",
                    "source_ref": item.get("source_ref"),
                    "chars": len(text),
                    "outcome": "quality_below_threshold",
                }
            )
            continue
        direct_source_ref = item.get("source_ref") or item.get("url") or "api"
        stored = _svc._try_store_fulltext(
            run_dir,
            cited_ref,
            resolve_result,
            text,
            method=item.get("method") or "api",
            source_ref=direct_source_ref,
            extract_method=item.get("extract_method") or "api",
            identity_extract_text=identity_extract_text,
            candidate_context=(
                dict(item["identity_context"])
                if isinstance(item.get("identity_context"), dict) else None
            ),
            identity_extract_method=identity_extract_method,
            **_svc._arxiv_version_callback_kwargs(
                cited_ref, resolve_result, direct_source_ref, arxiv_version_get,
            ),
        )
        if stored["status"] == "stored":
            stored["failures"] = direct_failures
            attempt = {
                "method": item.get("method") or "api",
                "source_ref": item.get("source_ref") or item.get("url") or "api",
                "chars": len(text),
                "outcome": "stored",
                "extract_method": item.get("extract_method") or "api",
            }
            if identity_extract_method:
                attempt["identity_extract_method"] = identity_extract_method
            trace["direct_text"]["attempts"].append(attempt)
            return _svc._with_fetch_trace(stored, trace)
        direct_failures.append(
            {
                "method": item.get("method") or "api",
                "reason": stored.get("reason") or "direct API fulltext identity mismatch",
                "corroborate_signal": stored.get("corroborate_signal"),
                "corroborate_score": stored.get("corroborate_score"),
                "source_ref": item.get("source_ref"),
            }
        )
        attempt = {
            "method": item.get("method") or "api",
            "source_ref": item.get("source_ref") or item.get("url") or "api",
            "chars": len(text),
            "outcome": stored.get("status") or "identity_mismatch",
            "reason": stored.get("reason"),
            "corroborate_signal": stored.get("corroborate_signal"),
            "corroborate_score": stored.get("corroborate_score"),
        }
        if identity_extract_method:
            attempt["identity_extract_method"] = identity_extract_method
        trace["direct_text"]["attempts"].append(attempt)

    metadata_items = _svc._metadata_link_items(resolve_result)
    trace["candidate_generation"]["metadata_links"] = [
        {
            "url": item.get("url"),
            "content_type": item.get("content_type"),
            "kind": _svc._kind_from_url(item.get("url"), item.get("content_type")),
        }
        for item in metadata_items
    ]
    provider_rows = _svc._provider_candidate_rows(provider_ref, email)
    discovery_budget_exhausted = discovery_budget_exhausted or bool(
        getattr(provider_rows, "fetch_budget_exhausted", False)
    )
    trace["candidate_generation"]["provider_candidates"] = [
        {
            "provider": row.get("provider"),
            "status": row.get("status"),
            "error": row.get("error"),
            "reason": row.get("reason"),
            "error_type": row.get("error_type"),
            "error_reason": row.get("error_reason"),
            "retryable": row.get("retryable"),
            "http_status": row.get("http_status"),
            "execution_attempts": [
                dict(attempt)
                for attempt in (row.get("execution_attempts") or [])
                if isinstance(attempt, dict)
            ],
            "items": [
                {
                    "method": item.get("method"),
                    "url": item.get("url"),
                    "kind": item.get("kind"),
                    "candidate_key": item.get("candidate_key"),
                    "discovery_reason": item.get("discovery_reason"),
                    "fallback_stage": item.get("fallback_stage"),
                }
                for item in (row.get("items") or [])
                if isinstance(item, dict)
            ],
        }
        for row in provider_rows
    ]
    provider_attempt_index = 0
    for row in provider_rows:
        for attempt in row.get("execution_attempts") or []:
            if not isinstance(attempt, dict):
                continue
            # These coordinates are local to the explicit candidate-generation
            # stage; they do not claim positions in the later download queue.
            trace["execution"]["attempts"].append({
                "queue_index": provider_attempt_index,
                "batch_index": 0,
                **attempt,
            })
            provider_attempt_index += 1
    for row in direct_rows + provider_rows:
        # A provider-local admission defer is a Fetch observation, rather than
        # a provider diagnostic: no provider request was issued and the phase
        # scheduler must receive the typed deferral.  Keep its scheduler-only
        # fields out of the persisted trace while recording the no-request
        # fact in the same closed execution format used for callback defers.
        if row.get("status") == "rate_limit_deferred":
            host = row.get("deferred_host")
            if isinstance(host, str) and host:
                trace["execution"]["attempts"].append({
                    "queue_index": provider_attempt_index,
                    "batch_index": 0,
                    "method": row.get("provider") or "provider_callback",
                    "url": f"https://{host}/",
                    "kind": "document",
                    "outcome": "rate_limit_deferred",
                    "request": "none",
                    "reason_code": "host_cooldown",
                    "reason": row.get("reason") or (
                        f"host cooldown deferred {host}"
                    ),
                })
                provider_attempt_index += 1
    if discovery_budget_exhausted:
        trace["execution"]["attempts"].append({
            "queue_index": provider_attempt_index,
            "batch_index": 0,
            "method": "provider_discovery",
            "url": "urn:callimachus:provider-discovery",
            "kind": "api",
            "outcome": "deadline_exceeded",
            "request": "none",
            "reason_code": "fetch_budget_exhausted",
            "reason": "per-reference fetch deadline exceeded before provider discovery request",
        })
        provider_attempt_index += 1
    earliest_deferred = None
    deferred_failures = []

    def _retain_earliest_deferred(result: dict) -> None:
        nonlocal earliest_deferred
        due = result.get("deferred_until")
        if (
            not isinstance(due, (int, float))
            or isinstance(due, bool)
            or not math.isfinite(due)
        ):
            raise ValueError("invalid fetch stage admission deferral")
        deferred_failures.extend(result.get("failures") or [])
        if earliest_deferred is None or due < earliest_deferred["deferred_until"]:
            earliest_deferred = dict(result)

    for row in direct_rows + provider_rows:
        due = row.get("deferred_until")
        if row.get("deferred_host") is None and due is None:
            continue
        _retain_earliest_deferred({
            "status": "rate_limit_deferred",
            "method": "provider_discovery",
            "reason": row.get("reason") or "provider discovery admission deferred",
            "deferred_host": row.get("deferred_host"),
            "deferred_until": due,
        })
    doi_norm = _svc._normalize_doi(discovery_ref.get("doi"))
    if doi_norm:
        trace["candidate_generation"]["doi_landing"] = (
            f"https://doi.org/{urllib.parse.quote(doi_norm, safe='')}"
        )
    all_specs = _svc._candidate_specs(
        provider_ref,
        resolve_result,
        email,
        provider_rows=provider_rows,
    )
    preprint_resolvers_enabled = bool(_svc._provider_registry.enabled_modules(
        ref=provider_ref, email=email, preprint_resolvers=True,
    ))
    if (
        not doi and not ref_url and not direct_items and not all_specs
        and not preprint_resolvers_enabled
        and getattr(fetch_context, "web_locator", None) is None  # a title is enough to search the web
    ):
        provider_errors = [
            f"{row.get('provider')}: {row.get('error_reason') or row.get('reason')}"
            for row in direct_rows + provider_rows
            if row.get("status") == "error"
        ]
        reason = "no DOI, reference URL, or provider-derived candidate URL"
        if provider_errors:
            reason += "; provider failures: " + "; ".join(provider_errors)
        result = {
            "status": "not_found" if discovery_budget_exhausted else "skipped",
            "method": None,
            "reason": (
                "fetch budget exhausted during provider discovery"
                if discovery_budget_exhausted else reason
            ),
        }
        if earliest_deferred is not None:
            result = dict(earliest_deferred)
            result["failures"] = deferred_failures
        return _svc._with_fetch_trace(result, trace)

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".pdf")
    os.close(tmp_fd)
    try:
        deps = _svc._pipeline_deps(
            email=email, fetch_context=fetch_context, ref=discovery_ref,
            run_dir=run_dir, deadline=_deadline,
            arxiv_version_get=arxiv_version_get,
        )

        # This adapter sees only Archive.org fallback I/O.  It preserves the
        # limiter's durable cooldown while making the per-paper circuit a
        # deterministic no-request admission decision.
        deps = replace(
            deps,
            fetch_url=_svc._archive_circuit_fetch_url(fetch_context, deps.fetch_url),
        )

        def _terminal_candidate_attempt(attempt: dict) -> bool:
            """Whether this candidate completed a stable, reusable request.

            A candidate outcome is narrower than a reference verdict.  In
            particular, a stable 404 closes only this exact candidate; it never
            means that the cited work does not exist.
            """
            if not isinstance(attempt, dict) or attempt.get("request") == "none":
                return False
            if attempt.get("challenge_markers") or attempt.get("cached_challenge"):
                return False
            # A candidate declared as PDF can return an HTML landing page.
            # Its parsed children are residual work, so only the handler's
            # actual leaf outcome may make it skippable in formal Fetch.
            if attempt.get("html_content_kind") is not None:
                return False
            try:
                status = int(attempt.get("status"))
            except (TypeError, ValueError):
                return False
            return (200 <= status < 300) or status == 404

        def _record_completed_candidates(attempt_offset: int, stage_queue: list[dict], requests: dict) -> None:
            remember_terminal = getattr(fetch_context, "record_terminal_candidate", None)
            remember_formal = getattr(
                fetch_context, "record_formal_fetch_completed_candidate", None,
            )
            for attempt in trace["execution"].get("attempts", [])[attempt_offset:]:
                if not isinstance(attempt, dict) or attempt.get("request") == "none":
                    continue
                queue_index = attempt.get("queue_index")
                if (
                    type(queue_index) is not int
                    or not 0 <= queue_index < len(stage_queue)
                ):
                    continue
                candidate = stage_queue[queue_index]
                prepared = requests.get(id(candidate))
                if prepared is None or prepared[1] is None:
                    continue
                try:
                    request_identity = prepared[1].identity()
                except Exception:
                    continue
                if queue_persistence_hooks is not None:
                    # A provider-only retry stays inside this formal Fetch
                    # phase.  Record every completed request except an
                    # admission deferral, which has its own durable lifecycle
                    # and remains eligible for its scheduled retry.
                    if (
                        callable(remember_formal)
                        and attempt.get("outcome") != "rate_limit_deferred"
                    ):
                        remember_formal(
                            rid, candidate, request_identity=request_identity,
                        )
                elif (
                    callable(remember_terminal)
                    and _terminal_candidate_attempt(attempt)
                ):
                    remember_terminal(rid, candidate, request_identity=request_identity)

        def _residual_stage_queue(stage_queue, prepare_request):
            seen_terminal = getattr(fetch_context, "terminal_candidate_seen", None)
            seen_formal = getattr(
                fetch_context, "formal_fetch_completed_candidate_seen", None,
            )
            if not callable(seen_terminal) and not callable(seen_formal):
                return stage_queue
            residual = []
            for candidate in stage_queue:
                try:
                    request = prepare_request(candidate)
                    if request is None:
                        # Keep the candidate in the queue so it can report
                        # missing provider auth instead of pretending it ran.
                        residual.append(candidate)
                        continue
                    request_identity = request.identity()
                except Exception:
                    # Without a complete representation identity the candidate
                    # remains runnable; fail closed rather than over-skipping.
                    residual.append(candidate)
                    continue
                if callable(seen_terminal) and seen_terminal(
                    rid, candidate, request_identity=request_identity,
                ):
                    trace["execution"]["attempts"].append({
                        "queue_index": len(trace["execution"]["attempts"]),
                        "batch_index": len(trace["execution"]["batches"]),
                        "method": candidate.get("method"),
                        "url": candidate.get("url"),
                        "kind": candidate.get("kind"),
                        "outcome": "reused_resolve_path",
                        "request": "none",
                        "reason": "candidate completed during Resolve inline fetch",
                        "reason_code": "resolve_path_reused",
                    })
                    continue
                if callable(seen_formal) and seen_formal(
                    rid, candidate, request_identity=request_identity,
                ):
                    trace["execution"]["attempts"].append({
                        "queue_index": len(trace["execution"]["attempts"]),
                        "batch_index": len(trace["execution"]["batches"]),
                        "method": candidate.get("method"),
                        "url": candidate.get("url"),
                        "kind": candidate.get("kind"),
                        "outcome": "reused_formal_fetch_candidate",
                        "request": "none",
                        "reason": "candidate completed earlier in this automatic Fetch phase; request not sent",
                        "reason_code": "formal_fetch_candidate_reused",
                    })
                    continue
                residual.append(candidate)
            return residual

        def _run_stage(
            stage: str,
            stage_queue,
            *,
            stage_deadline: float | None = _deadline,
        ):
            if cited_arxiv_id and not cited_arxiv_published_relation:
                stage_queue = list(stage_queue)
                _filter_unlinked_cited_arxiv_candidates(stage_queue)
            # Share settings between the reuse check, workers, and completion
            # ledger without putting credentials on queue or trace records.
            # Keep the candidates alive so stage growth cannot reuse their IDs.
            requests: dict[int, tuple[dict, _svc._fetch_pipeline.CandidateRequest | None]] = {}
            requests_lock = threading.Lock()

            def prepare_request(candidate):
                key = id(candidate)
                with requests_lock:
                    if key not in requests:
                        requests[key] = (
                            candidate, _svc._fetch_pipeline.prepare_candidate_request(deps, candidate)
                        )
                    return requests[key][1]

            stage_queue = _residual_stage_queue(stage_queue, prepare_request)
            if not stage_queue:
                return None
            stage_deps = replace(deps, prepare_candidate_request=prepare_request)
            attempt_offset = len(trace["execution"].get("attempts") or [])
            if queue_persistence_hooks is None:
                result = _svc._fetch_pipeline.process_queue(
                    ref=cited_ref,
                    run_dir=run_dir,
                    resolve_result=resolve_result,
                    queue=stage_queue,
                    seen={c["url"] for c in stage_queue},
                    tmp_path=tmp_path,
                    max_fetch_candidates=_svc.MAX_FETCH_CANDIDATES,
                    candidate_workers=_svc._candidate_worker_count(),
                    deps=stage_deps,
                    trace=trace["execution"],
                    deadline=stage_deadline,
                )
            else:
                result = _svc._fetch_pipeline.process_queue(
                    ref=cited_ref,
                    run_dir=run_dir,
                    resolve_result=resolve_result,
                    queue=stage_queue,
                    seen={c["url"] for c in stage_queue},
                    tmp_path=tmp_path,
                    max_fetch_candidates=_svc.MAX_FETCH_CANDIDATES,
                    candidate_workers=_svc._candidate_worker_count(),
                    deps=stage_deps,
                    trace=trace["execution"],
                    deadline=stage_deadline,
                    stage=stage,
                    persistence_hooks=queue_persistence_hooks,
                )
            _record_completed_candidates(attempt_offset, stage_queue, requests)
            if isinstance(result, dict) and result.get("status") == "rate_limit_deferred":
                _retain_earliest_deferred(result)
                return None
            return result

        def _attempted_hosts_since(attempt_offset: int) -> set[str]:
            """Return hosts for requests actually issued by one queue stage.

            Candidate-generation operations share the execution trace with fetch
            attempts, so callers snapshot its offset before the stage. Queue
            attempts which record ``request=none`` were intentionally not sent
            (deadline, cooldown, expired signed URL, missing provider auth,
            or an invalid URL) and must not suppress a same-host OA alternate.
            """
            attempts = trace["execution"].get("attempts") or []
            hosts = set()
            for attempt in attempts[attempt_offset:]:
                if not isinstance(attempt, dict):
                    continue
                if (
                    attempt.get("request") == "none"
                    or attempt.get("outcome") in {"provider_auth_unavailable", "invalid_url"}
                    or attempt.get("reason_code") in {"provider_auth_unavailable", "invalid_url"}
                ):
                    continue
                for url_key in ("url", "final_url"):
                    host = _svc._host(attempt.get(url_key))
                    if host:
                        hosts.add(host)
            return hosts

        def _queue_trace(specs):
            return [
                {"queue_index": idx, "method": item.get("method"),
                 "url": item.get("url"), "kind": item.get("kind"),
                 "candidate_key": item.get("candidate_key"),
                 "discovery_reason": item.get("discovery_reason"),
                 "fallback_stage": item.get("fallback_stage")}
                for idx, item in enumerate(specs)
            ]

        def _run_oa_alternate_stage(oa_alternate_specs, attempted_stage_one_hosts, *, record_only, force_content_version=None):
            """Stage 2 of the OA fallback ladder: a deliberately throttled second
            network round (see ``_oa_alternate_queue`` for the PDF-only/new-host/
            capped filtering), consulted only after stage 1 (the queue just run)
            came up empty. Honors CITATION_VERIFIER_OA_ALTERNATES (disables the
            stage entirely, restoring pre-staged-fallback behaviour) and the
            per-reference deadline. Returns None — leaving the running result
            untouched — when the stage is skipped outright.
            """
            if not _oa_alt_enabled:
                trace["candidate_generation"]["oa_alternate_stage_skipped"] = "disabled"
                return None
            if _primary_deadline is not None and time.monotonic() > _primary_deadline:
                trace["candidate_generation"]["oa_alternate_stage_skipped"] = "fetch_budget_exhausted"
                return None
            oa_alternate_stage_queue = _svc._oa_alternate_queue(
                oa_alternate_specs, attempted_stage_one_hosts, record_only=record_only
            )
            if force_content_version:
                for spec in oa_alternate_stage_queue:
                    if spec.get("content_version") != _svc._sources.UNKNOWN_VERSION:
                        spec["content_version"] = force_content_version
            trace["candidate_generation"]["oa_alternate_queue"] = _queue_trace(oa_alternate_stage_queue)
            return _run_stage(
                "oa_alternate", oa_alternate_stage_queue,
                stage_deadline=_primary_deadline,
            )

        _oa_alt_enabled = _svc._oa_alternates_enabled()

        if cited_is_preprint:
            # The CITED source is itself a preprint: resolving the preprint is faithful to
            # the citation, not a degraded fallback. The preprint resolvers are a PRIMARY
            # route, and the result is NOT a non-record mismatch — relative to the citation
            # this preprint IS the record, so it is stored as a normal (green-eligible) text.
            #
            # For an arXiv citation, other versions are excluded unless Resolve retained
            # its checked arXiv-to-published relation proof. The exact cited route keeps the
            # existing record-relative content-version marker; certified alternatives keep
            # their source version labels.
            primary_specs, oa_alternate_specs = _svc._split_oa_fallback_specs(all_specs)
            preprint_specs = _svc._preprint_resolver_specs(
                provider_ref, email,
            )
            preprint_deferred = getattr(preprint_specs, "fetch_admission_deferred", None)
            if preprint_deferred is not None:
                _retain_earliest_deferred({
                    "status": "rate_limit_deferred",
                    "method": "provider_preprint_discovery",
                    "reason": str(preprint_deferred),
                    "deferred_host": getattr(preprint_deferred, "host", None),
                    "deferred_until": getattr(preprint_deferred, "not_before", None),
                })
            primary = _svc._finalize_specs(primary_specs + preprint_specs)
            for spec in primary:
                if (
                    spec.get("content_version") != _svc._sources.UNKNOWN_VERSION
                    and (not cited_arxiv_id or _is_exact_cited_arxiv_candidate(spec))
                ):
                    spec["content_version"] = _svc._sources.PUBLISHED_VERSION
            trace["candidate_generation"]["final_queue"] = _queue_trace(primary)
            stage_one_attempt_offset = len(trace["execution"]["attempts"])
            result = _run_stage("published", primary, stage_deadline=_primary_deadline)
            if not (result and result.get("status") == "stored"):
                alt_result = _run_oa_alternate_stage(
                    oa_alternate_specs,
                    _attempted_hosts_since(stage_one_attempt_offset),
                    record_only=False,
                    force_content_version=(
                        None if cited_arxiv_id else _svc._sources.PUBLISHED_VERSION
                    ),
                )
                if alt_result is not None:
                    result = _svc._merge_stage_results(result, alt_result)
        else:
            # The deterministic ladder for a cited VERSION OF RECORD:
            #   Stage 1 — do I have the version of record? yes -> done.
            #   Stage 2 — no? consult the preprint resolvers (a separate group); their
            #             network runs ONLY now. Found one? keep it, but labelled
            #             (gaps/report treat the preprint as provisional, never green).
            #   Stage 3 — abstract fallback is whatever a stage surfaced (merged below).
            primary_specs, oa_alternate_specs = _svc._split_oa_fallback_specs(all_specs)
            published_queue = [
                c for c in primary_specs
                if c.get("content_version") not in _svc._sources.PROVISIONAL_SOURCE_VERSIONS
            ]
            unknown_version_queue = [
                c for c in primary_specs
                if c.get("content_version") == _svc._sources.UNKNOWN_VERSION
            ]
            preprint_from_hybrid = [c for c in primary_specs
                                    if c.get("content_version") in _svc._sources.NON_RECORD_VERSIONS]
            # Try known records first; an undetermined-version candidate remains
            # eligible in the primary pass but retains its provisional classification.
            primary_queue = published_queue + unknown_version_queue
            trace["candidate_generation"]["final_queue"] = _queue_trace(primary_queue)
            stage_one_attempt_offset = len(trace["execution"]["attempts"])
            result = _run_stage(
                "published", primary_queue, stage_deadline=_primary_deadline,
            )
            if not (result and result.get("status") == "stored"):
                alt_result = _run_oa_alternate_stage(
                    oa_alternate_specs,
                    _attempted_hosts_since(stage_one_attempt_offset),
                    record_only=True,
                )
                if alt_result is not None:
                    result = _svc._merge_stage_results(result, alt_result)
            if not (result and result.get("status") == "stored"):
                if _deadline is not None and time.monotonic() > _deadline:
                    # Budget exhausted after stage 1 — skip the preprint stage.
                    # The reference stays retryable (never an accusation).
                    trace["candidate_generation"]["preprint_stage_skipped"] = "fetch_budget_exhausted"
                    if result is None:
                        result = {
                            "status": "not_found",
                            "method": "auto",
                            "reason": "fetch_budget_exhausted before preprint stage",
                        }
                else:
                    # When alternates are disabled, drop everything tagged
                    # "oa_alternate" entirely — no alternate stage above, and no
                    # confluence of the non-record ones into the preprint queue
                    # either. For Unpaywall this matches pre-staged-fallback
                    # behaviour (only the best location was consulted); for
                    # OpenAlex it is stricter, since generic `locations` entries
                    # were primary candidates before a8379e0 but carry the
                    # alternate tag under the current taxonomy and so disappear
                    # with the flag off.
                    non_record_alternates = (
                        [c for c in oa_alternate_specs
                         if c.get("content_version") in _svc._sources.NON_RECORD_VERSIONS]
                        if _oa_alt_enabled else []
                    )
                    preprint_provider_ref = _svc._with_provider_callback_context(
                        discovery_ref, run_dir=run_dir, ref_id=rid,
                        fetch_context=fetch_context, cited_ref=cited_ref,
                        deadline=_deadline,
                    )
                    preprint_specs = _svc._preprint_resolver_specs(
                        preprint_provider_ref, email,
                    )
                    preprint_deferred = getattr(preprint_specs, "fetch_admission_deferred", None)
                    if preprint_deferred is not None:
                        _retain_earliest_deferred({
                            "status": "rate_limit_deferred",
                            "method": "provider_preprint_discovery",
                            "reason": str(preprint_deferred),
                            "deferred_host": getattr(preprint_deferred, "host", None),
                            "deferred_until": getattr(preprint_deferred, "not_before", None),
                        })
                    preprint_queue = _svc._finalize_specs(
                        preprint_from_hybrid
                        + non_record_alternates
                        + preprint_specs
                    )
                    trace["candidate_generation"]["preprint_queue"] = _queue_trace(preprint_queue)
                    result = _svc._merge_stage_results(
                        result,
                        _run_stage("preprint", preprint_queue, stage_deadline=_deadline),
                    )

        # Perma.cc backup link, before Wayback: a law-review footnote carries its
        # own author-designated archive code in brackets, and the viewer states the
        # original URL it captured. That original is worth a fetch of its own —
        # often it is not the URL our parse holds, because PDF extraction broke the
        # citation's URL across a line. Runs first because it needs no availability
        # API and because its recovered URL is the better input to Wayback below.
        #
        # The trigger is only "nothing was stored", not Wayback's access-wall test.
        # Wayback needs that test because it costs a rate-limited archive.org lookup
        # for every candidate URL whether or not an archive is likely; perma acts
        # only when the footnote literally names an archive code, so a bare dead
        # link (a 404 that records no wall) — the very link rot the backup exists
        # to answer — must not be gated out.
        perma_recovered_urls: list[str] = []
        if (_svc._perma.enabled()
                and not (result and result.get("status") == "stored")
                and (_deadline is None or time.monotonic() <= _deadline)):
            perma_specs = _svc._perma.build_candidates(
                cited_ref.get("raw_entry") or "", fetch_url=deps.fetch_url,
                seen={spec.get("url") for spec in all_specs if spec.get("url")})
            if perma_specs:
                perma_recovered_urls = [spec["url"] for spec in perma_specs]
                for spec in perma_specs:
                    if spec.get("content_version") != _svc._sources.UNKNOWN_VERSION:
                        spec["content_version"] = _svc._sources.PUBLISHED_VERSION
                perma_queue = _svc._finalize_specs(perma_specs)
                trace["candidate_generation"]["perma_queue"] = _queue_trace(perma_queue)
                result = _svc._merge_stage_results(result, _run_stage("perma", perma_queue))

        # Archive.org catalogue items are a separate, late full-text source.  A
        # uniquely matched public item can be downloaded directly; this must run
        # before Wayback, whose snapshots are only a last resort for access walls.
        if not (result and result.get("status") == "stored"):
            if str(resolve_result.get("status") or "").lower() != "resolved":
                _svc._record_internet_archive_items_event(
                    trace, url="https://archive.org/advancedsearch.php", outcome="skipped",
                    request="none", reason="Internet Archive item lookup requires a resolved work identity",
                    reason_code="unresolved_identity",
                )
            elif _deadline is not None and time.monotonic() > _deadline:
                _svc._record_internet_archive_items_event(
                    trace, url="https://archive.org/advancedsearch.php", outcome="skipped",
                    request="none", reason="per-reference fetch deadline exceeded before Internet Archive item lookup",
                    reason_code="budget_expired",
                )
            else:
                item_lookup_key = _svc._internet_archive_items.lookup_key(discovery_ref)
                claim_lookup = getattr(fetch_context, "claim_internet_archive_item_lookup", None)
                if item_lookup_key and callable(claim_lookup) and not claim_lookup(rid, item_lookup_key):
                    _svc._record_internet_archive_items_event(
                        trace, url="https://archive.org/advancedsearch.php", outcome="skipped",
                        request="none", reason="equivalent Internet Archive item lookup already decided in this Fetch run",
                        reason_code="internet_archive_item_memoized",
                    )
                    internet_archive_specs = []
                elif fetch_context.archive_circuit_is_open():
                    _svc._record_internet_archive_items_event(
                        trace, url="https://archive.org/advancedsearch.php", outcome="skipped",
                        request="none", reason="Archive.org circuit is open for this Fetch run",
                        reason_code="archive_circuit_open",
                    )
                    internet_archive_specs = []
                else:
                    try:
                        internet_archive_specs = _svc._internet_archive_items.build_candidates(
                            discovery_ref, fetch_url=deps.fetch_url,
                        )
                    except _svc.FetchAdmissionDeferred as exc:
                        defer_reason_code = getattr(exc, "reason_code", "host_cooldown")
                        if defer_reason_code == "archive_circuit_open":
                            _svc._record_internet_archive_items_event(
                                trace, url=getattr(exc, "url", None) or f"https://{exc.host}/",
                                outcome="skipped", request="none", reason="Archive.org circuit is open for this Fetch run",
                                reason_code=defer_reason_code,
                            )
                            internet_archive_specs = []
                            exc = None
                        if exc is not None:
                            response_received = defer_reason_code == "rate_limit_response"
                            defer_reason = (
                                "HTTP 429; Internet Archive item lookup requeued at limiter cooldown expiry"
                                if response_received else str(exc)
                            )
                            _svc._record_internet_archive_items_event(
                                trace,
                                url=getattr(exc, "url", None) or f"https://{exc.host}/",
                                outcome="rate_limit_deferred",
                                request=None if response_received else "none",
                                reason=defer_reason, reason_code=defer_reason_code,
                                status=getattr(exc, "http_status", None) if response_received else None,
                            )
                            _retain_earliest_deferred({
                                "status": "rate_limit_deferred", "method": "internet_archive_item",
                                "reason": defer_reason, "deferred_host": exc.host,
                                "deferred_until": exc.not_before,
                            })
                            internet_archive_specs = []
                    except _svc._internet_archive_items.LookupUnresolved as exc:
                        trace["candidate_generation"]["internet_archive_items_unresolved"] = {
                            "url": exc.url, "reason": exc.reason,
                        }
                        _svc._record_internet_archive_items_event(
                            trace, url=exc.url, outcome="lookup_unresolved", request=None,
                            reason=exc.reason, reason_code="lookup_unresolved", status=exc.status,
                        )
                        internet_archive_specs = []
                if internet_archive_specs:
                    for spec in internet_archive_specs:
                        if spec.get("content_version") != _svc._sources.UNKNOWN_VERSION:
                            spec["content_version"] = _svc._sources.PUBLISHED_VERSION
                    internet_archive_queue = _svc._finalize_specs(internet_archive_specs)
                    trace["candidate_generation"]["internet_archive_item_queue"] = _queue_trace(internet_archive_queue)
                    result = _svc._merge_stage_results(
                        result, _run_stage("internet_archive_item", internet_archive_queue),
                    )
                else:
                    reason_code = getattr(internet_archive_specs, "reason_code", None)
                    if reason_code:
                        lookup_url = getattr(internet_archive_specs, "lookup_url", None)
                        if lookup_url:
                            _svc._record_internet_archive_items_event(
                                trace, url=lookup_url, outcome="no_candidate", request=None,
                                reason=getattr(internet_archive_specs, "reason", None) or reason_code,
                                reason_code=reason_code,
                                status=getattr(internet_archive_specs, "http_status", None),
                            )
                        else:
                            _svc._record_internet_archive_items_event(
                                trace, url="https://archive.org/advancedsearch.php", outcome="skipped",
                                request="none",
                                reason=getattr(internet_archive_specs, "reason", None) or reason_code,
                                reason_code=reason_code,
                            )

        # Wayback last resort: when no full text was stored and the live fetch was
        # blocked or empty (challenge, paywall, dead link) — not merely "no OA copy
        # exists" — try archived snapshots of the candidate URLs. An OA page open at
        # capture yields full text; a closed landing yields its public abstract; a
        # dead web citation yields its page. Rate-limited and capped, because
        # archive.org throttles hard.
        wayback_trace_url = (
            ref_url
            or next((spec.get("url") for spec in all_specs if spec.get("url")), None)
            or trace["candidate_generation"].get("doi_landing")
            or "urn:callimachus:wayback:no-source-url"
        )
        if not _svc._wayback.enabled():
            _svc._record_wayback_skip(
                trace, url=wayback_trace_url, kind=_svc._kind_from_url(wayback_trace_url),
                reason="Wayback fallback disabled; snapshot request not sent",
                reason_code="wayback_disabled",
            )
        elif result and result.get("status") == "stored":
            _svc._record_wayback_skip(
                trace, url=wayback_trace_url, kind=_svc._kind_from_url(wayback_trace_url),
                reason="full text already stored; Wayback snapshot request not sent",
                reason_code="already_stored",
            )
        elif not _svc._wayback.result_hit_access_wall(result):
            _svc._record_wayback_skip(
                trace, url=wayback_trace_url, kind=_svc._kind_from_url(wayback_trace_url),
                reason="no access-wall result; Wayback snapshot request not sent",
                reason_code="no_access_wall",
            )
        elif _deadline is not None and time.monotonic() > _deadline:
            _svc._record_wayback_skip(
                trace, url=wayback_trace_url, kind=_svc._kind_from_url(wayback_trace_url),
                reason="per-reference fetch deadline exceeded before Wayback snapshot request",
                reason_code="budget_expired",
            )
        else:
            soft_dead_link_url = _svc._wayback.soft_dead_link_original_url(result)
            if soft_dead_link_url:
                # An unrelated HTTP-200 landing only proves this original URL is
                # archive-eligible; do not fan the marker out to other candidates.
                wayback_source_urls = [soft_dead_link_url]
            else:
                # The perma-recovered original leads: it is the canonical spelling of
                # the citation's URL, so it is the one most likely to have a snapshot.
                wayback_source_urls = perma_recovered_urls + ([ref_url] if ref_url else []) + [
                    spec.get("url") for spec in all_specs if spec.get("url")
                ]
            wayback_deferred = False
            try:
                original_versions = {spec.get("url"): spec.get("content_version") for spec in all_specs}
                wayback_specs = _svc._wayback.build_candidates(
                    wayback_source_urls, fetch_url=deps.fetch_url, seen=set(),
                    # A snapshot of a preprint is the preprint (D3).
                    version_of=lambda url: _svc._wayback.snapshot_content_version(
                        url, original_versions, cited_is_preprint=cited_is_preprint))
            except _svc.FetchAdmissionDeferred as exc:
                reason_code = getattr(exc, "reason_code", "host_cooldown")
                _svc._record_wayback_skip(
                    trace, url=getattr(exc, "url", None) or wayback_trace_url,
                    kind=_svc._kind_from_url(wayback_trace_url),
                    reason=("Archive.org circuit is open for this Fetch run" if reason_code == "archive_circuit_open" else str(exc)),
                    reason_code=reason_code,
                )
                if reason_code != "archive_circuit_open":
                    _retain_earliest_deferred({
                        "status": "rate_limit_deferred", "method": "wayback", "reason": str(exc),
                        "deferred_host": exc.host, "deferred_until": exc.not_before,
                    })
                wayback_specs = []
                wayback_deferred = True
            if not wayback_specs and not wayback_deferred:
                _svc._record_wayback_skip(
                    trace, url=wayback_trace_url, kind=_svc._kind_from_url(wayback_trace_url),
                    reason="Wayback availability lookup did not yield a snapshot candidate; snapshot request not sent",
                    reason_code="wayback_lookup_unresolved",
                )
            elif wayback_specs:
                for spec in wayback_specs:
                    spec.setdefault("content_version", _svc._sources.PUBLISHED_VERSION)
                wayback_queue = _svc._finalize_specs(wayback_specs)
                trace["candidate_generation"]["wayback_queue"] = _queue_trace(wayback_queue)
                result = _svc._merge_stage_results(result, _run_stage("wayback", wayback_queue))

        result = run_web_locate_stage(
            fetch_context=fetch_context, trace=trace, ref=cited_ref,
            resolve_result=resolve_result, result=result, deadline=_deadline,
            specs=all_specs, run_stage=_run_stage,
            retry_pending=earliest_deferred is not None,
        )

        if result is None:
            provider_errors = [
                f"{row.get('provider')}: {row.get('error_reason') or row.get('reason')}"
                for row in direct_rows + provider_rows
                if row.get("status") == "error"
            ]
            reason = "no deterministic candidate URL found"
            if provider_errors:
                reason += "; provider failures: " + "; ".join(provider_errors)
            result = {
                "status": "not_found",
                "method": "auto",
                "reason": reason,
            }
        if earliest_deferred is not None and result.get("status") != "stored":
            retained = dict(earliest_deferred)
            retained["failures"] = deferred_failures + list(result.get("failures") or [])
            retained["fetch_deadline"] = _deadline
            result = retained
        if direct_failures:
            result["failures"] = direct_failures + list(result.get("failures") or [])
        return _svc._with_fetch_trace(result, trace)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
