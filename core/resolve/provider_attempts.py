#!/usr/bin/env python3
# core/resolve/provider_attempts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Provider attempt ledger helpers: recording, projecting and summarising resolver attempt entries."""

try:
    from .evidence import publisher_native as _publisher_native
except ImportError:  # direct execution
    from resolve.evidence import publisher_native as _publisher_native


def _attempt_doi(attempt: dict | None) -> str:
    identifiers = attempt.get("identifiers") if isinstance(attempt, dict) else None
    return str(identifiers.get("doi") or "") if isinstance(identifiers, dict) else ""


def _crossref_metadata_search_complete(attempts: list[dict]) -> bool:
    """Whether Crossref metadata discovery already completed this citation search."""
    return any(
        isinstance(attempt, dict)
        and attempt.get("via") == "crossref_metadata"
        and isinstance(attempt.get("identity_search"), dict)
        and attempt["identity_search"].get("completion") == "complete"
        and isinstance(attempt["identity_search"].get("outcome"), str)
        and bool(attempt["identity_search"]["outcome"].strip())
        and attempt["identity_search"]["outcome"] != "inconclusive"
        for attempt in attempts or []
    )


def _attempt_year(candidate: dict | None) -> int | None:
    if not candidate:
        return None
    raw = (
        candidate.get("year")
        or candidate.get("matched_year")
        or (candidate.get("metadata_match") or {}).get("matched_year")
    )
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _take_candidate_rejections(attempts: list[dict], result: dict | None) -> dict | None:
    if not isinstance(result, dict):
        return result
    candidate_rejections = result.pop("_candidate_rejections", [])
    if isinstance(candidate_rejections, list):
        for item in candidate_rejections:
            if isinstance(item, dict):
                _publisher_native._strip_untrusted_publisher_uri_marker(item)
                attempts.append(item)
    return result


_LIBRARY_ONLY_ATTEMPT_FIELDS = frozenset({
    "_library_venue",
    "_selected_crossref_title_context",
    "_declared_crossref_title_context",
    "_arxiv_selected_publication_context",
    "_registered_doi_venue_context",
    "_same_edition_title_context",
    "selected_metadata_receipt",
    "matched_author_records",
    "matched_volume",
    "matched_issue",
    "matched_page",
    "matched_publisher",
    "matched_url",
    "matched_journal_abbrev",
    "matched_booktitle",
    "matched_page_start",
    "matched_page_end",
    "matched_article_number",
    "matched_website",
    "matched_site_name",
    "matched_access_date",
    "matched_language",
    "matched_note",
    "matched_edition",
    "matched_series",
    "matched_chapter",
    "matched_publisher_place",
    "matched_issn",
    "publication_date",
})

_CANDIDATE_IDENTIFIER_TYPES = frozenset({"doi", "pmid", "pmcid"})


_PROVIDER_OUTCOMES = frozenset({
    "not_found", "unavailable", "candidate_rejected", "matched",
})


def _provider_attempt_view(
    result: dict,
    *,
    prefix: dict | None = None,
    exclude_fields: set[str] | frozenset[str] = frozenset(),
) -> dict:
    """Copy a provider result into the closed audit DTO."""
    internal_fields = {"candidate_identifiers"}
    provider_outcome = result.get("provider_outcome")
    if (
        type(provider_outcome) is str
        and provider_outcome in _PROVIDER_OUTCOMES
        and type(result.get("status")) is str
        and type(result.get("reason")) is str
    ):
        # Provider adapters express the same outcome through the typed status,
        # reason, and any metadata profile.  Keep those facts in the attempt.
        internal_fields.add("provider_outcome")
    metadata_match = result.get("metadata_match")
    if (
        type(result.get("metadata_conflict")) is bool
        and type(metadata_match) is dict
        and metadata_match.get("metadata_conflict") is result["metadata_conflict"]
        and type(metadata_match.get("hard_conflicts")) is list
    ):
        # The typed profile keeps the exact conflict set and flags.
        internal_fields.add("metadata_conflict")
    attempt = {
        key: value for key, value in result.items()
        if key not in _LIBRARY_ONLY_ATTEMPT_FIELDS
        and key not in internal_fields
        and key not in exclude_fields
    }
    candidate_identifiers = result.get("candidate_identifiers")
    if "candidate_identifiers" in result and "candidate_identifiers" not in exclude_fields:
        if (
            type(candidate_identifiers) is not dict
            or set(candidate_identifiers) - _CANDIDATE_IDENTIFIER_TYPES
        ):
            # Keep malformed or unsupported candidate identifier shapes visible
            # to the closed storage validator.
            attempt["candidate_identifiers"] = candidate_identifiers
        else:
            remaining_identifiers = dict(candidate_identifiers)
            if "doi" in remaining_identifiers:
                candidate_doi = remaining_identifiers.pop("doi")
                if "doi" not in attempt:
                    attempt["doi"] = candidate_doi
                elif attempt["doi"] != candidate_doi:
                    remaining_identifiers["doi"] = candidate_doi
            if remaining_identifiers:
                existing_identifiers = attempt.get("identifiers", {})
                if (
                    type(existing_identifiers) is dict
                    and all(
                        key not in existing_identifiers
                        or existing_identifiers[key] == value
                        for key, value in remaining_identifiers.items()
                    )
                ):
                    attempt["identifiers"] = {
                        **existing_identifiers, **remaining_identifiers,
                    }
                else:
                    # Conflicting values cannot be represented by one identifier
                    # map.  Leave the private key in the DTO so storage fails closed.
                    attempt["candidate_identifiers"] = candidate_identifiers
    metadata_match = attempt.get("metadata_match")
    if (
        type(metadata_match) is dict
        and "matched_venue" in metadata_match
        and "matched_venue" in attempt
        and type(attempt["matched_venue"]) is type(metadata_match["matched_venue"])
        and attempt["matched_venue"] == metadata_match["matched_venue"]
    ):
        attempt.pop("matched_venue")
    if prefix:
        return {**prefix, **attempt}
    return attempt


def _append_provider_attempt(
    attempts: list[dict],
    result: dict | None,
    *,
    prefix: dict | None = None,
    exclude_fields: set[str] | frozenset[str] = frozenset(),
) -> None:
    """Append typed resolver attempts while unwrapping private candidate audits."""
    if not isinstance(result, dict):
        attempts.append(result)
        return
    _publisher_native._strip_untrusted_publisher_uri_marker(result)
    first_rejection = len(attempts)
    result = _take_candidate_rejections(attempts, result)
    identifiers = result.get("candidate_identifiers")
    candidate_doi = identifiers.get("doi") if type(identifiers) is dict else None
    rejections = attempts[first_rejection:]
    if rejections and (not candidate_doi or any(row.get("doi") == candidate_doi for row in rejections)):
        # Candidate identifiers remain on the result, while their DOI is already
        # retained on its own rejection-attempt row.
        exclude_fields = set(exclude_fields) | {"candidate_identifiers"}
    attempt = _provider_attempt_view(
        result, prefix=prefix, exclude_fields=exclude_fields,
    )
    attempts.append(attempt)


def _append_doi_authority_attempts(
    attempts: list[dict], authority: dict, doi: str, *, via: str,
    identifier_fallback: bool = False,
) -> None:
    """Record the actual WhichRA observation and any raw Handle fallback."""
    agency = authority.get("_registration_agency_observation")
    if isinstance(agency, dict) and agency.get("request_url"):
        agency_status = agency.get("status")
        if agency_status == "resolved":
            detail = f"agency={agency.get('registration_agency')}"
        elif agency_status == "not_found":
            detail = "status=DOI does not exist"
        else:
            detail = str(agency.get("reason") or "inconclusive response")
        agency_attempt = {
            "status": agency_status,
            "via": via,
            "record_id": agency["request_url"],
            "reason": (
                f"DOI.org WhichRA registration check: {agency_status}; {detail}; "
                f"request_url={agency['request_url']}"
            ),
            "identifiers": {"doi": doi},
        }
        if agency_status == "unresolved":
            # WhichRA chooses the authority route; an inconclusive routing
            # response does not override the raw Handle fallback result.
            agency_attempt["enrichment_only"] = True
        if type(agency.get("http_status")) is int:
            agency_attempt["http_status"] = agency["http_status"]
        prefix = (
            {"attempt_kind": "identifier_fallback", "provider_via": "doiRA"}
            if identifier_fallback and agency_status != "unresolved" else None
        )
        _append_provider_attempt(attempts, agency_attempt, prefix=prefix)

    if authority.get("authority_method") != "handle":
        return
    handle_attempt = {
        key: value for key, value in authority.items()
        if key not in {
            "requested_doi", "request_url", "authority_method",
            "registration_agency", "_registration_agency_observation",
        }
    }
    handle_detail = handle_attempt.get("reason") or "DOI Handle response confirmed registration"
    handle_attempt.update(
        via=via,
        record_id=authority.get("request_url"),
        reason=(
            f"DOI.org Handle authority check: {authority.get('status')}; "
            f"{handle_detail}; request_url={authority.get('request_url')}"
        ),
        identifiers={"doi": doi},
    )
    if type(authority.get("http_status")) is int:
        handle_attempt["http_status"] = authority["http_status"]
    prefix = (
        {"attempt_kind": "identifier_fallback", "provider_via": "doi.org"}
        if identifier_fallback else None
    )
    _append_provider_attempt(attempts, handle_attempt, prefix=prefix)
