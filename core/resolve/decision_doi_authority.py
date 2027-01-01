#!/usr/bin/env python3
# core/resolve/decision_doi_authority.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Exact-DOI registration evidence and DOI authority rehydration helpers."""

from __future__ import annotations

try:
    from .decision_identity_values import _normalize_identity_value
    from .decision_lookup import _resolve_module
except ImportError:  # direct execution fallback
    from resolve.decision_identity_values import _normalize_identity_value
    from resolve.decision_lookup import _resolve_module


def _matching_doi_handle_attempt(doi: str, attempts: list[dict]) -> dict | None:
    """Return only completed exact-DOI registration evidence."""
    expected = _normalize_identity_value("doi", doi).casefold()
    if not expected:
        return None
    resolve_mod = _resolve_module()
    for attempt in attempts or ():
        if not isinstance(attempt, dict) or attempt.get("enrichment_only") is True:
            continue
        status = attempt.get("status")
        authority_method = resolve_mod._doi_authority_attempt_method(attempt, doi)
        if status not in {"resolved", "not_found"}:
            continue
        via = attempt.get("via")
        if via == "doi.org":
            if authority_method not in {"doiRA", "handle", None}:
                continue
        elif (
            via == "identifier_authority:doi.org"
            and attempt.get("provider_via") in {"doi.org", "doiRA"}
            and attempt.get("attempt_kind") == "identifier_fallback"
            and authority_method in {"doiRA", "handle", None}
        ):
            pass
        else:
            continue
        identifiers = attempt.get("identifiers")
        if not isinstance(identifiers, dict):
            continue
        actual = _normalize_identity_value("doi", identifiers.get("doi")).casefold()
        if actual == expected:
            return attempt
    return None


def _doi_authority_from_attempt(doi: str, attempt: dict, attempts: list[dict]) -> dict:
    """Rehydrate one exact proof and its paired WhichRA routing observation."""
    resolve_mod = _resolve_module()
    session = resolve_mod._doi_authority_session.get()
    routed = session.routing_authority(doi) if session is not None else None
    if isinstance(routed, dict):
        return routed
    authority = {
        "status": attempt.get("status"),
        "via": "doi.org",
        "reason": attempt.get("reason"),
        "requested_doi": doi,
        "authority_method": resolve_mod._doi_authority_attempt_method(attempt, doi),
        "request_url": attempt.get("record_id"),
        "http_status": attempt.get("http_status"),
    }
    expected = _normalize_identity_value("doi", doi).casefold()
    agency_attempt = next((item for item in reversed(attempts or ())
        if isinstance(item, dict)
        and resolve_mod._doi_authority_attempt_method(item, doi) == "doiRA"
        and item.get("via") in {"doi.org", "identifier_authority:doi.org"}
        and isinstance(item.get("identifiers"), dict)
        and _normalize_identity_value(
            "doi", item["identifiers"].get("doi"),
        ).casefold() == expected
    ), None)
    if agency_attempt is not None:
        authority["_registration_agency_observation"] = (
            resolve_mod._doi_authority_observation_from_attempt(agency_attempt, doi)
        )
    return authority


def _doi_authority_agency(doi: str, authority: dict, attempts: list[dict], resolve_mod):
    observation = authority.get("_registration_agency_observation")
    if isinstance(observation, dict):
        return observation
    session = resolve_mod._doi_authority_session.get()
    routed = session.routing_authority(doi) if session is not None else None
    if isinstance(routed, dict):
        observation = routed.get("_registration_agency_observation")
        if isinstance(observation, dict):
            return observation
    expected = _normalize_identity_value("doi", doi).casefold()
    for attempt in reversed(attempts or ()):
        if (
            isinstance(attempt, dict)
            and resolve_mod._doi_authority_attempt_method(attempt, doi) == "doiRA"
            and attempt.get("via") in {"doi.org", "identifier_authority:doi.org"}
            and isinstance(attempt.get("identifiers"), dict)
            and _normalize_identity_value(
                "doi", attempt["identifiers"].get("doi"),
            ).casefold() == expected
        ):
            return resolve_mod._doi_authority_observation_from_attempt(attempt, doi)
    return resolve_mod._doi_registration_agency(doi)
