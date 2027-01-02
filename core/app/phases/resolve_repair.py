#!/usr/bin/env python3
# core/app/phases/resolve_repair.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Inline fetch repair for weak or unresolved references."""

from __future__ import annotations

import copy
from importlib import import_module

from core.fetch import service as _fetch
from core.app.runtime.sources import (
    _fetch_evidence_payload,
    _repair_abstract_payload,
    _suppress_repair_abstract_entries,
)
from core.app.runtime.repository import _now
from core.app.runtime.resolve_failures import (
    RESULT_REFUSED_ERRORS,
    _repair_exception_result, _repair_failed_result, carry_resolver_comparison,
    title_comparison_without_record,
)
from core.resolve import service as _resolve


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


def _resolve_repair_has_hard_identity_conflict(resolve_result: dict) -> bool:
    """Return whether weak metadata contradicts the cited work.

    Fetch repair may recover availability, but it must not replace the citation's
    identity with the resolver candidate that happened to expose a downloadable
    document.  A single year discrepancy can be legitimate publication-version
    noise; explicit metadata-conflict flags, author/venue conflicts, or multiple
    hard conflicts are fatal.
    """
    evidence = resolve_result.get("evidence_profile") or {}
    profiles = [
        resolve_result.get("metadata_match"),
        evidence.get("metadata_match"),
        (evidence.get("best_candidate") or {}).get("metadata_match"),
    ]
    if resolve_result.get("identity_conflict") or resolve_result.get("metadata_conflict"):
        return True
    for profile in profiles:
        if not isinstance(profile, dict):
            continue
        hard_conflicts = set(profile.get("hard_conflicts") or [])
        if (
            profile.get("metadata_conflict")
            or profile.get("author_conflict")
            or profile.get("venue_conflict")
            or hard_conflicts.intersection({"author", "venue"})
            or len(hard_conflicts.intersection({"author", "year", "venue"})) >= 2
        ):
            return True
    return False


def _resolve_repair_trigger(resolve_result: dict | None) -> str | None:
    """Return a trigger reason string when *resolve_repair* should fire, or None.

    A strong resolution must never enter repair; repair is reserved for genuinely
    weak / unresolved references.
    """
    if not isinstance(resolve_result, dict):
        return None
    via = str(resolve_result.get("via") or "")
    status = str(resolve_result.get("status") or "")
    tag = str(resolve_result.get("reference_status_tag") or "")
    # Existing early-outs ---------------------------------------------------
    if via.startswith("fetch_repair:") or tag == "suspected_fabricated":
        return None

    # Block when any strong-identifier signal is present --------------------
    # 1) resolution_basis is a strong identifier
    basis = str(resolve_result.get("resolution_basis") or "")
    _strong_bases = {"doi", "pmid", "isbn", "pubmed", "arxiv"}
    if basis in _strong_bases:
        return None

    # 2) reference_status_tag is verified
    if tag == "verified":
        return None

    # 3) existence_confidence is high and a resolved_identifier exists
    confidence = str(resolve_result.get("existence_confidence") or "")
    resolved_id = resolve_result.get("resolved_identifier")
    if confidence == "high" and isinstance(resolved_id, dict) and resolved_id:
        return None

    # A fetch can improve availability but cannot erase a bibliographic
    # contradiction already established by Resolve.
    if _resolve_repair_has_hard_identity_conflict(resolve_result):
        return None
    # Nor can it carry a title comparison made against no matched title.
    if title_comparison_without_record(resolve_result):
        return None

    # Genuinely unresolved references may still use repair after the strong
    # identity and conflict guards above.
    if status == "unresolved":
        return "status=unresolved"

    # Weak signal: crossref_metadata with no strong identifiers --------------
    if via == "crossref_metadata":
        evidence = resolve_result.get("evidence_profile") or {}
        if evidence.get("minimum_checks_completed") is not True:
            return None
        return "via=crossref_metadata"

    return None


def _resolve_repair_attempt_summary(fetched: dict) -> dict:
    trace = fetched.get("fetch_trace") or {}
    direct_attempts = list((trace.get("direct_text") or {}).get("attempts") or [])
    execution_attempts = list((trace.get("execution") or {}).get("attempts") or [])
    return {
        "status": fetched.get("status"),
        "via": f"fetch_repair:{fetched.get('method') or 'unknown'}",
        "method": fetched.get("method"),
        "reason": fetched.get("reason"),
        "pdf_url": fetched.get("pdf_url"),
        "content_version": fetched.get("content_version"),
        "corroborate_signal": fetched.get("corroborate_signal"),
        "corroborate_score": fetched.get("corroborate_score"),
        "direct_attempts": [
            {
                "method": row.get("method"),
                "source_ref": row.get("source_ref"),
                "outcome": row.get("outcome"),
                "reason": row.get("reason"),
            }
            for row in direct_attempts
            if isinstance(row, dict)
        ],
        "execution_attempts": [
            {
                "method": row.get("method"),
                "url": row.get("url"),
                "final_url": row.get("final_url"),
                "kind": row.get("kind"),
                "outcome": row.get("outcome"),
                "reason": row.get("reason"),
                "status": row.get("status"),
                "content_type": row.get("content_type"),
            }
            for row in execution_attempts
            if isinstance(row, dict)
        ],
    }


def _resolve_repair_payload(
    ref: dict,
    resolve_result: dict,
    fetched: dict,
    *,
    trigger: str,
) -> dict:
    method = fetched.get("method") or "unknown"
    original_status = resolve_result.get("status") or "unknown"
    original_via = resolve_result.get("via") or "unknown"
    attempts = list(resolve_result.get("attempts") or [])
    attempts.append(_resolve_repair_attempt_summary(fetched))
    evidence = dict(resolve_result.get("evidence_profile") or {})
    repaired_abstract, repaired_abstract_via, abstract_disposition = _repair_abstract_payload(
        ref,
        resolve_result,
        trigger=trigger,
    )
    evidence["fetch_repair"] = {
        "trigger": trigger,
        "original_status": original_status,
        "original_via": original_via,
        "stored_via": method,
        "stored_source_ref": fetched.get("pdf_url") or fetched.get("url"),
        "content_version": fetched.get("content_version"),
        "corroborate_signal": fetched.get("corroborate_signal"),
        "corroborate_score": fetched.get("corroborate_score"),
        "abstract_disposition": abstract_disposition,
    }
    repaired = {
        "ref_id": ref["id"],
        "ref_number": ref.get("ref_number"),
        "status": "resolved",
        "via": f"fetch_repair:{method}",
        # Falling back on the raw title field would carry an unusable one into the
        # manifest as the work's identity - the entry whose title field held its
        # own DOI link arrived here that way.  The validated candidate applies the
        # same guards the search key does, and yields None rather than a locator.
        "matched_title": (resolve_result.get("matched_title")
                          or _resolve._article_title_candidate(ref)),
        "abstract": repaired_abstract,
        "abstract_via": repaired_abstract_via,
        "retracted": bool(resolve_result.get("retracted")),
        "fulltext_exists": True,
        "oa_status": resolve_result.get("oa_status"),
        "work_type": resolve_result.get("work_type"),
        "resolution_basis": "fetch_repair",
        "existence_confidence": "high",
        "reason": (
            f"fetch repair stored corroborated full text via {method}; "
            f"original resolve was {original_status} via {original_via}"
        ),
        "reference_status_tag": "fetch_repaired",
        "fabrication_risk": "low",
        "evidence_profile": evidence,
        "attempts": attempts,
        "checked_at": _now(),
        "resolved_identifier": resolve_result.get("resolved_identifier"),
    }
    for key in (
        "identity", "identity_state", "identifiers", "matched_authors",
        "matched_author_records", "matched_year", "matched_venue",
        "matched_journal_abbrev", "matched_booktitle", "venue_notice",
        "published_edition_observation",
    ):
        if resolve_result.get(key) is not None:
            repaired[key] = copy.deepcopy(resolve_result[key])
    if resolve_result.get("selected_metadata_receipt") is not None:
        repaired["selected_metadata_receipt"] = copy.deepcopy(
            resolve_result["selected_metadata_receipt"],
        )
    return carry_resolver_comparison(resolve_result, repaired)


def _persist_repair(run: str, ref: dict, repaired: dict) -> bool:
    """Store what the repair left; refused, the result Resolve stored stays.

    A repair runs no resolver stage, so the trace Resolve produced (its
    retraction check included) stays the record of what Resolve did.
    """
    try:
        _phase()._persist_resolve_with_bibliographic_integrity(
            run, ref, repaired, trace_state="preserve",
        )
    except RESULT_REFUSED_ERRORS as exc:
        _phase()._progress_result_refused(
            ref, exc, "the repair could not be saved; the result before it stays")
        return False
    return True


def _maybe_inline_resolve_repair(
    st: dict,
    ref: dict,
    resolve_result: dict,
    *,
    fetch_context: object | None,
) -> dict:
    run = st["run_dir"]
    if st.get("no_fetch") or st.get("accuracy") == "abstract":
        return resolve_result
    trigger = _resolve_repair_trigger(resolve_result)
    if trigger is None:
        return resolve_result
    ref_id = ref["id"]
    if _phase()._ref_has_source_tier(run, ref_id, "fulltext"):
        return resolve_result

    try:
        fetched = _fetch.fetch_fulltext(
            ref,
            run,
            resolve_result,
            mailto=st.get("mailto"),
            fetch_context=fetch_context,
            evidence_payload=_fetch_evidence_payload(resolve_result),
        )
    except Exception as exc:
        fetched = {
            "status": "error",
            "method": "resolve_repair",
            "reason": f"{type(exc).__name__}: {exc}",
        }
        # Persist the structured exception so the failure is visible in the
        # DB without requiring CITATION_VERIFIER_DEBUG_RUN=1.
        _persist_repair(run, ref, _repair_exception_result(resolve_result, exc, trigger))

    fetched["ref_id"] = ref_id
    fetched["ref_number"] = ref.get("ref_number")
    _phase()._record_fetch_attempts(run, ref_id, fetched, resolve_result)
    if fetched.get("status") == "rate_limit_deferred":
        # Admission did not issue a request and formal Fetch will re-admit the
        # frozen plan; it is neither a repair result nor a repair failure.
        return resolve_result
    if fetched.get("status") == "error":
        # The exception handler already persisted a _repair_exception_result
        # in resolve_results -- do not fall through to the non-stored branch
        # which would overwrite it with a _repair_failed_result.
        return resolve_result
    if fetched.get("status") != "stored":
        # Record the repair failure in resolve_results so a reader can see
        # that repair was attempted and why it didn't improve the result.
        _persist_repair(run, ref, _repair_failed_result(resolve_result, fetched, trigger))
        return resolve_result

    repaired = _resolve_repair_payload(ref, resolve_result, fetched, trigger=trigger)
    # A repaired source keeps Resolve's trace: no registry was asked again,
    # so a retraction check that did not run still reads as not checked.
    if not _persist_repair(run, ref, repaired):
        return resolve_result
    removed_abstracts = _suppress_repair_abstract_entries(
        run,
        ref_id,
        ((repaired.get("evidence_profile") or {}).get("fetch_repair") or {}).get("abstract_disposition") or {},
    )
    return repaired
