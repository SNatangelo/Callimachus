#!/usr/bin/env python3
# core/infra/db/resolve/evidence_profile.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Validation of persisted resolve evidence-profile payloads."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ..coordinate_identity_proof_storage import (
    COORDINATE_IDENTITY_PROOF_FIELD,
    sanitize_coordinate_identity_proof_boundary,
)
from ..value_contracts import _sanitize_json_value
from .evidence_payloads import (
    _BIBLIOGRAPHIC_ADJUDICATION_KEYS,
    _BIBLIOGRAPHIC_REFUTATION_KEYS,
    _CORROBORATE_SIGNALS,
    _EVIDENCE_BASE_KEYS,
    _EVIDENCE_EXCEPTION_KEYS,
    _EVIDENCE_OPTIONAL_KEYS,
    _FALLBACK_COMMON_KEYS,
    _FETCH_REPAIR_CORROBORATE_SIGNALS,
    _METADATA_COORDINATE_COMPARISONS_KEY,
    _METADATA_COORDINATE_KINDS,
    _METADATA_COORDINATE_STATUSES,
    _METADATA_HARD_CONFLICT_KEYS,
    _METADATA_JOURNAL_AUTHORITY_KEYS,
    _METADATA_ORDINAL_KEYS,
    _METADATA_ORDINARY_KEYS,
    _PROFILE_RESOLUTION_BASES,
    _PROFILE_SOURCE_KINDS,
    _REPAIR_TRIGGERS,
    _RISK_SIGNALS,
    _exact_object,
    _fraction,
    _optional_text,
    _ordered_texts,
    _validate_bibliographic_adjudication,
    _validate_identifier_fallback,
    _validate_issue_attestations,
    _validate_journal_authority,
    _validate_metadata_match,
)

# Mirrors core.resolve.resolver_coverage.ELEVATED_CONCLUSIONS and the
# resolve_evidence_bibliographic_suspicions CHECK: only a genuinely complete
# search may persist the review-only elevated flag.
ELEVATED_SUSPICION_CONCLUSIONS = frozenset({
    "complete_issue_absence_with_incomplete_identity_checks",
    "complete_year_inventory_absence_with_completed_identity_misses",
})


def _validate_exception_payload(value: Any, name: str) -> None:
    item = _exact_object(
        value,
        required={"type", "message", "traceback"},
        name=name,
    )
    for key in ("type", "message", "traceback"):
        if type(item[key]) is not str:
            raise ValueError(f"evidence_profile.{name}.{key} must be text")


def _validate_repair_overlays(value: dict[str, Any]) -> None:
    repair_exception = value.get("repair_exception")
    if repair_exception is not None:
        item = _exact_object(
            repair_exception,
            required={"trigger", "exception"},
            name="repair_exception",
        )
        if item["trigger"] not in _REPAIR_TRIGGERS:
            raise ValueError("evidence_profile.repair_exception.trigger is invalid")
        _validate_exception_payload(item["exception"], "repair_exception.exception")

    repair_failed = value.get("repair_failed")
    if repair_failed is not None:
        item = _exact_object(
            repair_failed,
            required={"trigger", "fetch_status", "fetch_method", "fetch_reason"},
            name="repair_failed",
        )
        if item["trigger"] not in _REPAIR_TRIGGERS:
            raise ValueError("evidence_profile.repair_failed.trigger is invalid")
        for key in ("fetch_status", "fetch_method", "fetch_reason"):
            _optional_text(item[key], f"repair_failed.{key}")

    fetch_repair = value.get("fetch_repair")
    if fetch_repair is None:
        return
    item = _exact_object(
        fetch_repair,
        required={
            "trigger", "original_status", "original_via", "stored_via",
            "stored_source_ref", "content_version", "corroborate_signal",
            "corroborate_score", "abstract_disposition",
        },
        name="fetch_repair",
    )
    if item["trigger"] not in _REPAIR_TRIGGERS:
        raise ValueError("evidence_profile.fetch_repair.trigger is invalid")
    for key in ("original_status", "original_via", "stored_via"):
        _optional_text(item[key], f"fetch_repair.{key}", nonempty=True)
    _optional_text(item["stored_source_ref"], "fetch_repair.stored_source_ref")
    if item["content_version"] not in {
        None, "published", "preprint", "accepted_manuscript", "unknown",
    }:
        raise ValueError("evidence_profile.fetch_repair.content_version is invalid")
    if (
        item["corroborate_signal"] is not None
        and item["corroborate_signal"] not in _FETCH_REPAIR_CORROBORATE_SIGNALS
    ):
        raise ValueError("evidence_profile.fetch_repair.corroborate_signal is invalid")
    _fraction(item["corroborate_score"], "fetch_repair.corroborate_score")

    disposition = item["abstract_disposition"]
    if not isinstance(disposition, dict) or disposition.get("action") not in {"absent", "kept", "suppressed"}:
        raise ValueError("evidence_profile.fetch_repair.abstract_disposition is invalid")
    if disposition["action"] == "absent":
        if set(disposition) != {"action"}:
            raise ValueError("evidence_profile.fetch_repair absent disposition has extra fields")
        return
    required = {"action", "corroborate_signal", "corroborate_score", "source_ref", "origin"}
    if disposition["action"] == "suppressed":
        required.add("reason")
    if set(disposition) != required:
        raise ValueError("evidence_profile.fetch_repair abstract disposition field set is invalid")
    if disposition["corroborate_signal"] is not None and disposition["corroborate_signal"] not in _CORROBORATE_SIGNALS:
        raise ValueError("evidence_profile.fetch_repair abstract signal is invalid")
    _fraction(disposition["corroborate_score"], "fetch_repair.abstract_disposition.corroborate_score", nullable=False)
    for key in ("source_ref", "origin"):
        _optional_text(disposition[key], f"fetch_repair.abstract_disposition.{key}", nonempty=True)
    if disposition["action"] == "suppressed" and disposition["reason"] != (
        "weak metadata abstract did not corroborate the fetch-repaired canonical source"
    ):
        raise ValueError("evidence_profile.fetch_repair suppression reason is invalid")


def _validate_resolve_evidence_profile(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("evidence_profile must be an object")
    value = sanitize_coordinate_identity_proof_boundary(
        value, _sanitize_json_value,
    )
    if not isinstance(value, dict):  # for type checkers; sanitizer preserves mappings
        raise ValueError("evidence_profile must be an object")

    if value.get("resolution_basis") == "resolver_exception":
        _exact_object(
            value,
            required={"resolution_basis", "exception", "has_identifier"},
            optional={"repair_exception", "repair_failed", "fetch_repair"},
            name="resolver_exception",
        )
        if type(value["has_identifier"]) is not bool:
            raise ValueError("evidence_profile.has_identifier must be boolean")
        _validate_exception_payload(value["exception"], "exception")
        _validate_repair_overlays(value)
        return value

    _exact_object(
        value,
        required=_EVIDENCE_BASE_KEYS,
        optional=_EVIDENCE_OPTIONAL_KEYS,
        name="normal",
    )
    for key in (
        "has_identifier", "has_searchable_title", "has_author", "has_year",
        "has_venue", "minimum_checks_completed",
    ):
        if type(value[key]) is not bool:
            raise ValueError(f"evidence_profile.{key} must be boolean")
    if value["source_kind"] not in _PROFILE_SOURCE_KINDS:
        raise ValueError("evidence_profile.source_kind is invalid")
    if value.get(COORDINATE_IDENTITY_PROOF_FIELD) is not None:
        from ..coordinate_identity_proof_storage import normalize_coordinate_identity_proof

        value[COORDINATE_IDENTITY_PROOF_FIELD] = normalize_coordinate_identity_proof(
            value[COORDINATE_IDENTITY_PROOF_FIELD],
        )
    if value["source_type_confidence"] not in {"high", "medium", "low", "unknown"}:
        raise ValueError("evidence_profile.source_type_confidence is invalid")
    if value["indexability"] not in {"high", "medium", "low"}:
        raise ValueError("evidence_profile.indexability is invalid")
    if value["resolution_basis"] not in _PROFILE_RESOLUTION_BASES:
        raise ValueError("evidence_profile.resolution_basis is invalid")
    if value["existence_confidence"] not in {"high", "medium", "low", "unknown"}:
        raise ValueError("evidence_profile.existence_confidence is invalid")
    _fraction(value["title_overlap"], "title_overlap")
    _ordered_texts(value["source_type_evidence"], "source_type_evidence", unique=False)
    _ordered_texts(value["checks_completed"], "checks_completed", unique=True)

    best = value["best_candidate"]
    if best is not None:
        best = _exact_object(
            best,
            required={"source", "title", "title_overlap", "metadata_match", "status", "reason"},
            optional={"authors"},
            name="best_candidate",
        )
        for key in ("source", "title", "status", "reason"):
            _optional_text(best[key], f"best_candidate.{key}")
        _fraction(best["title_overlap"], "best_candidate.title_overlap")
        if best["metadata_match"] is not None:
            _validate_metadata_match(best["metadata_match"], "best_candidate.metadata_match")
        if "authors" in best and best["authors"] is not None:
            _ordered_texts(best["authors"], "best_candidate.authors", unique=False)

    if value["metadata_match"] is not None:
        _validate_metadata_match(value["metadata_match"], "metadata_match")
    if value["identifier_fallback"] is not None:
        _validate_identifier_fallback(value["identifier_fallback"])
    if "journal_authority" in value:
        _validate_journal_authority(value["journal_authority"], "journal_authority")
        if value["journal_authority"]["status"] != "recognized":
            raise ValueError("evidence_profile.journal_authority must be recognized")
    if "journal_alias_assessment" in value:
        assessment = _exact_object(value["journal_alias_assessment"], required={
            "status", "registry", "registry_version", "cited_venue", "snapshot_sha256", "candidates",
        }, name="journal_alias_assessment")
        if assessment["status"] not in {"exact", "near_unconfirmed", "ambiguous", "unrecognized"}:
            raise ValueError("evidence_profile.journal_alias_assessment status is invalid")
        for key in ("registry", "registry_version", "cited_venue"):
            _optional_text(assessment[key], f"journal_alias_assessment.{key}", nonempty=True)
        if not isinstance(assessment["snapshot_sha256"], str) or re.fullmatch(r"[0-9a-f]{64}", assessment["snapshot_sha256"]) is None:
            raise ValueError("evidence_profile.journal_alias_assessment snapshot is invalid")
        candidates = assessment["candidates"]
        if not isinstance(candidates, list):
            raise ValueError("evidence_profile.journal_alias_assessment candidates are invalid")
        for candidate in candidates:
            _exact_object(candidate, required={"record_id", "canonical_title", "matched_alias", "distance"}, name="journal_alias_assessment.candidates[]")
            if any(not isinstance(candidate[key], str) or not candidate[key].strip() for key in ("record_id", "canonical_title", "matched_alias")) or candidate["distance"] not in {0, 1}:
                raise ValueError("evidence_profile.journal_alias_assessment candidate is invalid")
        status = assessment["status"]
        distances = {candidate["distance"] for candidate in candidates}
        record_ids = {candidate["record_id"] for candidate in candidates}
        if (
            (status == "exact" and (len(candidates) != 1 or distances != {0}))
            or (status == "near_unconfirmed" and (len(candidates) != 1 or distances != {1}))
            or (status == "ambiguous" and len(record_ids) < 2)
            or (status == "unrecognized" and candidates)
        ):
            raise ValueError("evidence_profile.journal_alias_assessment candidates contradict status")
    if "bibliographic_suspicion" in value:
        suspicion = _exact_object(value["bibliographic_suspicion"], required={"suspicion_level", "conclusion", "providers"}, name="bibliographic_suspicion")
        if suspicion["suspicion_level"] != "elevated" or suspicion["conclusion"] not in ELEVATED_SUSPICION_CONCLUSIONS:
            raise ValueError("evidence_profile.bibliographic_suspicion is invalid")
        _ordered_texts(suspicion["providers"], "bibliographic_suspicion.providers", unique=True)
        if len(suspicion["providers"]) < 2:
            raise ValueError("evidence_profile.bibliographic_suspicion needs independent providers")
    if "issue_attestations" in value:
        _validate_issue_attestations(value["issue_attestations"])
    if "bibliographic_adjudication" in value:
        _validate_bibliographic_adjudication(value["bibliographic_adjudication"])
    if "resolver_coverage" in value:
        coverage = _exact_object(value["resolver_coverage"], required={
            "authority", "article_lookups", "payloads",
        }, name="resolver_coverage")
        authority = _exact_object(coverage["authority"], required={
            "record_id", "snapshot_sha256", "canonical_title", "issns", "authority_hash",
        }, name="resolver_coverage.authority")
        if (not isinstance(authority["issns"], list) or not authority["issns"]
                or any(not isinstance(item, str) or not item for item in authority["issns"])
                or any(not isinstance(authority[key], str) or not authority[key] for key in ("record_id", "snapshot_sha256", "canonical_title", "authority_hash"))):
            raise ValueError("evidence_profile.resolver_coverage authority is invalid")
        expected_authority_hash = hashlib.sha256(json.dumps({"record_id": authority["record_id"], "snapshot_sha256": authority["snapshot_sha256"], "canonical_title": authority["canonical_title"], "issns": authority["issns"]}, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        if authority["authority_hash"] != expected_authority_hash:
            raise ValueError("evidence_profile.resolver_coverage authority hash is invalid")
        if not isinstance(coverage["article_lookups"], list):
            raise ValueError("evidence_profile.resolver_coverage article lookups is invalid")
        for lookup in coverage["article_lookups"]:
            _exact_object(lookup, required={"resolver", "query_contract", "scope", "completion", "match_status", "source_url", "http_status", "response_sha256", "reason"}, name="resolver_coverage.article_lookups[]")
            if lookup["completion"] not in {"complete", "partial", "incomplete"} or lookup["match_status"] not in {"no_compatible_article", "compatible", "ambiguous", "incomplete"} or not isinstance(lookup["reason"], str) or not lookup["reason"].strip():
                raise ValueError("evidence_profile.resolver_coverage article lookup is invalid")
        if not isinstance(coverage["payloads"], list):
            raise ValueError("evidence_profile.resolver_coverage payloads is invalid")
        for payload in coverage["payloads"]:
            _exact_object(payload, required={"sha256", "media_type", "body"}, name="resolver_coverage.payloads[]")
            if not isinstance(payload["body"], str) or not re.fullmatch(r"[0-9a-f]{64}", payload["sha256"]) or hashlib.sha256(payload["body"].encode()).hexdigest() != payload["sha256"]:
                raise ValueError("evidence_profile.resolver_coverage payload hash is invalid")
        payload_hashes = {payload["sha256"] for payload in coverage["payloads"]}
        for item in coverage["article_lookups"]:
            response_sha = item["response_sha256"]
            if response_sha is not None and response_sha not in payload_hashes:
                raise ValueError("evidence_profile.resolver_coverage response payload is missing")

    risk = _exact_object(
        value["synthetic_reference_risk"],
        required={"score", "band", "signals"},
        optional={"reason"},
        name="synthetic_reference_risk",
    )
    signals = risk["signals"]
    if (
        not isinstance(signals, list)
        or any(signal not in _RISK_SIGNALS for signal in signals)
        or len(signals) != len(set(signals))
    ):
        raise ValueError("evidence_profile.synthetic_reference_risk.signals is invalid")
    if risk.get("reason") == "checks_incomplete":
        if risk != {"score": None, "band": "not_scored", "reason": "checks_incomplete", "signals": []}:
            raise ValueError("evidence_profile.synthetic_reference_risk incomplete variant is invalid")
    elif risk.get("reason") == "strong_identifier_corroborated":
        if risk != {
            "score": 0,
            "band": "none",
            "reason": "strong_identifier_corroborated",
            "signals": ["strong_identifier_corroborated"],
        }:
            raise ValueError("evidence_profile.synthetic_reference_risk strong-identifier variant is invalid")
    else:
        if "reason" in risk or type(risk["score"]) is not int or risk["score"] < 0:
            raise ValueError("evidence_profile.synthetic_reference_risk ordinary variant is invalid")
        expected_band = (
            "high" if risk["score"] >= 5
            else "medium" if risk["score"] >= 3
            else "low" if risk["score"] > 0
            else "none"
        )
        if risk["band"] != expected_band:
            raise ValueError("evidence_profile.synthetic_reference_risk band contradicts score")

    availability = value.get("fulltext_availability")
    if availability is not None:
        availability = _exact_object(
            availability,
            required={"status", "scope", "observed_by"},
            optional={"reason"},
            name="fulltext_availability",
        )
        if availability["status"] not in {"available", "unknown"} or availability["scope"] not in {"provider", "location"}:
            raise ValueError("evidence_profile.fulltext_availability enum is invalid")
        _optional_text(availability["observed_by"], "fulltext_availability.observed_by", nonempty=True)
        if "reason" in availability:
            if type(availability["reason"]) is not str:
                raise ValueError("evidence_profile.fulltext_availability.reason must be text")

    _validate_repair_overlays(value)
    return value
