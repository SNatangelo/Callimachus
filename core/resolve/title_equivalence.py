#!/usr/bin/env python3
# core/resolve/title_equivalence.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Preferred-metadata adoption and title-equivalence helpers for resolved results."""

import importlib

try:
    from .provider_attempts import _attempt_doi
    from .evidence.fulltext_links import _capture_auxiliary_fulltext_links, _result_doi
    from .matching.profiles import _metadata_has_canonical_host
    from .doi_values import _normalize_doi_value
    from .decision_candidate_unit import candidate_unit_conflict_reason
    from .decision import _prefer_metadata_candidate
    from .identifier_trace import _resolved_identifier_summary
    from .matching.titles import _title_key, _title_key_contains, _titles_exactly_match
    from . import policy as resolver_policy
    from .evidence.title_records import (
        selected_title_aliases,
        title_alias_context_is_admissible,
        validate_title_aliases,
    )
except ImportError:  # direct execution
    from resolve.provider_attempts import _attempt_doi
    from resolve.evidence.fulltext_links import _capture_auxiliary_fulltext_links, _result_doi
    from resolve.matching.profiles import _metadata_has_canonical_host
    from resolve.doi_values import _normalize_doi_value
    from resolve.decision_candidate_unit import candidate_unit_conflict_reason
    from resolve.decision import _prefer_metadata_candidate
    from resolve.identifier_trace import _resolved_identifier_summary
    from resolve.matching.titles import _title_key, _title_key_contains, _titles_exactly_match
    from resolve import policy as resolver_policy
    from resolve.evidence.title_records import (
        selected_title_aliases,
        title_alias_context_is_admissible,
        validate_title_aliases,
    )


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def _adopt_preferred_metadata_candidate(
    ref: dict,
    current: dict | None,
    candidate: dict | None,
    attempts: list[dict] | None = None,
) -> dict | None:
    _svc = _resolve_module()
    _article_title_candidate = _svc._article_title_candidate
    _is_published_preprint_candidate = _svc._is_published_preprint_candidate
    if _is_published_preprint_candidate(ref, candidate, attempts):
        return None if _is_published_preprint_candidate(ref, current, attempts) else current
    if candidate is None:
        return None if _is_published_preprint_candidate(ref, current, attempts) else current
    current_is_published_preprint = _is_published_preprint_candidate(ref, current, attempts)
    if current_is_published_preprint and candidate.get("status") != "resolved":
        return None
    if current_is_published_preprint:
        current = None
    preferred = _prefer_metadata_candidate(ref, current, candidate, attempts)
    if preferred is None:
        return None
    if preferred is candidate and current and current is not candidate:
        enriched = resolver_policy.capture_same_work_companion_links(
            ref,
            preferred,
            current,
            article_title_candidate=_article_title_candidate,
            title_key=_title_key,
            title_key_contains=_title_key_contains,
            metadata_has_canonical_host=_metadata_has_canonical_host,
            capture_auxiliary_fulltext_links=_capture_auxiliary_fulltext_links,
        )
        if enriched is not None:
            # These links were already admitted against ``current``.  Retain
            # their identity context when metadata preference changes winner;
            # the same-work gate above still governs newly encountered links.
            enriched = dict(enriched)
            _capture_auxiliary_fulltext_links(
                enriched,
                via=str(current.get("via") or "resolver"),
                links=current.get("auxiliary_fulltext_links"),
                candidate=current,
            )
        return enriched
    return preferred


def _result_title_overlap(result: dict | None) -> float:
    """Title overlap of a resolver result, read from its nested ``metadata_match``.

    Resolver results store the overlap inside ``metadata_match`` (the scoring
    profile), not as a top-level key — so callers must dig in to compare matches.
    Returns 0.0 when absent so comparisons degrade safely.
    """
    if not result:
        return 0.0
    overlap = (result.get("metadata_match") or {}).get("title_overlap")
    return overlap if isinstance(overlap, (int, float)) else 0.0


def _project_bound_title_aliases(
    ref: dict, result: dict, *, status: str,
) -> dict:
    """Keep typed aliases bound to this selected record and effective status."""
    projected = dict(result)
    raw_aliases = result.get("matched_title_aliases")
    alias_context = dict(result)
    alias_context["status"] = status
    if (
        raw_aliases is None
        or not title_alias_context_is_admissible(
            alias_context, effective_status=status,
        )
    ):
        projected.pop("matched_title_aliases", None)
        return projected
    try:
        aliases = selected_title_aliases(ref, alias_context)
    except ValueError:
        aliases = []
    canonical_key = _title_key(result.get("matched_title"))
    aliases = [
        alias for alias in aliases
        if _title_key(alias.get("title")) != canonical_key
    ]
    if aliases:
        projected["matched_title_aliases"] = aliases
    else:
        projected.pop("matched_title_aliases", None)
    return projected


def _metadata_result_title_equivalent(ref: dict, result: dict) -> bool:
    """Compare the cited title with the canonical or selected record alias."""
    cited_title = ref.get("title") or _resolve_module()._article_title_candidate(ref)
    if _titles_exactly_match(cited_title, result.get("matched_title")):
        return True

    if _resolved_identifier_summary(result):
        try:
            aliases = selected_title_aliases(ref, result)
        except (TypeError, ValueError):
            return False
    else:
        context = result.get("_selected_crossref_title_context")
        record_id = (
            context.get("record_id") if isinstance(context, dict)
            and context.get("provider") == "crossref" else None
        )
        candidate_doi = _normalize_doi_value(record_id)
        result_doi = _normalize_doi_value(_result_doi(result))
        if (
            result.get("status") == "resolved"
            and result.get("via") == "crossref_metadata"
            and result.get("resolution_basis") == "metadata_search"
            and candidate_doi
            and (not result_doi or result_doi == candidate_doi)
        ):
            # A metadata result selects a candidate record without validating
            # its DOI as the cited identity. Validate only the alias rows'
            # binding to that exact Crossref record; identity admission stays
            # in the normal source-aware lock below.
            try:
                aliases = validate_title_aliases(
                    result.get("matched_title_aliases"),
                    {"scheme": "doi", "value": candidate_doi},
                )
            except (TypeError, ValueError):
                return False
            if not aliases or any(
                alias.get("provider") != "crossref"
                or _normalize_doi_value(alias.get("provider_record_id")) != candidate_doi
                for alias in aliases
            ):
                return False
        else:
            return False
    return any(
        _titles_exactly_match(cited_title, alias.get("title"))
        for alias in aliases
    )


def _final_title_overlap(ref: dict, result: dict, raw_entry: str | None):
    """Use a selected provider's alias-aware profile, with the normal title guards."""
    _svc = _resolve_module()
    _metadata_match_profile = _svc._metadata_match_profile
    title_overlap = _svc.title_overlap
    aliases = result.get("matched_title_aliases") or []
    if not aliases:
        return title_overlap(result.get("matched_title"), raw_entry)
    profile = result.get("metadata_match")
    overlap = profile.get("title_overlap") if isinstance(profile, dict) else None
    if isinstance(overlap, (int, float)):
        return overlap
    scores = []
    for title in [result.get("matched_title"), *(row.get("title") for row in aliases)]:
        if not isinstance(title, str) or not title.strip():
            continue
        candidate = _metadata_match_profile(ref, {}, title)
        candidate_overlap = candidate.get("title_overlap")
        if (
            candidate.get("ordinal_conflict") is not True
            and candidate.get("metadata_conflict") is not True
            and isinstance(candidate_overlap, (int, float))
        ):
            scores.append(candidate_overlap)
    return max(scores) if scores else title_overlap(result.get("matched_title"), raw_entry)


def _promote_validated_identifier_once(
    ref: dict,
    result: dict | None,
    attempts: list[dict],
    *,
    trusted_publisher_uri_attestation: bool = False,
) -> dict | None:
    """Do not repeat a direct Crossref validation already recorded this run."""
    _svc = _resolve_module()
    _is_published_preprint_candidate = _svc._is_published_preprint_candidate
    _promote_validated_identifier = _svc._promote_validated_identifier
    doi = _normalize_doi_value(_result_doi(result))
    has_matching_validation = any(
        isinstance(attempt, dict)
        and attempt.get("via") == "identifier_validation:crossref"
        and attempt.get("identifier_type") == "doi"
        and _normalize_doi_value(attempt.get("identifier_value")) == doi
        for attempt in attempts or ()
    )
    has_matching_epmc_discovery = any(
        isinstance(attempt, dict)
        and attempt.get("via") == "europepmc"
        and _normalize_doi_value(attempt.get("doi") or _attempt_doi(attempt)) == doi
        for attempt in attempts or ()
    )
    if (
        doi
        and not ref.get("doi")
        and has_matching_validation
        and has_matching_epmc_discovery
        and not _is_published_preprint_candidate(ref, result, attempts)
        # A recorded validation does not mean the DOI was admitted: a record
        # the published-unit rule withholds goes through the full promotion again.
        and candidate_unit_conflict_reason(ref, result, doi) is None
    ):
        return result
    if trusted_publisher_uri_attestation:
        return _promote_validated_identifier(
            ref, result, attempts, trusted_publisher_uri_attestation=True,
        )
    return _promote_validated_identifier(ref, result, attempts)
