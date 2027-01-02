#!/usr/bin/env python3
# core/resolve/decision_trace.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence payload, retraction payload and stage-trace builders."""

from __future__ import annotations

try:
    from .resolve_types import (
        EvidencePayload,
        Identity,
        IdentityState,
        Retraction,
        StageRecord,
    )
    from .decision_identity_values import _declared_identity
    from .retraction_basis import AUTHORITY_BASES, known_basis
    from .retraction_signals import RETRACTION_BASIS_RETRACTION_WATCH
except ImportError:  # direct execution fallback
    from resolve.resolve_types import (
        EvidencePayload,
        Identity,
        IdentityState,
        Retraction,
        StageRecord,
    )
    from resolve.decision_identity_values import _declared_identity
    from resolve.retraction_basis import AUTHORITY_BASES, known_basis
    from resolve.retraction_signals import RETRACTION_BASIS_RETRACTION_WATCH


def _evidence_payload_from_resolution(meta: dict, *, via: str | None) -> dict:
    payload = EvidencePayload(
        fulltext_links=list(meta.get("fulltext_links") or []),
        auxiliary_fulltext_links=list(meta.get("auxiliary_fulltext_links") or []),
        oa_status=str(meta.get("oa_status") or "unknown"),
        fulltext_exists=meta.get("fulltext_exists", "unknown"),
        abstract=meta.get("abstract"),
        matched_title=meta.get("matched_title"),
        work_type=meta.get("work_type"),
        via=via,
        fulltext_availability=meta.get("fulltext_availability"),
        matched_title_aliases=meta.get("matched_title_aliases"),
        coordinate_identity_proof=meta.get("coordinate_identity_proof"),
    )
    return payload.to_dict()


# Provider records whose own metadata is read for a retraction signal.
_CROSSREF_RECORD_VIAS = frozenset({"crossref", "crossref_metadata", "identifier_validation:crossref"})
_EUROPEPMC_RECORD_VIAS = frozenset({"europepmc"})
# OpenAlex ``is_retracted`` is positive evidence only: its absence is not a check.
# PubMed's retraction data is positive evidence only too: a record without the
# flag is not a completed negative check.
_POSITIVE_ONLY_RECORD_VIAS = frozenset({"openalex_search", "openalex", "pubmed"})
_RETRACTION_EVIDENCE_VIAS = _CROSSREF_RECORD_VIAS | _EUROPEPMC_RECORD_VIAS | _POSITIVE_ONLY_RECORD_VIAS


def _retraction_registry_available() -> bool:
    try:
        from . import retraction_watch
    except ImportError:  # direct execution fallback
        from resolve import retraction_watch
    return retraction_watch.status()["available"] is True


def _retraction_registry_reinstated(ref: dict | None, result: dict) -> bool:
    """Retraction Watch lists a DOI of the selected work as reinstated (informational)."""
    try:
        from . import retraction_watch
        from .metadata_alias_merge import selected_work_identity
        from .metadata_enrichment import _selected_work_dois
    except ImportError:  # direct execution fallback
        from resolve import retraction_watch
        from resolve.metadata_alias_merge import selected_work_identity
        from resolve.metadata_enrichment import _selected_work_dois
    # A DOI that enrichment copied from another record is not the selected work's.
    view = selected_work_identity(result)
    return any(
        retraction_watch.is_reinstated(doi)
        for doi in sorted(_selected_work_dois(ref if isinstance(ref, dict) else {}, view))
    )


def _flagging_attempts(current: dict, attempts: list[dict], ref: dict | None) -> list[dict]:
    """Provider attempts whose retraction flag is evidence about the selected work.

    The attempt must be ``resolved`` and share a DOI or PMID with the selected
    result: a recovered identifier error keeps the wrong DOI's retracted record
    among the attempts, and that record says nothing about the selected work.
    Identifiers that enrichment copied from other records onto the result do
    not count (``selected_work_identity``): a record sharing only those is
    another work's.
    """
    try:
        from .metadata_alias_merge import selected_work_identity
        from .metadata_enrichment import _identity_keys
    except ImportError:  # direct execution fallback
        from resolve.metadata_alias_merge import selected_work_identity
        from resolve.metadata_enrichment import _identity_keys
    declared = ref if isinstance(ref, dict) else None
    selected_keys = _identity_keys(selected_work_identity(current), declared)
    return [
        attempt for attempt in attempts
        if isinstance(attempt, dict)
        and attempt.get("status") == "resolved"
        and attempt.get("retracted") is True
        and str(attempt.get("via") or "") in _RETRACTION_EVIDENCE_VIAS
        and selected_keys & _identity_keys(attempt, declared)
    ]


def _retraction_bases(current: dict, flagging: list[dict]) -> tuple[list[str], bool]:
    """Recorded bases of the records that flag the selected work, and whether any
    flagging record carries none (OpenAlex, legacy or Library-reused results).

    *flagging* is the bound attempts from ``_flagging_attempts``."""
    bases: list[str] = []
    unbased = False
    records = ([current] if current.get("retracted") is True else []) + flagging
    for record in records:
        basis = known_basis(record.get("retraction_basis"))
        if basis is None:
            unbased = True
        else:
            bases.append(basis)
    return bases, unbased


def _selected_doi(result: dict) -> str | None:
    resolved = result.get("resolved_identifier")
    identifiers = result.get("identifiers")
    for value in (
        result.get("doi"),
        identifiers.get("doi") if isinstance(identifiers, dict) else None,
        resolved.get("value") if isinstance(resolved, dict) and resolved.get("type") == "doi" else None,
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _crossref_record_read_for_selected_work(result: dict) -> bool:
    """The selected work's own Crossref record was read and evaluated."""
    if str(result.get("via") or "") in _CROSSREF_RECORD_VIAS:
        return True
    resolved = result.get("resolved_identifier")
    validated_via = resolved.get("validated_via") if isinstance(resolved, dict) else None
    return (
        isinstance(resolved, dict)
        and resolved.get("type") == "doi"
        and isinstance(validated_via, str)
        and (validated_via == "crossref" or validated_via.startswith("crossref:"))
    )


def _retraction_payload(
    result: dict | None, attempts: list[dict], *, registry_available: bool | None = None,
    ref: dict | None = None, withhold_retraction: bool = False,
) -> dict:
    """Retraction check outcome for the selected work.

    ``retracted`` is positive evidence and is attributed to the provider record
    that carried it, else to Retraction Watch.  ``not_retracted`` needs a check
    that ran on the selected work: its Crossref record was read, or its
    Europe PMC record (bound by DOI) was read while Retraction Watch data was
    available.  Anything else is ``unknown``: a check that did not run never
    reads as clean.  A recovered identifier error flagged retracted is still
    ``retracted`` (positive evidence), but a recovered work that is not flagged
    stays ``unknown``.  So does a metadata-search record whose identity did not
    pass admission (*withhold_retraction*), flagged or not: it is not shown to be
    the cited work, and a flag on it stays only in the attempts.

    When retracted, ``checked_via`` follows the recorded retraction basis:
    ``authority_metadata`` when a flagging record carries an authority basis
    (structured data or a title marker), ``retraction_watch`` when every
    recorded basis is Retraction Watch and no flagging record lacks one;
    otherwise (OpenAlex, legacy or Library-reused results) the provider-record
    rule applies.  ``registry_available`` records whether Retraction Watch data
    was usable; ``registry_reinstated`` is set only on a retracted work that the
    registry lists as reinstated and never changes the retraction.

    Crossref's production REST API merges Retraction Watch retractions into
    ``updated-by`` (source ``retraction-watch``), so a read Crossref record is a
    completed check even when the separate Retraction Watch CSV is unavailable.
    """
    current = result or {}
    available = (
        _retraction_registry_available() if registry_available is None else registry_available
    )
    recovered = current.get("identifier_error_recovered") is True
    retracted = bool(current.get("retracted"))
    evidence_attempt = None
    if withhold_retraction or (recovered and not retracted):
        checked_via, status = "none", "unknown"
    elif retracted:
        flagging = _flagging_attempts(current, attempts, ref)
        evidence_attempt = flagging[0] if flagging else None
        authority = (
            evidence_attempt is not None
            or str(current.get("via") or "") in _RETRACTION_EVIDENCE_VIAS
        )
        bases, unbased = _retraction_bases(current, flagging)
        if any(basis in AUTHORITY_BASES for basis in bases):
            authority = True
        elif bases and not unbased and set(bases) == {RETRACTION_BASIS_RETRACTION_WATCH}:
            authority = False
        checked_via = "authority_metadata" if authority else "retraction_watch"
        status = "retracted"
    elif current.get("status") == "resolved" and "retracted" in current and (
        _crossref_record_read_for_selected_work(current)
        or (
            str(current.get("via") or "") in _EUROPEPMC_RECORD_VIAS
            and _selected_doi(current) is not None
            and (
                available
            )
        )
    ):
        checked_via, status = "authority_metadata", "not_retracted"
        evidence_attempt = {"via": current.get("via")}
        if str(current.get("via") or "") not in _CROSSREF_RECORD_VIAS | _EUROPEPMC_RECORD_VIAS:
            evidence_attempt = {"via": "crossref"}
    else:
        checked_via, status = "none", "unknown"
    payload = Retraction(
        status=status,
        checked_via=checked_via,
        evidence={
            "retracted": status == "retracted",
            "resolver_via": current.get("content_via") or current.get("via"),
            "attempt_via": None if evidence_attempt is None else evidence_attempt.get("via"),
        },
        registry_available=available is True,
        registry_reinstated=(
            status == "retracted" and available is True
            and _retraction_registry_reinstated(ref, current)
        ),
    )
    return payload.to_dict()


def _append_stage(trace_rows: list[dict], stage: str, outcome: str, detail: dict, position: int) -> None:
    row = StageRecord(
        stage=stage,
        outcome=outcome,
        detail=detail,
        at=f"stage_{position:02d}",
    )
    trace_rows.append(row.to_dict())


def _resolution_trace(
    ref: dict,
    result: dict | None,
    attempts: list[dict],
    *,
    status: str,
    via: str | None,
    reference_status_tag: str | None,
    fabrication_risk: str | None,
    resolution_basis: str | None,
    identity: Identity,
    identity_state: str,
    retraction: dict,
) -> list[dict]:
    trace_rows: list[dict] = []
    declared = _declared_identity(ref)
    position = 1

    _append_stage(
        trace_rows,
        "declared_present",
        "present" if declared.scheme != "none" else "absent",
        declared.to_dict(),
        position,
    )
    position += 1

    if declared.is_strong:
        _append_stage(
            trace_rows,
            "declared_cache_lookup",
            "not_checked",
            {"reason": "resolver has no declared-identity cache gate"},
            position,
        )
        position += 1

        if status == "resolved" and identity_state == IdentityState.RESOLVED_STRONG_DECLARED.value:
            declared_outcome = "matched"
        elif status in ("not_found", "identifier_mismatch"):
            declared_outcome = "failed"
        else:
            declared_outcome = "inconclusive"
        _append_stage(
            trace_rows,
            "declared_validation",
            declared_outcome,
            {"status": status, "via": via},
            position,
        )
        position += 1

    if identity_state == IdentityState.RESOLVED_STRONG_DISCOVERED.value:
        _append_stage(
            trace_rows,
            "strong_discovery",
            "found",
            identity.to_dict(),
            position,
        )
        position += 1
        _append_stage(
            trace_rows,
            "discovered_validation",
            "matched",
            {"status": status, "via": via},
            position,
        )
        position += 1

    if identity_state in {
        IdentityState.RESOLVED_STRONG_DECLARED.value,
        IdentityState.RESOLVED_STRONG_DISCOVERED.value,
    }:
        _append_stage(
            trace_rows,
            "strong_confirmed",
            "confirmed",
            {"identity_state": identity_state, "resolution_basis": resolution_basis},
            position,
        )
        position += 1
    else:
        _append_stage(
            trace_rows,
            "weak_aggregation",
            identity_state,
            {
                "status": status,
                "reference_status_tag": reference_status_tag,
                "fabrication_risk": fabrication_risk,
            },
            position,
        )
        position += 1

    _append_stage(
        trace_rows,
        "retraction_check",
        str(retraction.get("status") or "unknown"),
        {
            "checked_via": retraction.get("checked_via"),
            "retracted": bool((retraction.get("evidence") or {}).get("retracted")),
            "registry_available": retraction.get("registry_available") is True,
            "registry_reinstated": retraction.get("registry_reinstated") is True,
        },
        position,
    )
    position += 1

    _append_stage(
        trace_rows,
        "final_resolution",
        identity_state,
        {
            "status": status,
            "via": via,
            "attempt_count": len(attempts),
        },
        position,
    )
    return trace_rows
