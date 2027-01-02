#!/usr/bin/env python3
# core/infra/db/resolve/result_records.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolve-result row projections and export dictionaries."""

from __future__ import annotations

import copy
import sqlite3
from typing import Any, Mapping

from ..bibliographic_integrity_storage import read as _read_bibliographic_integrity
from ..coordinate_identity_proof_storage import (
    COORDINATE_IDENTITY_PROOF_FIELD,
    read_resolve_coordinate_identity_proof_record,
)
from ..models import ResolveResultRecord
from ..published_edition_storage import read as _read_published_edition_observation
from ..resolve_attempt_storage import read_resolve_attempts as _read_resolve_attempts
from ..resolve_title_alias_storage import (
    read_resolve_title_alias_binding as _read_resolve_title_alias_binding,
)
from ..resolve_title_discrepancy_storage import (
    read_resolve_title_discrepancy as _read_resolve_title_discrepancy,
)
from ..resolve_trace_storage import (
    read_resolution_trace as _read_resolution_trace,
    split_resolution_trace as _split_resolution_trace,
)
from ..selected_metadata_receipt_storage import read as _read_selected_metadata_receipt
from ..venue_notice_storage import read as _read_venue_notice
from .coordinate_certificates import _restore_registered_coordinate_certificate
from .evidence_profile_reader import _read_resolve_evidence_profile
from .fulltext_links import _read_resolve_fulltext_links
from .result_fields import read_resolver_fields as _read_resolver_fields
from .published_edition_context import (
    _persisted_strong_doi_identity,
    _persisted_strong_doi_identity_from_parts,
    _published_edition_resolution_context,
)

JsonDict = dict[str, Any]


def _resolve_result_record(
    row,
    conn: sqlite3.Connection,
    *,
    reference: Mapping[str, Any] | None = None,
) -> ResolveResultRecord:
    fulltext_links, auxiliary_links = _read_resolve_fulltext_links(conn, row["ref_id"])
    attempts = _read_resolve_attempts(conn, row["ref_id"])
    trace = None
    trace_sections = None
    trace = _read_resolution_trace(
        conn,
        row["ref_id"],
        expected_attempt_count=(len(attempts) if type(attempts) is list else None),
    )
    if trace is not None:
        if type(attempts) is not list:
            raise RuntimeError("produced resolution trace has no attempt list")
        trace_sections = _split_resolution_trace(trace)
    resolved_identifier = (
        {
            "type": row["resolved_identifier_type"],
            "value": row["resolved_identifier_value"],
            **(
                {"validated_via": row["resolved_identifier_validated_via"]}
                if row["resolved_identifier_validated_via"] is not None
                else {}
            ),
        }
        if row["resolved_identifier_type"] is not None
        else None
    )
    title_alias_binding = _read_resolve_title_alias_binding(
        conn,
        row["ref_id"],
        {
            "status": row["status"],
            "via": row["via"],
            "reference_status_tag": row["reference_status_tag"],
            "resolved_identifier": resolved_identifier,
        },
    )
    evidence_profile = _read_resolve_evidence_profile(conn, row["ref_id"])
    title_discrepancy_result = {
        "status": row["status"],
        "matched_title": row["matched_title"],
        "resolved_identifier": resolved_identifier,
        "evidence_profile": evidence_profile,
    }
    if title_alias_binding is not None:
        title_discrepancy_result.update(title_alias_binding)
    title_discrepancy = _read_resolve_title_discrepancy(
        conn,
        row["ref_id"],
        present=row["title_discrepancy_present"],
        reference=reference,
        result=title_discrepancy_result,
    )
    coordinate_proof, coordinate_proof_roles = read_resolve_coordinate_identity_proof_record(
        conn,
        row["ref_id"],
        reference=reference,
        selected_identifier=resolved_identifier,
    )
    if "evidence_profile" in coordinate_proof_roles:
        if not isinstance(evidence_profile, dict) or coordinate_proof is None:
            raise RuntimeError("selected coordinate proof evidence-profile carrier is missing")
        evidence_profile = copy.deepcopy(evidence_profile)
        evidence_profile[COORDINATE_IDENTITY_PROOF_FIELD] = copy.deepcopy(coordinate_proof)
    selected_metadata_receipt = _read_selected_metadata_receipt(conn, row["ref_id"])
    strong_identity = _persisted_strong_doi_identity_from_parts(
        row["status"], row["via"], row["resolution_basis"], trace,
    )
    published_edition_observation = _read_published_edition_observation(
        conn,
        row["ref_id"],
        reference=reference,
        resolution=_published_edition_resolution_context(
            row,
            resolved_identifier=resolved_identifier,
            selected_metadata_receipt=selected_metadata_receipt,
            attempts=attempts,
            title_alias_binding=title_alias_binding,
            strong_identity=strong_identity,
        ),
    )
    if (isinstance(resolved_identifier, dict)
            and resolved_identifier.get("validated_via")
            == "datacite:publisher_linked_pdf_relation"):
        if (published_edition_observation is None
                or published_edition_observation.get("binding_basis")
                != "publisher_linked_pdf_alternate_title"
                or strong_identity is None
                or strong_identity[1].get("scheme") != "doi"
                or str(strong_identity[1].get("value") or "").casefold()
                != str(resolved_identifier.get("value") or "").casefold()):
            raise RuntimeError("stored publisher-linked PDF identity lacks its matching observation or trace")
    resolver_fields = _read_resolver_fields(conn, row["ref_id"])
    identifiers = resolver_fields.pop("identifiers", None)
    if title_alias_binding is not None and title_alias_binding["identifiers"]:
        if identifiers != title_alias_binding["identifiers"]:
            raise RuntimeError("stored identifiers disagree with the title alias binding")
    return ResolveResultRecord(
        ref_id=row["ref_id"],
        status=row["status"],
        via=row["via"],
        matched_title=row["matched_title"],
        abstract=row["abstract"],
        abstract_via=row["abstract_via"],
        retracted=bool(row["retracted"]),
        fulltext_exists={"true": True, "false": False, "unknown": "unknown", "null": None}[row["fulltext_exists"]],
        oa_status=row["oa_status"],
        work_type=row["work_type"],
        resolution_basis=row["resolution_basis"],
        existence_confidence=row["existence_confidence"],
        reason=row["reason"],
        reference_status_tag=row["reference_status_tag"],
        fabrication_risk=row["fabrication_risk"],
        resolved_identifier=resolved_identifier,
        tag_reason=row["tag_reason"],
        fulltext_links=fulltext_links,
        auxiliary_fulltext_links=auxiliary_links,
        evidence_profile=evidence_profile,
        attempts=attempts,
        trace=trace,
        resolver_attempts=(
            trace_sections["resolver_attempts"] if trace_sections is not None
            else None
        ),
        identifier_validations=(
            trace_sections["identifier_validations"] if trace_sections is not None
            else None
        ),
        retraction_checks=(
            trace_sections["retraction_checks"] if trace_sections is not None
            else None
        ),
        weak_corroboration_events=(
            trace_sections["weak_corroboration_events"] if trace_sections is not None
            else None
        ),
        matched_title_aliases=(
            title_alias_binding["matched_title_aliases"]
            if title_alias_binding is not None else None
        ),
        identifiers=identifiers,
        updated_at=row["updated_at"],
        coordinate_identity_proof=coordinate_proof,
        coordinate_identity_proof_roles=coordinate_proof_roles,
        title_discrepancy=title_discrepancy,
        bibliographic_integrity=_read_bibliographic_integrity(conn, row["ref_id"]),
        selected_metadata_receipt=selected_metadata_receipt,
        venue_notice=_read_venue_notice(conn, row["ref_id"]),
        published_edition_observation=published_edition_observation,
        library_checked_at=row["library_checked_at"] if row["library_reused"] else None,
        resolver_fields=resolver_fields or None,
    )


def _resolve_result_export_dict(row: ResolveResultRecord) -> JsonDict:
    evidence_profile = row.evidence_profile or {}
    evidence_profile = _restore_registered_coordinate_certificate(
        row, evidence_profile,
    )
    payload = {
        "ref_id": row.ref_id,
        "status": row.status,
        "via": row.via,
        "matched_title": row.matched_title,
        "abstract": row.abstract,
        "abstract_via": row.abstract_via,
        "retracted": row.retracted,
        "fulltext_exists": row.fulltext_exists,
        "oa_status": row.oa_status,
        "work_type": row.work_type,
        "resolution_basis": row.resolution_basis,
        "existence_confidence": row.existence_confidence,
        "reason": row.reason,
        "reference_status_tag": row.reference_status_tag,
        "fabrication_risk": row.fabrication_risk,
        "tag_reason": row.tag_reason,
        "fulltext_links": row.fulltext_links,
        "auxiliary_fulltext_links": row.auxiliary_fulltext_links,
        "evidence_profile": evidence_profile,
        "attempts": row.attempts,
        "trace": row.trace,
        "resolver_attempts": row.resolver_attempts,
        "identifier_validations": row.identifier_validations,
        "retraction_checks": row.retraction_checks,
        "weak_corroboration_events": row.weak_corroboration_events,
        "bibliographic_integrity": row.bibliographic_integrity,
        "selected_metadata_receipt": row.selected_metadata_receipt,
        "checked_at": row.updated_at,
    }
    if row.library_checked_at is not None:
        payload["library_reuse"] = True
        payload["library_checked_at"] = row.library_checked_at
    if row.venue_notice is not None:
        payload["venue_notice"] = row.venue_notice
    if row.published_edition_observation is not None:
        payload["published_edition_observation"] = row.published_edition_observation
    if row.coordinate_identity_proof is not None and "top" in row.coordinate_identity_proof_roles:
        payload[COORDINATE_IDENTITY_PROOF_FIELD] = row.coordinate_identity_proof
    if row.title_discrepancy is not None:
        payload["title_discrepancy"] = row.title_discrepancy
    if "evidence_payload" in row.coordinate_identity_proof_roles:
        evidence_payload = {
            "fulltext_links": row.fulltext_links or [],
            "auxiliary_fulltext_links": row.auxiliary_fulltext_links or [],
            "oa_status": row.oa_status or "unknown",
            "fulltext_exists": row.fulltext_exists,
            "abstract": row.abstract,
            "matched_title": row.matched_title,
            "work_type": row.work_type,
            "via": row.via,
        }
        if evidence_profile.get("fulltext_availability") is not None:
            evidence_payload["fulltext_availability"] = evidence_profile["fulltext_availability"]
        if row.matched_title_aliases:
            evidence_payload["matched_title_aliases"] = row.matched_title_aliases
        if row.coordinate_identity_proof is not None:
            evidence_payload[COORDINATE_IDENTITY_PROOF_FIELD] = row.coordinate_identity_proof
        payload["evidence_payload"] = evidence_payload
    if row.resolved_identifier is not None:
        payload["resolved_identifier"] = row.resolved_identifier
    if row.matched_title_aliases:
        payload["matched_title_aliases"] = row.matched_title_aliases
    if row.identifiers:
        payload["identifiers"] = row.identifiers
    if row.resolver_fields:
        payload.update(copy.deepcopy(row.resolver_fields))
    if evidence_profile.get("fulltext_availability") is not None:
        payload["fulltext_availability"] = evidence_profile["fulltext_availability"]
    strong_identity = _persisted_strong_doi_identity(row)
    if strong_identity is not None:
        identity_state, identity = strong_identity
        payload["identity_state"] = identity_state
        payload["identity"] = identity
    return payload

