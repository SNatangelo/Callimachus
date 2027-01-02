#!/usr/bin/env python3
# core/infra/db/resolve/resolve_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository resolve results, published-edition observations and resolution traces (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

from typing import Any, Mapping
from core.infra.db.resolve_attempt_storage import (
    read_resolve_attempts as _read_resolve_attempts,
    replace_resolve_attempts as _replace_resolve_attempts,
    validate_resolve_attempts as _validate_resolve_attempts,
)
from core.infra.db.coordinate_identity_proof_storage import (
    normalize_coordinate_identity_proof_carriers,
    replace_resolve_coordinate_identity_proof,
    sanitize_coordinate_identity_proof_boundary,
)
from core.infra.db.resolve_title_alias_storage import (
    prepare_title_alias_binding as _prepare_title_alias_binding,
    read_resolve_title_alias_binding as _read_resolve_title_alias_binding,
    replace_resolve_title_alias_binding as _replace_resolve_title_alias_binding,
)
from core.infra.db.resolve_title_discrepancy_storage import (
    replace_resolve_title_discrepancy as _replace_resolve_title_discrepancy,
)
from core.infra.db.bibliographic_integrity_storage import (
    replace as _replace_bibliographic_integrity,
    validate as _validate_bibliographic_integrity,
)
from core.infra.db.selected_metadata_receipt_storage import (
    read as _read_selected_metadata_receipt,
    replace as _replace_selected_metadata_receipt,
    validate as _validate_selected_metadata_receipt,
)
from core.infra.db.venue_notice_storage import (
    replace as _replace_venue_notice,
    validate as _validate_venue_notice,
    validate_result_binding as _validate_venue_notice_result_binding,
)
from core.infra.db.published_edition_storage import (
    exists as _has_published_edition_observation,
    replace as _replace_published_edition_observation,
    validate as _validate_published_edition_observation,
)
from core.infra.db.resolve_trace_storage import (
    read_resolution_trace as _read_resolution_trace,
    replace_resolution_trace as _replace_resolution_trace,
    split_resolution_trace as _split_resolution_trace,
    validate_resolution_trace as _validate_resolution_trace,
)
from core.infra.db.models import ResolveResultRecord
from core.infra.db.resolve.result_fields import (
    prepare_resolver_fields as _prepare_resolver_fields,
    replace_resolver_fields as _replace_resolver_fields,
    validate_payload_keys as _validate_resolve_payload_keys,
)
from core.infra.db.resolve.coordinate_certificates import (
    _prepare_resolve_evidence_profile_for_storage,
)
from core.infra.db.resolve.evidence_store import _replace_resolve_evidence_profile
from core.infra.db.resolve.fulltext_links import (
    _replace_resolve_fulltext_links,
    _validate_resolve_fulltext_payload,
)
from core.infra.db.resolve.published_edition_context import (
    _persisted_strong_doi_identity_from_parts,
    _published_edition_resolution_context,
)
from core.infra.db.resolve.result_records import _resolve_result_export_dict, _resolve_result_record
from core.infra.db.value_contracts import (
    _clean_text, _sanitize_json_value, _validate_identifier, _validate_library_checked_at,
)
from core.infra.db.repository_helpers import _now, _validate_resolved_identifier

JsonDict = dict[str, Any]


def upsert_resolve_result(
    repo,
    ref_id: str,
    payload: JsonDict,
    *,
    trace_state: str = "preserve",
) -> JsonDict | None:
    ref_id = _validate_identifier("ref_id", ref_id)
    if trace_state not in {"preserve", "produced", "trace_not_produced"}:
        raise ValueError("unknown resolution trace state")
    if not isinstance(payload, Mapping):
        raise ValueError("resolve result must be an object")
    _validate_resolve_payload_keys(payload)
    if "ref_id" in payload and payload["ref_id"] != ref_id:
        raise ValueError("resolve result belongs to another reference")
    resolver_fields = _prepare_resolver_fields(payload)
    evidence_payload = payload.get("evidence_payload")
    if isinstance(evidence_payload, Mapping):
        payload = dict(payload)
        for key in (
            "fulltext_links", "auxiliary_fulltext_links", "fulltext_exists",
            "oa_status", "abstract", "matched_title", "work_type",
        ):
            if key not in payload and key in evidence_payload:
                payload[key] = evidence_payload[key]
    attempts = sanitize_coordinate_identity_proof_boundary(
        payload.get("attempts"), _sanitize_json_value,
    )
    attempt_rows = _validate_resolve_attempts(attempts)
    trace_rows = None
    trace_sections = None
    if trace_state == "produced":
        if attempt_rows is None or "trace" not in payload:
            raise ValueError("produced resolution requires attempts and trace")
        trace_rows = _validate_resolution_trace(
            payload["trace"], expected_attempt_count=len(attempt_rows),
        )
        trace_sections = _split_resolution_trace(trace_rows)
    elif trace_state == "trace_not_produced":
        if "trace" in payload and payload["trace"] is not None:
            raise ValueError("trace-not-produced resolution contains a trace")
        trace_sections = {
            "trace": None,
            "resolver_attempts": None,
            "identifier_validations": None,
            "retraction_checks": None,
            "weak_corroboration_events": None,
        }
    fulltext_exists, link_sets = _validate_resolve_fulltext_payload(payload)
    coordinate_proof, coordinate_proof_roles = normalize_coordinate_identity_proof_carriers(
        payload,
    )
    evidence_profile = _prepare_resolve_evidence_profile_for_storage(
        payload, payload.get("evidence_profile"), attempts,
    )
    resolved_identifier = _validate_resolved_identifier(payload.get("resolved_identifier"))
    published_edition_observation = _validate_published_edition_observation(
        payload.get("published_edition_observation"),
    )
    alternate_pdf_marker = (
        resolved_identifier.get("validated_via")
        if isinstance(resolved_identifier, dict) else None
    ) == "datacite:publisher_linked_pdf_relation"
    if alternate_pdf_marker:
        if (trace_state != "produced"
                or not isinstance(published_edition_observation, dict)
                or published_edition_observation.get("binding_basis")
                != "publisher_linked_pdf_alternate_title"):
            raise ValueError("publisher-linked PDF admission requires its produced trace and v2 observation")
        trace_identity = _persisted_strong_doi_identity_from_parts(
            payload.get("status"), payload.get("via"),
            payload.get("resolution_basis"), trace_rows,
        )
        if (trace_identity is None
                or trace_identity[1].get("scheme") != "doi"
                or str(trace_identity[1].get("value") or "").casefold()
                != str(resolved_identifier.get("value") or "").casefold()):
            raise ValueError("publisher-linked PDF marker is not bound to the produced strong-identity trace")
    proof_reference = None
    proof_trace_state = trace_state
    if coordinate_proof is not None:
        reference_record = repo.get_effective_reference(ref_id)
        if reference_record is None:
            raise ValueError("selected coordinate proof reference is missing")
        proof_reference = vars(reference_record)
        if proof_trace_state == "preserve":
            trace_row = repo._conn.execute(
                "SELECT state FROM resolve_trace_state WHERE ref_id=?", (ref_id,),
            ).fetchone()
            proof_trace_state = (
                trace_row["state"] if trace_row is not None else "trace_not_produced"
            )
    title_aliases, title_alias_identifiers = _prepare_title_alias_binding({
        **payload,
        "resolved_identifier": resolved_identifier,
    })
    title_discrepancy = payload.get("title_discrepancy")
    bibliographic_integrity = _validate_bibliographic_integrity(
        payload.get("bibliographic_integrity"),
    )
    library_reuse = payload.get("library_reuse", False)
    if type(library_reuse) is not bool:
        raise ValueError("library_reuse must be a boolean")
    # A reused resolution keeps its original provider check time as its
    # checked_at; that instant is the date the report shows.
    library_checked_at = (
        _validate_library_checked_at(payload.get("checked_at"), "checked_at")
        if library_reuse else None
    )
    selected_metadata_receipt = _validate_selected_metadata_receipt(
        payload.get("selected_metadata_receipt"),
    )
    venue_notice = _validate_venue_notice(payload.get("venue_notice"))
    venue_notice_payloads = payload.get("venue_notice_payloads")
    published_edition_observation = _validate_published_edition_observation(
        payload.get("published_edition_observation"),
    )
    published_edition_payloads = payload.get("published_edition_payloads")
    if isinstance(payload.get("evidence_payload"), Mapping) and "title_discrepancy" in payload["evidence_payload"]:
        raise ValueError("title discrepancy must use its selected top-level field")
    if isinstance(payload.get("evidence_profile"), Mapping) and "title_discrepancy" in payload["evidence_profile"]:
        raise ValueError("title discrepancy must use its selected top-level field")
    title_discrepancy_reference = None
    title_discrepancy_result = None
    if title_discrepancy is not None:
        current_reference = repo.get_effective_reference(ref_id)
        if current_reference is None:
            raise ValueError("title discrepancy requires the current selected reference")
        title_discrepancy_reference = vars(current_reference)
        title_discrepancy_result = {
            **payload,
            "resolved_identifier": resolved_identifier,
            "matched_title_aliases": title_aliases,
            "identifiers": dict(title_alias_identifiers),
            "evidence_profile": evidence_profile,
        }
    with repo._write_transaction():
        if venue_notice is not None:
            prior_row = None
            prior_selected_metadata_receipt = None
            if venue_notice_payloads is None:
                prior_row = repo._conn.execute(
                    "SELECT matched_title, resolved_identifier_type, resolved_identifier_value "
                    "FROM resolve_results WHERE ref_id=?", (ref_id,),
                ).fetchone()
                if (venue_notice["documented_publication"]["venue"] == "ICML"
                        or venue_notice["consulted_catalog"]["venue"] == "AISTATS"):
                    prior_selected_metadata_receipt = _read_selected_metadata_receipt(
                        repo._conn, ref_id,
                    )
            _validate_venue_notice_result_binding(
                venue_notice,
                {
                    **payload,
                    "matched_title": _clean_text(payload.get("matched_title")),
                    "selected_metadata_receipt": selected_metadata_receipt,
                },
                resolved_identifier=resolved_identifier,
                prior_identity=tuple(prior_row) if prior_row is not None else None,
                payloads=venue_notice_payloads,
                prior_selected_metadata_receipt=prior_selected_metadata_receipt,
                reference=(
                    repo._reference_payload(ref_id)
                    if venue_notice["documented_publication"]["venue"] == "ICML"
                    or venue_notice["consulted_catalog"]["venue"] == "AISTATS"
                    else None
                ),
                conn=repo._conn,
                ref_id=ref_id,
            )
        repo._conn.execute(
            """
                INSERT INTO resolve_results(
                  ref_id, status, via, matched_title, abstract, abstract_via, retracted,
                  fulltext_exists, oa_status, work_type, resolution_basis,
                  existence_confidence, reason, reference_status_tag, fabrication_risk,
                  resolved_identifier_type, resolved_identifier_value, resolved_identifier_validated_via,
                  updated_at, tag_reason, library_reused, library_checked_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ref_id) DO UPDATE SET
                  status = excluded.status,
                  via = excluded.via,
                  matched_title = excluded.matched_title,
                  abstract = excluded.abstract,
                  abstract_via = excluded.abstract_via,
                  retracted = excluded.retracted,
                  fulltext_exists = excluded.fulltext_exists,
                  oa_status = excluded.oa_status,
                  work_type = excluded.work_type,
                  resolution_basis = excluded.resolution_basis,
                  existence_confidence = excluded.existence_confidence,
                  reason = excluded.reason,
                  reference_status_tag = excluded.reference_status_tag,
                  fabrication_risk = excluded.fabrication_risk,
                  resolved_identifier_type = excluded.resolved_identifier_type,
                  resolved_identifier_value = excluded.resolved_identifier_value,
                  resolved_identifier_validated_via = excluded.resolved_identifier_validated_via,
                  updated_at = excluded.updated_at,
                  tag_reason = excluded.tag_reason,
                  library_reused = excluded.library_reused,
                  library_checked_at = excluded.library_checked_at
                """,
            (
                ref_id,
                _clean_text(payload["status"]) or "",
                _clean_text(payload.get("via")),
                _clean_text(payload.get("matched_title")),
                _clean_text(payload.get("abstract")),
                _clean_text(payload.get("abstract_via")),
                1 if payload.get("retracted") else 0,
                fulltext_exists,
                _clean_text(payload.get("oa_status")),
                _clean_text(payload.get("work_type")),
                _clean_text(payload.get("resolution_basis")),
                _clean_text(payload.get("existence_confidence")),
                _clean_text(payload.get("reason")),
                _clean_text(payload.get("reference_status_tag")),
                _clean_text(payload.get("fabrication_risk")),
                resolved_identifier["type"] if resolved_identifier is not None else None,
                resolved_identifier["value"] if resolved_identifier is not None else None,
                resolved_identifier.get("validated_via") if resolved_identifier is not None else None,
                _clean_text(payload.get("checked_at")) or _now(),
                _clean_text(payload.get("tag_reason")),
                1 if library_reuse else 0,
                library_checked_at,
            ),
        )
        _replace_resolve_fulltext_links(repo._conn, ref_id, link_sets)
        _replace_resolve_evidence_profile(repo._conn, ref_id, evidence_profile)
        _replace_resolver_fields(repo._conn, ref_id, resolver_fields)
        _replace_resolve_attempts(repo._conn, ref_id, attempts)
        replace_resolve_coordinate_identity_proof(
            repo._conn, ref_id, coordinate_proof,
            projection_roles=coordinate_proof_roles,
            reference=proof_reference,
            selected_identifier=resolved_identifier,
            attempts=attempt_rows,
            trace_state=proof_trace_state,
        )
        _replace_resolve_title_alias_binding(
            repo._conn, ref_id, title_aliases, title_alias_identifiers,
        )
        _replace_resolve_title_discrepancy(
            repo._conn, ref_id, title_discrepancy,
            reference=title_discrepancy_reference,
            result=title_discrepancy_result,
        )
        _replace_bibliographic_integrity(
            repo._conn, ref_id, bibliographic_integrity,
        )
        _replace_selected_metadata_receipt(
            repo._conn, ref_id, selected_metadata_receipt,
        )
        _replace_venue_notice(
            repo._conn, ref_id, venue_notice, venue_notice_payloads,
        )
        _replace_published_edition_observation(
            repo._conn,
            ref_id,
            published_edition_observation,
            published_edition_payloads,
            reference=repo._reference_payload(ref_id),
            resolution={
                **payload,
                "resolved_identifier": resolved_identifier,
                "selected_metadata_receipt": selected_metadata_receipt,
            },
        )
        repo._conn.execute(
            "INSERT OR IGNORE INTO resolve_trace_state(ref_id,state,stage_count) VALUES(?,?,0)",
            (ref_id, "trace_not_produced"),
        )
        if trace_state == "produced":
            _replace_resolution_trace(repo._conn, ref_id, trace_rows)
        elif trace_state == "trace_not_produced":
            _replace_resolution_trace(repo._conn, ref_id, None)
        repo._conn.execute("UPDATE run SET updated_at = ?", (_now(),))
    return trace_sections


def get_resolve_result(repo, ref_id: str) -> ResolveResultRecord | None:
    row = repo._conn.execute(
        """
            SELECT * FROM resolve_results
            WHERE ref_id = ?
            """,
        (ref_id,),
    ).fetchone()
    if row is None:
        return None
    reference = None
    if (row["coordinate_identity_proof_present"] or row["title_discrepancy_present"]
            or _has_published_edition_observation(repo._conn, ref_id)):
        current = repo.get_effective_reference(ref_id)
        reference = vars(current) if current is not None else None
    return _resolve_result_record(row, repo._conn, reference=reference)


def record_published_edition_observation(
    repo,
    ref_id: str,
    observation: JsonDict,
    payloads: JsonDict,
) -> None:
    """Persist only a published-edition annotation against current stored context."""
    ref_id = _validate_identifier("ref_id", ref_id)
    with repo._write_transaction():
        if not repo._conn.in_transaction:
            repo._conn.execute("BEGIN IMMEDIATE")
        row = repo._conn.execute(
            "SELECT * FROM resolve_results WHERE ref_id=?", (ref_id,),
        ).fetchone()
        if row is None:
            raise ValueError("published-edition observation has no current resolve result")
        reference = repo._reference_payload(ref_id)
        if reference is None:
            raise ValueError("published-edition observation has no current reference")
        resolved_identifier = (
            {
                "type": row["resolved_identifier_type"],
                "value": row["resolved_identifier_value"],
                **(
                    {"validated_via": row["resolved_identifier_validated_via"]}
                    if row["resolved_identifier_validated_via"] is not None else {}
                ),
            }
            if row["resolved_identifier_type"] is not None else None
        )
        attempts = _read_resolve_attempts(repo._conn, ref_id)
        trace = _read_resolution_trace(
            repo._conn,
            ref_id,
            expected_attempt_count=(len(attempts) if type(attempts) is list else None),
        )
        if trace is not None and type(attempts) is not list:
            raise RuntimeError("produced resolution trace has no attempt list")
        title_alias_binding = _read_resolve_title_alias_binding(
            repo._conn,
            ref_id,
            {
                "status": row["status"],
                "via": row["via"],
                "reference_status_tag": row["reference_status_tag"],
                "resolved_identifier": resolved_identifier,
            },
        )
        strong_identity = _persisted_strong_doi_identity_from_parts(
            row["status"], row["via"], row["resolution_basis"], trace,
        )
        resolution = _published_edition_resolution_context(
            row,
            resolved_identifier=resolved_identifier,
            selected_metadata_receipt=_read_selected_metadata_receipt(repo._conn, ref_id),
            attempts=attempts,
            title_alias_binding=title_alias_binding,
            strong_identity=strong_identity,
        )
        _replace_published_edition_observation(
            repo._conn,
            ref_id,
            observation,
            payloads,
            reference=reference,
            resolution=resolution,
        )


def list_resolve_results(repo) -> list[ResolveResultRecord]:
    rows = repo._conn.execute(
        """
            SELECT rr.*
            FROM resolve_results rr
                JOIN operational_references re ON re.ref_id = rr.ref_id
            ORDER BY re.ref_number, rr.ref_id
            """
    ).fetchall()
    references: dict[str, JsonDict] = {}
    if any(
        row["coordinate_identity_proof_present"] or row["title_discrepancy_present"]
        or _has_published_edition_observation(repo._conn, row["ref_id"])
        for row in rows
    ):
        references = {
            str(item.get("id")): item
            for item in repo.effective_parse_payload().get("references", ())
            if isinstance(item, dict) and item.get("id") is not None
        }
    return [
        _resolve_result_record(
            row, repo._conn,
            reference=references.get(row["ref_id"]),
        )
        for row in rows
    ]


def resolve_payload_map(repo) -> dict[str, JsonDict]:
    return {
        row.ref_id: _resolve_result_export_dict(row)
        for row in repo.list_resolve_results()
    }


def record_resolution_trace(repo, ref_id: str, trace: list[JsonDict]) -> JsonDict:
    ref_id = _validate_identifier("ref_id", ref_id)
    attempts = _read_resolve_attempts(repo._conn, ref_id)
    if type(attempts) is not list:
        raise ValueError("produced resolution trace requires an attempt list")
    rows = _validate_resolution_trace(
        trace, expected_attempt_count=len(attempts),
    )
    sections = _split_resolution_trace(rows)
    with repo._write_transaction():
        _replace_resolution_trace(repo._conn, ref_id, rows)
    return sections


def record_resolution_trace_not_produced(repo, ref_id: str) -> None:
    """Record intentional absence; never turn it into an empty timeline."""
    ref_id = _validate_identifier("ref_id", ref_id)
    with repo._write_transaction():
        _replace_resolution_trace(repo._conn, ref_id, None)


def get_resolution_trace(repo, ref_id: str) -> list[JsonDict] | None:
    row = repo.get_resolve_result(ref_id)
    if row is None or not isinstance(row.trace, list):
        return None
    return list(row.trace)


def list_resolver_attempts(repo, ref_id: str) -> list[JsonDict]:
    row = repo.get_resolve_result(ref_id)
    if row is None or not isinstance(row.resolver_attempts, list):
        return []
    return list(row.resolver_attempts)


def list_identifier_validations(repo, ref_id: str) -> list[JsonDict]:
    row = repo.get_resolve_result(ref_id)
    if row is None or not isinstance(row.identifier_validations, list):
        return []
    return list(row.identifier_validations)


def list_retraction_checks(repo, ref_id: str) -> list[JsonDict]:
    row = repo.get_resolve_result(ref_id)
    if row is None or not isinstance(row.retraction_checks, list):
        return []
    return list(row.retraction_checks)


def list_weak_corroboration_events(repo, ref_id: str) -> list[JsonDict]:
    row = repo.get_resolve_result(ref_id)
    if row is None or not isinstance(row.weak_corroboration_events, list):
        return []
    return list(row.weak_corroboration_events)
