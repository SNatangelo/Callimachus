# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure Crossref identity-search provenance builders."""
from __future__ import annotations


def build_identity_search(
    outcome: str,
    *,
    registered_coordinate_search_used: bool,
    search_urls: list[str],
    search_failures: list[str],
    fallback_complete: bool,
) -> dict:
    """Build the identity-search provenance record from explicit search state."""
    contract = "Crossref bounded bibliographic title search"
    if registered_coordinate_search_used:
        contract += " plus complete registered NLM ISSN coordinate scopes"
    if search_urls:
        contract += "; issued request URLs: " + " | ".join(search_urls)
    if search_failures:
        contract += "; failed/incomplete requests: " + " | ".join(search_failures)
    incomplete = not fallback_complete or outcome == "inconclusive"
    return {
        "resolver": "crossref",
        "query_contract": contract,
        "completion": "incomplete" if incomplete else "complete",
        "outcome": "inconclusive" if incomplete else outcome,
    }


def malformed_candidate_rejection(
    doi_value: object, identity_search: dict, *, via: str,
) -> dict:
    """Build the withheld-identity record for a malformed Crossref candidate."""
    rejected = {
        "status": "unverified",
        "via": via,
        "reason": "Crossref candidate record is malformed (missing or invalid title); candidate identity withheld",
        "resolution_basis": "metadata_search",
        "existence_confidence": "low",
        "identity_search": identity_search,
    }
    if isinstance(doi_value, str) and doi_value.strip():
        rejected["doi"] = doi_value
    return rejected


def raw_candidate_rejection(
    doi_value: object, matched_title: object, identity_search: dict, *, via: str,
) -> dict:
    """Build the withheld-identity record for a raw-citation candidate lacking a title."""
    rejected = {
        "status": "unverified",
        "via": via,
        "reason": "raw-citation candidate withheld because no parsed cited title is available",
        "resolution_basis": "metadata_search",
        "existence_confidence": "low",
        "identity_search": identity_search,
    }
    if matched_title:
        rejected["matched_title"] = matched_title
    if isinstance(doi_value, str) and doi_value.strip():
        rejected["doi"] = doi_value
    return rejected
