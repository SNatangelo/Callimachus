#!/usr/bin/env python3
# core/infra/db/resolve/coordinate_certificates.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Registered-coordinate certificate binding for stored resolve evidence profiles."""

from __future__ import annotations

import copy
import re
from typing import Any

from ..coordinate_identity_proof_storage import COORDINATE_IDENTITY_PROOF_FIELD
from ..models import ResolveResultRecord
from .evidence_profile import _validate_resolve_evidence_profile

JsonDict = dict[str, Any]


_REGISTERED_COORDINATE_CERTIFICATE_FIELD = "registered_coordinate_certificate"
_REGISTERED_COORDINATE_VALIDATED_VIA = "crossref:registered_coordinate_certificate"
_NO_REGISTERED_COORDINATE_CERTIFICATE = object()


def _canonical_resolve_doi(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text:
        return ""
    text = re.sub(
        r"^https?://(?:dx\.)?doi\.org/", "", text,
        flags=re.IGNORECASE | re.ASCII,
    )
    text = re.sub(r"[.,;:'\"<>\]}]+$", "", text.strip())
    return text.translate(str.maketrans(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz",
    ))


def _metadata_without_registered_coordinate_certificate(value: Any) -> Any:
    if type(value) is not dict:
        return value
    return {
        key: item for key, item in value.items()
        if key != _REGISTERED_COORDINATE_CERTIFICATE_FIELD
    }


def _profile_without_registered_coordinate_certificates(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    profile = copy.deepcopy(value)
    metadata_match = profile.get("metadata_match")
    if isinstance(metadata_match, dict):
        metadata_match.pop(_REGISTERED_COORDINATE_CERTIFICATE_FIELD, None)
    best_candidate = profile.get("best_candidate")
    if isinstance(best_candidate, dict):
        candidate_metadata = best_candidate.get("metadata_match")
        if isinstance(candidate_metadata, dict):
            candidate_metadata.pop(_REGISTERED_COORDINATE_CERTIFICATE_FIELD, None)
    return profile


def _matching_registered_coordinate_attempts(
    attempts: Any,
    metadata_match: Any,
    attempt_matches: Any,
) -> list[dict[str, Any]]:
    if type(attempts) is not list or not isinstance(metadata_match, dict):
        return []
    ordinary_metadata = _metadata_without_registered_coordinate_certificate(
        metadata_match,
    )
    matches = []
    for attempt in attempts:
        if not isinstance(attempt, dict) or not attempt_matches(attempt):
            continue
        attempt_metadata = attempt.get("metadata_match")
        if (
            isinstance(attempt_metadata, dict)
            and _metadata_without_registered_coordinate_certificate(
                attempt_metadata,
            ) == ordinary_metadata
        ):
            matches.append(attempt)
    return matches


def _bind_registered_coordinate_attempt(
    attempts: Any,
    metadata_match: Any,
    attempt_matches: Any,
    *,
    expected_certificate: Any = _NO_REGISTERED_COORDINATE_CERTIFICATE,
    context: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    matches = _matching_registered_coordinate_attempts(
        attempts, metadata_match, attempt_matches,
    )
    if len(matches) != 1:
        raise RuntimeError(
            f"registered coordinate certificate {context} does not have exactly one bound attempt"
        )
    attempt = matches[0]
    attempt_metadata = attempt.get("metadata_match")
    certificate = (
        attempt_metadata.get(_REGISTERED_COORDINATE_CERTIFICATE_FIELD)
        if isinstance(attempt_metadata, dict) else None
    )
    if type(certificate) is not dict:
        raise RuntimeError(
            f"registered coordinate certificate is missing from its {context} bound attempt"
        )
    if (
        expected_certificate is not _NO_REGISTERED_COORDINATE_CERTIFICATE
        and (
            type(expected_certificate) is not dict
            or expected_certificate != certificate
        )
    ):
        raise RuntimeError(
            f"registered coordinate certificate does not match its {context} bound attempt"
        )
    return attempt, certificate


def _selected_registered_coordinate_attempt_matches(
    attempt: dict[str, Any],
    *,
    status: Any,
    via: Any,
    matched_title: Any,
    work_type: Any,
    resolved_identifier: Any,
) -> bool:
    selected_doi = (
        _canonical_resolve_doi(resolved_identifier.get("value"))
        if isinstance(resolved_identifier, dict) else ""
    )
    return bool(
        selected_doi
        and attempt.get("status") == status
        and attempt.get("via") == via
        and attempt.get("matched_title") == matched_title
        and attempt.get("work_type") == work_type
        and _canonical_resolve_doi(attempt.get("doi")) == selected_doi
        and attempt.get("resolved_identifier") == resolved_identifier
    )


def _best_candidate_attempt_matches(
    attempt: dict[str, Any], best_candidate: Any,
) -> bool:
    return bool(
        isinstance(best_candidate, dict)
        and attempt.get("via") == best_candidate.get("source")
        and attempt.get("matched_title") == best_candidate.get("title")
        and attempt.get("status") == best_candidate.get("status")
        and attempt.get("matched_authors") == best_candidate.get("authors")
        and attempt.get("reason") == best_candidate.get("reason")
    )


def _prepare_resolve_evidence_profile_for_storage(
    payload: Any,
    evidence_profile: Any,
    attempts: Any,
) -> JsonDict | None:
    # Validate all ordinary relational fields first; certificate fields are
    # stored only on their strictly validated typed attempts.
    projected_profile = _profile_without_registered_coordinate_certificates(
        evidence_profile,
    )
    validated_profile = _validate_resolve_evidence_profile(projected_profile)
    resolved_identifier = (
        payload.get("resolved_identifier") if isinstance(payload, dict) else None
    )
    selected_via_certificate = (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == _REGISTERED_COORDINATE_VALIDATED_VIA
    )
    if not isinstance(evidence_profile, dict):
        if selected_via_certificate:
            raise RuntimeError(
                "registered coordinate certificate selected evidence profile is missing"
            )
        return validated_profile

    selected_metadata = evidence_profile.get("metadata_match")
    selected_has_certificate = (
        isinstance(selected_metadata, dict)
        and _REGISTERED_COORDINATE_CERTIFICATE_FIELD in selected_metadata
    )
    selected_attempt = None
    selected_certificate = None
    if selected_via_certificate:
        if (
            not isinstance(payload, dict)
            or payload.get("status") != "resolved"
            or payload.get("via") != "crossref_metadata"
            or resolved_identifier.get("type") != "doi"
            or not _canonical_resolve_doi(resolved_identifier.get("value"))
        ):
            raise RuntimeError(
                "registered coordinate certificate selected result is invalid"
            )
        if not selected_has_certificate:
            raise RuntimeError(
                "registered coordinate certificate is missing from selected evidence profile"
            )
        selected_attempt, selected_certificate = _bind_registered_coordinate_attempt(
            attempts,
            selected_metadata,
            lambda attempt: _selected_registered_coordinate_attempt_matches(
                attempt,
                status=payload.get("status"),
                via=payload.get("via"),
                matched_title=payload.get("matched_title"),
                work_type=payload.get("work_type"),
                resolved_identifier=resolved_identifier,
            ),
            expected_certificate=selected_metadata[
                _REGISTERED_COORDINATE_CERTIFICATE_FIELD
            ],
            context="selected result",
        )
    elif selected_has_certificate:
        raise RuntimeError(
            "registered coordinate certificate has no validated selected identifier"
        )

    best_candidate = evidence_profile.get("best_candidate")
    best_metadata = (
        best_candidate.get("metadata_match")
        if isinstance(best_candidate, dict) else None
    )
    best_has_certificate = (
        isinstance(best_metadata, dict)
        and _REGISTERED_COORDINATE_CERTIFICATE_FIELD in best_metadata
    )
    if isinstance(best_candidate, dict) and isinstance(best_metadata, dict):
        best_matches = _matching_registered_coordinate_attempts(
            attempts,
            best_metadata,
            lambda attempt: _best_candidate_attempt_matches(
                attempt, best_candidate,
            ),
        )
        matches_selected = (
            selected_attempt is not None
            and any(attempt is selected_attempt for attempt in best_matches)
        )
        if best_has_certificate or matches_selected:
            if len(best_matches) != 1 or not matches_selected:
                raise RuntimeError(
                    "registered coordinate certificate best candidate is not uniquely bound to the selected attempt"
                )
            if not best_has_certificate:
                raise RuntimeError(
                    "registered coordinate certificate is missing from its matching best candidate"
                )
            if best_metadata[_REGISTERED_COORDINATE_CERTIFICATE_FIELD] != selected_certificate:
                raise RuntimeError(
                    "registered coordinate certificate does not match its best candidate attempt"
                )

    if validated_profile is not None:
        validated_profile.pop(COORDINATE_IDENTITY_PROOF_FIELD, None)
    return validated_profile


def _restore_registered_coordinate_certificate(
    row: ResolveResultRecord,
    evidence_profile: JsonDict,
) -> JsonDict:
    if not isinstance(evidence_profile, dict):
        return evidence_profile
    restored_profile = copy.deepcopy(evidence_profile)
    resolved_identifier = row.resolved_identifier
    selected_via_certificate = (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == _REGISTERED_COORDINATE_VALIDATED_VIA
    )
    selected_metadata = restored_profile.get("metadata_match")
    selected_has_certificate = (
        isinstance(selected_metadata, dict)
        and _REGISTERED_COORDINATE_CERTIFICATE_FIELD in selected_metadata
    )
    selected_attempt = None
    selected_certificate = None
    if selected_via_certificate:
        if (
            row.status != "resolved"
            or row.via != "crossref_metadata"
            or resolved_identifier.get("type") != "doi"
            or not _canonical_resolve_doi(resolved_identifier.get("value"))
            or not isinstance(selected_metadata, dict)
        ):
            raise RuntimeError(
                "registered coordinate certificate selected result is invalid"
            )
        selected_attempt, selected_certificate = _bind_registered_coordinate_attempt(
            row.attempts,
            selected_metadata,
            lambda attempt: _selected_registered_coordinate_attempt_matches(
                attempt,
                status=row.status,
                via=row.via,
                matched_title=row.matched_title,
                work_type=row.work_type,
                resolved_identifier=resolved_identifier,
            ),
            expected_certificate=(
                selected_metadata[_REGISTERED_COORDINATE_CERTIFICATE_FIELD]
                if selected_has_certificate
                else _NO_REGISTERED_COORDINATE_CERTIFICATE
            ),
            context="selected result",
        )
        selected_metadata[_REGISTERED_COORDINATE_CERTIFICATE_FIELD] = copy.deepcopy(
            selected_certificate,
        )
    elif selected_has_certificate:
        raise RuntimeError(
            "registered coordinate certificate has no validated selected identifier"
        )

    best_candidate = restored_profile.get("best_candidate")
    best_metadata = (
        best_candidate.get("metadata_match")
        if isinstance(best_candidate, dict) else None
    )
    if isinstance(best_candidate, dict) and isinstance(best_metadata, dict):
        best_has_certificate = (
            _REGISTERED_COORDINATE_CERTIFICATE_FIELD in best_metadata
        )
        best_matches = _matching_registered_coordinate_attempts(
            row.attempts,
            best_metadata,
            lambda attempt: _best_candidate_attempt_matches(
                attempt, best_candidate,
            ),
        )
        matches_selected = (
            selected_attempt is not None
            and any(attempt is selected_attempt for attempt in best_matches)
        )
        if best_has_certificate or matches_selected:
            if len(best_matches) != 1 or not matches_selected:
                raise RuntimeError(
                    "registered coordinate certificate best candidate is not uniquely bound to the selected attempt"
                )
            if best_has_certificate and best_metadata[
                _REGISTERED_COORDINATE_CERTIFICATE_FIELD
            ] != selected_certificate:
                raise RuntimeError(
                    "registered coordinate certificate does not match its best candidate attempt"
                )
            best_metadata[_REGISTERED_COORDINATE_CERTIFICATE_FIELD] = copy.deepcopy(
                selected_certificate,
            )
    return restored_profile
