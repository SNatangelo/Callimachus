#!/usr/bin/env python3
# core/resolve/identifier_repair_admission.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identifier-repair DOI-authority admission and rejection-reason helpers."""

import importlib

try:
    from .provider_attempts import _append_doi_authority_attempts
    from .adjudication_doi import _recovery_title_comparison
    from .doi_values import (
        _doi_authority_attempt_method,
        _doi_authority_observation_from_attempt,
        _identifier_repair_candidate_doi,
        _normalize_doi_value,
    )
    from .identifiers import _doi_authority_session
    from .matching.profiles import _metadata_candidate_rejection_reason
    from .matching.titles import _short_quoted_title_identifier_fallback_match
except ImportError:  # direct execution
    from resolve.provider_attempts import _append_doi_authority_attempts
    from resolve.adjudication_doi import _recovery_title_comparison
    from resolve.doi_values import (
        _doi_authority_attempt_method,
        _doi_authority_observation_from_attempt,
        _identifier_repair_candidate_doi,
        _normalize_doi_value,
    )
    from resolve.identifiers import _doi_authority_session
    from resolve.matching.profiles import _metadata_candidate_rejection_reason
    from resolve.matching.titles import _short_quoted_title_identifier_fallback_match


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def _identifier_repair_doi_authority(
    state: dict, doi: str,
) -> dict:
    _svc = _resolve_module()
    _doi_authority = _svc._doi_authority
    prior = next((attempt for attempt in reversed(state["attempts"])
        if isinstance(attempt, dict)
        and attempt.get("via") in {"doi.org", "identifier_authority:doi.org"}
        and _doi_authority_attempt_method(attempt, doi) in {"doiRA", "handle"}
        and attempt.get("status") in {"resolved", "not_found"}
        and isinstance(attempt.get("identifiers"), dict)
        and str(attempt["identifiers"].get("doi") or "").casefold()
        == str(doi).casefold()
    ), None)
    if prior is not None:
        agency_attempt = next((attempt for attempt in reversed(state["attempts"])
            if isinstance(attempt, dict)
            and attempt.get("via") in {"doi.org", "identifier_authority:doi.org"}
            and _doi_authority_attempt_method(attempt, doi) == "doiRA"
            and isinstance(attempt.get("identifiers"), dict)
            and str(attempt["identifiers"].get("doi") or "").casefold()
            == str(doi).casefold()
        ), None)
        session = _doi_authority_session.get()
        routed_authority = (
            session.routing_authority(doi) if session is not None else None
        )
        if isinstance(routed_authority, dict):
            return routed_authority
        authority = {
            "status": prior.get("status"),
            "via": "doi.org",
            "reason": prior.get("reason"),
            "requested_doi": doi,
            "authority_method": _doi_authority_attempt_method(prior, doi),
            "request_url": prior.get("record_id"),
            "http_status": prior.get("http_status"),
        }
        if agency_attempt is not None:
            authority["_registration_agency_observation"] = (
                _doi_authority_observation_from_attempt(agency_attempt, doi)
            )
        return authority

    authority = _doi_authority(doi, ref_id=state.get("ref", {}).get("id"))
    _append_doi_authority_attempts(
        state["attempts"], authority, doi,
        via="identifier_authority:doi.org", identifier_fallback=True,
    )
    return authority


def _identifier_repair_candidate_admitted(
    ref: dict, candidate: dict | None, attempts: list[dict], *, provider: str,
    allow_crossref_short_title: bool = True,
) -> bool:
    """Apply the finalizer's strict hard-identifier repair admission contract."""
    _svc = _resolve_module()
    _is_published_preprint_candidate = _svc._is_published_preprint_candidate
    is_unique_same_work_correction_candidate = _svc.is_unique_same_work_correction_candidate
    if not isinstance(candidate, dict) or candidate.get("status") != "resolved":
        return False
    metadata_match = candidate.get("metadata_match")
    if not isinstance(metadata_match, dict):
        return False
    if (
        candidate.get("ordinal_conflict") is True
        or candidate.get("metadata_conflict") is True
        or metadata_match.get("ordinal_conflict") is True
        or metadata_match.get("metadata_conflict") is True
    ):
        return False
    _, title_score = _recovery_title_comparison(ref, candidate)
    strict_match = (
        metadata_match.get("author_match") is True
        and metadata_match.get("year_match") is not False
        and isinstance(title_score, (int, float))
        and title_score >= 0.90
    )
    candidate_doi, doi_conflict = _identifier_repair_candidate_doi(candidate)
    resolved_identifier = candidate.get("resolved_identifier")
    unique_same_work_correction = False
    if (
        provider == "crossref_metadata"
        and candidate.get("via") == "crossref_metadata"
        and candidate.get("resolution_basis") == "metadata_search"
        and not doi_conflict
        and candidate_doi
        and isinstance(resolved_identifier, dict)
        and str(resolved_identifier.get("type") or "").casefold() == "doi"
        and resolved_identifier.get("validated_via")
        == "crossref:unique_same_work_correction"
        and _normalize_doi_value(resolved_identifier.get("value")) == candidate_doi
    ):
        candidate_msg = {
            "author": [
                {"family": author}
                for author in candidate.get("matched_authors") or ()
            ],
            "published": {"date-parts": [[metadata_match.get("matched_year")]]},
            "container-title": [metadata_match.get("matched_venue")],
        }
        for comparison in metadata_match.get("coordinate_comparisons") or ():
            if comparison.get("kind") == "volume":
                candidate_msg["volume"] = comparison.get("matched_value")
            elif comparison.get("kind") == "container":
                candidate_msg["container-title"] = [comparison.get("matched_value")]
        unique_same_work_correction = is_unique_same_work_correction_candidate(
            ref, candidate_msg, candidate.get("matched_title"), metadata_match,
        )
    short_title_match = False
    if provider == "crossref_metadata" and allow_crossref_short_title:
        short_title_match = _short_quoted_title_identifier_fallback_match(
            ref,
            candidate.get("matched_title"),
            metadata_match,
            identifier_fallback=True,
        )
    if not strict_match and not short_title_match and not unique_same_work_correction:
        return False
    if _metadata_candidate_rejection_reason(
        ref,
        candidate.get("matched_title"),
        metadata_match,
        candidate_type=candidate.get("work_type"),
    ):
        return False
    candidate_doi, doi_conflict = _identifier_repair_candidate_doi(candidate)
    if doi_conflict:
        return False
    declared_doi = _normalize_doi_value(ref.get("doi"))
    if (
        candidate_doi and declared_doi
        and candidate_doi.casefold() == declared_doi.casefold()
    ):
        return False
    return not _is_published_preprint_candidate(ref, candidate, attempts)


def _identifier_repair_explicit_rejection_reason(
    ref: dict, candidate: dict, attempts: list[dict],
) -> str | None:
    _svc = _resolve_module()
    _is_published_preprint_candidate = _svc._is_published_preprint_candidate
    metadata_match = candidate.get("metadata_match")
    if not isinstance(metadata_match, dict):
        return "selected record lacks a metadata match profile"
    if (
        candidate.get("ordinal_conflict") is True
        or candidate.get("metadata_conflict") is True
        or metadata_match.get("ordinal_conflict") is True
        or metadata_match.get("metadata_conflict") is True
    ):
        return "metadata candidate has an explicit ordinal or metadata conflict"
    candidate_doi, doi_conflict = _identifier_repair_candidate_doi(candidate)
    if doi_conflict:
        return "selected record contains conflicting DOI evidence"
    declared_doi = _normalize_doi_value(ref.get("doi"))
    if candidate_doi and declared_doi and candidate_doi.casefold() == declared_doi.casefold():
        return "selected record repeats the DOI already refuted by the citation"
    metadata_reason = _metadata_candidate_rejection_reason(
        ref,
        candidate.get("matched_title"),
        metadata_match,
        candidate_type=candidate.get("work_type"),
    )
    if metadata_reason:
        return metadata_reason
    if _is_published_preprint_candidate(ref, candidate, attempts):
        return "selected record is an unsupported preprint/publication substitution"
    return None
