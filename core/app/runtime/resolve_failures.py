# core/app/runtime/resolve_failures.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Structured fail-closed payloads for resolver and repair exceptions."""

from __future__ import annotations

import copy
import sqlite3
import traceback

from core.app.runtime.repository import _now


# How storage refuses one result: its content breaks the storage contract. A
# locked or full database, a lost lease or any other fault of the run itself is
# not here, so it still stops the phase.
RESULT_REFUSED_ERRORS = (
    ValueError, TypeError, LookupError, AttributeError, OverflowError, sqlite3.IntegrityError,
)


def _exception_payload(exc: Exception) -> dict:
    return {
        "type": type(exc).__name__,
        "message": str(exc),
        "traceback": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
    }


def _resolve_exception_result(ref: dict, exc: Exception) -> dict:
    details = _exception_payload(exc)
    reason = f"resolver exception: {details['type']}: {details['message']}"
    return {
        "ref_id": ref["id"],
        "ref_number": ref.get("ref_number"),
        "status": "unresolved",
        "via": "resolver_exception",
        "matched_title": ref.get("title"),
        "abstract": None,
        "retracted": False,
        "fulltext_exists": "unknown",
        "oa_status": "unknown",
        "work_type": None,
        "title_overlap": None,
        "title_flag": None,
        "resolution_basis": "resolver_exception",
        "existence_confidence": "unknown",
        "reason": reason,
        "reference_status_tag": "unverified",
        "fabrication_risk": "low",
        "tag_reason": "resolver failed before producing a bibliographic verdict",
        "evidence_profile": {
            "resolution_basis": "resolver_exception",
            "exception": details,
            "has_identifier": bool(ref.get("doi") or ref.get("pmid") or ref.get("isbn") or ref.get("url")),
        },
        "attempts": [{
            "status": "unresolved",
            "via": "resolver_exception",
            "reason": reason,
            "exception": details,
        }],
        "checked_at": _now(),
    }


# How the citation compares with the record Resolve matched. A repair keeps
# that record (its resolved identifier and matched title), so it keeps these
# too: a warning Resolve raised survives the repair.
CITATION_COMPARISON_FIELDS = (
    "existence_corroboration", "identifier_check", "identifier_error_recovered",
)
TITLE_COMPARISON_FIELDS = ("title_overlap", "title_flag", "title_guard")


def title_comparison_without_record(resolve_result: dict) -> bool:
    """A title comparison made against no matched title of Resolve's.

    A repair would name the cited title instead, so the comparison could not
    follow it; such a result is not repaired and keeps its own warning.
    """
    return not resolve_result.get("matched_title") and any(
        resolve_result.get(key) is not None for key in TITLE_COMPARISON_FIELDS
    )


def carry_resolver_comparison(original: dict, repaired: dict) -> dict:
    """Carry *original*'s comparison with its record into *repaired*."""
    if repaired.get("resolved_identifier") != original.get("resolved_identifier"):
        raise ValueError("a repaired result must keep the resolved identifier it replaces")
    title_fields = [key for key in TITLE_COMPARISON_FIELDS if original.get(key) is not None]
    if title_fields and (
        title_comparison_without_record(original)
        or repaired.get("matched_title") != original.get("matched_title")
    ):
        raise ValueError("a title comparison cannot follow a repair to another title")
    for key in (*CITATION_COMPARISON_FIELDS, *title_fields):
        if original.get(key) is not None:
            repaired[key] = copy.deepcopy(original[key])
    return repaired


def _repair_exception_result(resolve_result: dict, exc: Exception, trigger: str) -> dict:
    """Augment *resolve_result* with the exception its inline repair raised.

    The exception is persisted in both evidence_profile and attempts so it is
    visible in the DB without debug mode.  The repair produced nothing, so the
    resolution (its via, basis, matched title and identity) stays Resolve's.
    """
    details = _exception_payload(exc)
    return _with_repair_trace(resolve_result, "repair_exception", {
        "reason": f"repair exception: {details['type']}: {details['message']}",
        "exception": details,
    }, {"trigger": trigger, "exception": details})


def _with_repair_trace(resolve_result: dict, kind: str, attempt: dict, evidence: dict) -> dict:
    """*resolve_result* plus the attempt and evidence of a repair that changed nothing."""
    payload = {
        **resolve_result,
        "attempts": [
            *(resolve_result.get("attempts") or ()),
            {"status": kind, "via": kind, **attempt},
        ],
        "evidence_profile": {**(resolve_result.get("evidence_profile") or {}), kind: evidence},
        "checked_at": _now(),
    }
    # The attempt stream changed, so this overlay carries no decision trace of
    # its own; the store keeps the typed trace Resolve produced (its retraction
    # check included), whose attempt count is read from the current attempts.
    payload.pop("trace", None)
    return payload


def _repair_failed_result(resolve_result: dict, fetched: dict, trigger: str) -> dict:
    """Augment *resolve_result* with a repair_failed attempt so the DB shows
    that repair was tried and why it didn't improve the result."""
    return _with_repair_trace(resolve_result, "repair_failed", {
        "reason": (
            f"repair attempted via {fetched.get('method', 'unknown')} but "
            f"status was {fetched.get('status', 'unknown')}"
            + (f": {fetched['reason']}" if fetched.get("reason") else "")
        ),
    }, {
        "trigger": trigger,
        "fetch_status": fetched.get("status"),
        "fetch_method": fetched.get("method"),
        "fetch_reason": fetched.get("reason"),
    })
