#!/usr/bin/env python3
# core/app/phases/resolve_manuscript.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Manuscript-level resolve steps: manuscript title, pointer notes, cross-references, cached NeurIPS editions."""

from __future__ import annotations

import logging
from importlib import import_module

from core.resolve import (
    manuscript_identity as _manuscript_identity,
    service as _resolve,
    sources as _resolve_sources,
    transport_telemetry,
)
from core.app.runtime.repository import _now


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


def _resolve_manuscript_title(run: str) -> None:
    """Resolve the uploaded manuscript's title once from Parse-owned evidence."""
    repo = _phase()._repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        identity = repo.manuscript_identity_payload()
        manuscript_text = repo.get_manuscript_text() or ""
    finally:
        repo.close()
    if (
        identity is None
        or identity.get("resolution_status") != "not_attempted"
        or not identity.get("identifiers")
    ):
        return
    from core.resolve import transport_telemetry

    with transport_telemetry.bind_run(
        run, manuscript_input_sha256=identity["input_sha256"],
    ):
        update = _manuscript_identity.resolve_manuscript_identity(
            identity,
            manuscript_text,
            resolve_ref=_resolve.resolve,
            probe_document=_resolve_sources.manuscript_title_identity_probe,
        )
    if update is None:
        return
    repo = _phase()._repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        # Re-read the state at the write boundary so a resumed invocation never
        # overwrites a completed manuscript identity decision.
        current = repo.manuscript_identity_payload()
        if current is not None and current.get("resolution_status") == "not_attempted":
            repo.set_manuscript_identity_resolution(update)
    finally:
        repo.close()


def _record_manuscript_pointer(st: dict, run: str, ref: dict) -> None:
    """Record a note that points at the manuscript's own prose, without a lookup.

    `status` stays "unverified" — nothing has been verified, and this must never
    read as a verdict.  What changes is the REASON: the note is not an external
    source that went missing, so `fabrication_risk` is "low" rather than the
    "unknown" a failed search leaves behind, and no missing work is implied.
    """
    _phase()._persist_resolve_with_bibliographic_integrity(run, ref, {
        "status": "unverified",
        "resolution_basis": "manuscript_pointer",
        "via": "manuscript_pointer",
        "reason": ("points at a section of this manuscript, not at an external "
                   "source; nothing to resolve"),
        "reference_status_tag": "manuscript_pointer",
        "fabrication_risk": "low",
        "existence_confidence": "not_applicable",
        "fulltext_exists": False,
        "attempts": [],
        "checked_at": _now(),
    }, trace_state="trace_not_produced")


def _inherit_cross_reference(
    st: dict, run: str, ref: dict, antecedent_id: str, antecedent_number
) -> bool:
    """Copy the antecedent's persisted resolve result onto a back-reference note.

    Returns True when the inheritance was performed (a resolve result now
    exists for *ref*, with resolution_basis="cross_reference"). Returns False
    when the antecedent has no persisted resolve result at all, in which case
    the caller must fall back to resolving *ref* through the normal pipeline
    -- never fabricate a resolution.
    """
    repo = _phase()._repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        rec = repo.get_resolve_result(antecedent_id)
    finally:
        repo.close()
    if rec is None:
        return False
    inherited = {
        "status": rec.status,
        "matched_title": rec.matched_title,
        "abstract": rec.abstract,
        "abstract_via": rec.abstract_via,
        "retracted": rec.retracted,
        "fulltext_exists": rec.fulltext_exists,
        "oa_status": rec.oa_status,
        "work_type": rec.work_type,
        "existence_confidence": rec.existence_confidence,
        "reference_status_tag": rec.reference_status_tag,
        "fabrication_risk": rec.fabrication_risk,
        "fulltext_links": rec.fulltext_links,
        "auxiliary_fulltext_links": rec.auxiliary_fulltext_links,
        "evidence_profile": rec.evidence_profile,
        "attempts": rec.attempts,
        # A Library date is reported only beside the note that was reused.
        **({"checked_at": rec.updated_at} if rec.library_checked_at is None else {}),
        "resolution_basis": "cross_reference",
        "via": f"cross_reference:note_{antecedent_number}",
        "reason": f"back-reference to note {antecedent_number}; resolution inherited from it",
    }
    _phase()._persist_or_block(st, run, ref, inherited, trace_state="trace_not_produced")
    return True


def _record_cached_neurips_editions(run: str, references: list[dict], index_session) -> None:
    """Attach documentary NeurIPS observations using only this phase's cached indexes."""
    catalogs = index_session.snapshot_cached_catalogs()
    if not catalogs:
        return
    refs_by_id = {str(ref.get("id")): ref for ref in references if ref.get("id") is not None}
    repo = _phase()._repo_open(run)
    if repo is None:
        return
    try:
        for result in repo.list_resolve_results():
            if (result.status != "resolved" or result.retracted or result.via != "datacite"
                    or (result.selected_metadata_receipt is not None
                        and not (isinstance(result.selected_metadata_receipt, dict)
                                 and result.selected_metadata_receipt.get("provider") == "datacite"))
                    or result.published_edition_observation is not None):
                continue
            reference = refs_by_id.get(result.ref_id)
            if reference is None:
                continue
            resolution = vars(result)
            try:
                with transport_telemetry.bind_run(run, ref_id=result.ref_id):
                    notice = _phase().published_edition_notice(
                        reference,
                        resolution,
                        _resolve._get_bytes_with_final_url,
                        neurips_catalogs=catalogs,
                    )
                observation = notice.get("published_edition_observation")
                payloads = notice.get("published_edition_payloads")
                if observation is not None:
                    repo.record_published_edition_observation(
                        result.ref_id, observation, payloads,
                    )
            except (OSError, TypeError, ValueError, RecursionError) as exc:
                logging.getLogger(__name__).warning(
                    "Cached NeurIPS edition could not be documented (%s)", type(exc).__name__,
                )
    finally:
        repo.close()
