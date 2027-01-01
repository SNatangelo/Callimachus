#!/usr/bin/env python3
# core/report/markdown/existence_labels.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Existence label shown next to each cited reference in the Markdown report."""

from __future__ import annotations

from core.resolve.bibliographic_verdict import (
    _UNCONFIRMED_WORK_TAGS, _WORK_NOT_CONFIRMED, LEVEL_CODES, bibliographic_verdict,
)
from core.report.rollup import (  # noqa: F401  (retraction_check_* re-exported for callers)
    cited_work_retracted,
    foreign_record_retracted,
    retraction_check_expected,
    retraction_check_missing,
    retraction_unverifiable,
)

_STATUS_LABELS = {
    "resolved": "✅ exists",
    "not_found": "❌ NOT found (possible fabrication)",
    "identifier_mismatch": "❌ DOI/PMID resolves to a DIFFERENT work (possibly wrong DOI)",
    "unverified": "❔ not automatically verified (search online)",
    "unresolved": "· unresolved (transient)",
    "skipped": "· skipped",
}


RETRACTION_NOT_CHECKED = "⚠️ retraction not checked"
RETRACTION_UNVERIFIABLE = (
    "⚠️ retraction unverifiable (a record not admitted as the cited work is flagged retracted)"
)


def retraction_check_note(ref: dict | None, ex: dict) -> str:
    """The note for a resolved source whose retraction status is not known."""
    if retraction_unverifiable(ex):
        return RETRACTION_UNVERIFIABLE
    return RETRACTION_NOT_CHECKED if retraction_check_expected(ref, ex) else ""


# fetch_repaired: Fetch stored a corroborated full text of the work.
_ADMITTED_TAGS = ("verified", "weakly_verified", "fetch_repaired")
_CONTRADICTED = "⚠️ contradicted by recorded evidence"


def _resolved_label(ex: dict, ref: dict | None) -> str:
    """The label of a resolved record, from the tag and verdict of the HTML badge.

    An admitted record keeps "exists" unless the HTML says recorded evidence
    contradicts it (a contradicted single field is a field error, not that).
    Any other record the HTML does not present as the cited work is not verified.
    """
    tag = ex.get("reference_status_tag")
    code = bibliographic_verdict(ex, reference=ref)["code"]
    if tag in _ADMITTED_TAGS:
        return _CONTRADICTED if code == "refuted_by_evidence" else _STATUS_LABELS["resolved"]
    if tag in _UNCONFIRMED_WORK_TAGS or code in _WORK_NOT_CONFIRMED:
        return _STATUS_LABELS["unverified"]
    return _STATUS_LABELS["resolved"]


def shown_verdict(ex: dict | None, **context: object) -> dict:
    """The verdict of the HTML badge, never above what report.md says of the same record.

    With no work confirmed, a contradicted future year would read "error in a
    field" there and "not verified" here: the more prudent words stand in both.
    A retraction of the other work a wrong identifier leads to is not the cited one's.
    """
    if ex and foreign_record_retracted(ex):
        ex = {**ex, "retracted": False}
    verdict = bibliographic_verdict(ex, **context)
    if verdict["code"] == "field_error" and ex.get("reference_status_tag") in _UNCONFIRMED_WORK_TAGS:
        return {**verdict, "level": LEVEL_CODES["not_verified"], "code": "not_verified"}
    return verdict


def record_not_accepted(ex: dict, ref: dict | None = None) -> bool:
    """Whether a resolved record's label says not verified: counts and lists follow it."""
    return (ex.get("status") == "resolved" and not cited_work_retracted(ex)
            and _resolved_label(ex, ref) == _STATUS_LABELS["unverified"])


def evidence_confirms_identity(ex: dict) -> bool:
    """What the HTML page concludes from the identity evidence alone."""
    adjudication = (ex.get("evidence_profile") or {}).get("bibliographic_adjudication")
    if isinstance(adjudication, dict):
        return adjudication.get("identity_status") in {"identified", "identified_with_errors"}
    return ex.get("status") == "resolved"


def identity_confirmation_withdrawn(ex: dict, ref: dict | None = None) -> bool:
    """A source the evidence would confirm, though its label says not verified."""
    return evidence_confirms_identity(ex) and record_not_accepted(ex, ref)


def existence_label(ex: dict, external_label: str | None, ref: dict | None = None) -> str:
    """Return the per-citation existence label for one resolve result."""
    ax_exist = _STATUS_LABELS.get(ex.get("status"), "· n/a")
    if ex.get("status") == "unverified" and external_label:
        ax_exist = f"✅ {external_label}"
    if ex.get("status") == "resolved":
        ax_exist = _resolved_label(ex, ref)
        if ex.get("title_flag") == "warn":
            ax_exist += " · ⚠️ title does not fully match the DOI"
    if ex.get("existence_corroboration") == "searched_not_found":
        ax_exist = ("⚠️ book NOT found in OpenLibrary or Google Books "
                    "(existence not corroborated — verify manually)")
    if cited_work_retracted(ex) and ex.get("status") in ("not_found", "identifier_mismatch"):
        ax_exist += " · cited work **RETRACTED**"
    elif cited_work_retracted(ex):
        ax_exist = "❌ exists but **RETRACTED**"
    elif foreign_record_retracted(ex):
        ax_exist += " · the work it resolves to is **RETRACTED**"
    elif retraction_check_note(ref, ex):
        ax_exist = f"{ax_exist} · {retraction_check_note(ref, ex)}"
    return ax_exist
