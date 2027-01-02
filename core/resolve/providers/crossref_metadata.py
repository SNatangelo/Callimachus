#!/usr/bin/env python3
# core/resolve/providers/crossref_metadata.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref DOI and metadata-search resolver module."""

from __future__ import annotations

from difflib import SequenceMatcher
from functools import partial
import hashlib
import html
import json
import urllib.error
import urllib.parse

from core.selected_metadata_receipt import build_selected_metadata_receipt

try:
    from .. import matching as _matching
    from .. import sources as _sources
    from ..evidence.title_records import normalize_title_aliases
    from ..matching.profiles import _article_coordinate_eligible
    from ._crossref import candidates as _crossref_candidates
    from ._crossref import coverage as _crossref_coverage
    from ._crossref import eligibility as _crossref_eligibility
    from ._crossref import evaluation as _crossref_evaluation
    from ._crossref import provenance as _crossref_provenance
    from ._crossref import query as _crossref_query
    from ._crossref import responses as _crossref_responses
    from ._crossref.ambiguous_boundary import (
        _ambiguous_boundary_article_proof,
        _ambiguous_boundary_cited_families,
        _ambiguous_boundary_family_key,
        _ambiguous_boundary_page_span,
        _ambiguous_boundary_search_and_direct_proofs_agree,
        _ambiguous_boundary_search_source,
        _ambiguous_boundary_source_anchor,
        _ambiguous_boundary_source_venue_proof,
        _ambiguous_boundary_span,
        _trim_source_punctuation,
    )
    from ._crossref.coordinates import (
        _DOTTED_UPPER_INITIALISM,
        _TITLELESS_NATIVE_VENUE_COMPOSITION_RULE,
        _coordinate_venue_key,
        _normalized_crossref_issns,
        _ordered_native_venue_composition_witness,
        _registered_titled_coordinate_details,
        _titleless_coordinate_details,
        _titleless_coordinate_venue_alias,
        _titleless_coordinate_venue_matches,
        _titleless_native_venue_composition_witness,
    )
    from ._crossref.eligibility import (
        _CROSSREF_WHOLE_BOOK_TYPES,
        _crossref_candidate_matches_cited_book_edition_isbn,
        _crossref_discovered_book_edition_rejection_reason,
        _has_matching_cited_crossref_isbn,
        _standard_isbn_key,
    )
    from ._crossref.locators import (
        _GENERIC_NATIVE_RECORD_FIELDS,
        _REGISTERED_SCOPE_NATIVE_RECORD_FIELDS,
        _generic_article_locator_source_details,
        _generic_json_sha256,
        _generic_native_locator_role,
        _generic_native_record_snapshot,
        _registered_scope_native_identity_matches,
        _registered_scope_native_record_snapshot,
        _registered_titleless_scope_query,
    )
    from ._crossref.proofs import (
        _CROSSREF_NATIVE_ARTICLE_PROOF_FIELDS,
        _CROSSREF_NATIVE_WORK_PROOF_FIELDS,
        _crossref_ambiguous_boundary_work_proof,
        _crossref_ambiguous_boundary_work_proof_is_valid,
        _crossref_doi_key,
        _crossref_native_work_proof_is_valid,
        _mint_crossref_native_work_proof,
    )
    from ._crossref.responses import (
        _date_parts_text,
    )
    from ._crossref.title import (
        _COMPACT_TEX_COMMANDS,
        _SELECTED_CROSSREF_TITLE_CONTEXT_FIELDS,
        _attach_crossref_title_aliases,
        _candidate_dedupe_key,
        _citation_title_exactly_equivalent,
        _compact_citation_title,
        _crossref_attested_title_aliases,
        _crossref_candidate_title_equivalent,
        _crossref_complete_title,
        _crossref_has_conflicting_cited_subtitle,
        _crossref_primary_title,
        _crossref_primary_title_match_profile,
        _literal_crossref_doi_echo,
        _selected_crossref_title_context,
        _titles_exactly_equivalent,
        _unsupported_title_fragment,
    )
    from ._crossref.ambiguous_boundary import (
        _crossref_ambiguous_boundary_attempt_proof,
        _crossref_ambiguous_boundary_journal_alias_assessment,
        _crossref_ambiguous_boundary_relock,
        _crossref_ambiguous_boundary_relock_details,
    )
    from ._crossref.constants import (
        NAME,
        _AMBIGUOUS_TITLE_JOURNAL_RULE,
        _AMBIGUOUS_TITLE_JOURNAL_VALIDATED_VIA,
        _CROSSREF_NATIVE_WORK_PROOF_FIELD,
        _GENERIC_ARTICLE_LOCATOR_CERTIFICATE_KEY,
        _GENERIC_ARTICLE_LOCATOR_RULE,
        _GENERIC_ARTICLE_LOCATOR_SEARCH_RULE,
        _GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA,
        _REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY,
        _REGISTERED_SOURCE_SCOPE_SEARCH_RULE,
        _REGISTERED_TITLED_COORDINATE_RULE,
        _REGISTERED_TITLED_COORDINATE_VALIDATION,
        _SELECTED_CROSSREF_TITLE_CONTEXT_FIELD,
        _TITLELESS_NATIVE_VENUE_COMPOSITION_KEY,
    )
    from ._crossref.coordinate_resolution import (
        _crossref_registered_titled_coordinate_certificate,
        _resolve_generic_article_locator_doi,
        _resolve_registered_titled_coordinate_doi,
        _resolve_registered_titleless_coordinate_doi,
    )
    from ._crossref.doi_resolution import (
        _fulltext_meta,
        _raise_identifier_repair_cooldown,
        _resolve_doi_impl,
    )
    from ._crossref.locator_certificates import (
        _crossref_generic_article_locator_certificate,
        _crossref_titleless_coordinate_certificate,
        _generic_article_locator_profile,
        _revalidate_registered_titleless_scope_collection,
    )
    from ._crossref.locator_relock import (
        _crossref_generic_article_locator_relock,
    )
    from ._crossref.responses import _MalformedCrossrefResponse
    from ._issue_common import coordinate as _coordinate
except ImportError:  # direct execution fallback
    from resolve import matching as _matching
    from resolve import sources as _sources
    from resolve.evidence.title_records import normalize_title_aliases
    from resolve.matching.profiles import _article_coordinate_eligible
    from resolve.providers._crossref import candidates as _crossref_candidates
    from resolve.providers._crossref import coverage as _crossref_coverage
    from resolve.providers._crossref import eligibility as _crossref_eligibility
    from resolve.providers._crossref import evaluation as _crossref_evaluation
    from resolve.providers._crossref import provenance as _crossref_provenance
    from resolve.providers._crossref import query as _crossref_query
    from resolve.providers._crossref import responses as _crossref_responses
    from resolve.providers._crossref.ambiguous_boundary import (
        _ambiguous_boundary_article_proof,
        _ambiguous_boundary_cited_families,
        _ambiguous_boundary_family_key,
        _ambiguous_boundary_page_span,
        _ambiguous_boundary_search_and_direct_proofs_agree,
        _ambiguous_boundary_search_source,
        _ambiguous_boundary_source_anchor,
        _ambiguous_boundary_source_venue_proof,
        _ambiguous_boundary_span,
        _trim_source_punctuation,
    )
    from resolve.providers._crossref.coordinates import (
        _DOTTED_UPPER_INITIALISM,
        _TITLELESS_NATIVE_VENUE_COMPOSITION_RULE,
        _coordinate_venue_key,
        _normalized_crossref_issns,
        _ordered_native_venue_composition_witness,
        _registered_titled_coordinate_details,
        _titleless_coordinate_details,
        _titleless_coordinate_venue_alias,
        _titleless_coordinate_venue_matches,
        _titleless_native_venue_composition_witness,
    )
    from resolve.providers._crossref.eligibility import (
        _CROSSREF_WHOLE_BOOK_TYPES,
        _crossref_candidate_matches_cited_book_edition_isbn,
        _crossref_discovered_book_edition_rejection_reason,
        _has_matching_cited_crossref_isbn,
        _standard_isbn_key,
    )
    from resolve.providers._crossref.locators import (
        _GENERIC_NATIVE_RECORD_FIELDS,
        _REGISTERED_SCOPE_NATIVE_RECORD_FIELDS,
        _generic_article_locator_source_details,
        _generic_json_sha256,
        _generic_native_locator_role,
        _generic_native_record_snapshot,
        _registered_scope_native_identity_matches,
        _registered_scope_native_record_snapshot,
        _registered_titleless_scope_query,
    )
    from resolve.providers._crossref.proofs import (
        _CROSSREF_NATIVE_ARTICLE_PROOF_FIELDS,
        _CROSSREF_NATIVE_WORK_PROOF_FIELDS,
        _crossref_ambiguous_boundary_work_proof,
        _crossref_ambiguous_boundary_work_proof_is_valid,
        _crossref_doi_key,
        _crossref_native_work_proof_is_valid,
        _mint_crossref_native_work_proof,
    )
    from resolve.providers._crossref.responses import (
        _date_parts_text,
    )
    from resolve.providers._crossref.title import (
        _COMPACT_TEX_COMMANDS,
        _SELECTED_CROSSREF_TITLE_CONTEXT_FIELDS,
        _attach_crossref_title_aliases,
        _candidate_dedupe_key,
        _citation_title_exactly_equivalent,
        _compact_citation_title,
        _crossref_attested_title_aliases,
        _crossref_candidate_title_equivalent,
        _crossref_complete_title,
        _crossref_has_conflicting_cited_subtitle,
        _crossref_primary_title,
        _crossref_primary_title_match_profile,
        _literal_crossref_doi_echo,
        _selected_crossref_title_context,
        _titles_exactly_equivalent,
        _unsupported_title_fragment,
    )
    from resolve.providers._crossref.responses import _MalformedCrossrefResponse
    from resolve.providers._issue_common import coordinate as _coordinate

from core.resolve.providers._crossref.discovery.ambiguous_search import run_ambiguous_boundary
from core.resolve.providers._crossref.discovery.generic_locator import run_generic_locator
from core.resolve.providers._crossref.discovery.ledger import SearchLedger
from core.resolve.providers._crossref.discovery.ordinary import ordinary_search
from core.resolve.providers._crossref.discovery.registered_titled import run_registered_titled
from core.resolve.providers._crossref.discovery.rejections import (
    candidate_is_eligible,
    record_candidate_rejection,
)
from core.resolve.providers._crossref.discovery.request import DiscoverRequest
from core.resolve.providers._crossref.discovery.search_io import issue_search
from core.resolve.providers._crossref.discovery.titleless import run_titleless


MANIFEST = {
    "origin": "crossref",
    "weak_abstract_origin": True,
    "via_aliases": [
        "crossref",
        "doi.org",
        "crossref+doi.org",
        "identifier_validation:crossref",
    ],
}

# This is deliberately separate from title discovery.  It can establish only a
# positive contradiction: a unique, incompatible Crossref work whose published
# page range contains the citation's claimed range.
COORDINATE_OCCUPANCY = _crossref_coverage.COORDINATE_OCCUPANCY
_matched_authors = _crossref_responses._matched_authors
_matched_author_records = _crossref_responses._matched_author_records
_crossref_author_record = _crossref_responses._crossref_author_record
_matched_author_projection = _crossref_responses._matched_author_projection
_crossref_venue_variants = _crossref_responses._crossref_venue_variants
_generic_article_locator_query = _crossref_query._generic_article_locator_query
_generic_article_locator_query_url = _crossref_query._generic_article_locator_query_url
_registered_titleless_scope_query_url = _crossref_query._registered_titleless_scope_query_url
def _crossref_metadata_match_profile(ref: dict, msg: dict) -> dict:
    """Score the complete Crossref title, with a narrow corroborated primary-title path."""
    from core.resolve import service as resolve_mod

    complete_title = _crossref_complete_title(msg)
    profile = resolve_mod._metadata_match_profile(ref, msg, complete_title)
    if complete_title == _crossref_primary_title(msg):
        selected = profile
    else:
        selected = _crossref_primary_title_match_profile(ref, msg) or profile
    aliases = _crossref_attested_title_aliases(msg)
    cited_doi = _crossref_doi_key(ref.get("doi"))
    record_doi = _crossref_doi_key(msg.get("DOI"))
    if cited_doi and cited_doi != record_doi:
        aliases = []
    if (
        aliases
        and selected.get("ordinal_conflict") is not True
        and selected.get("metadata_conflict") is not True
        and not _crossref_has_conflicting_cited_subtitle(ref, msg)
    ):
        for alias in aliases:
            alias_profile = resolve_mod._metadata_match_profile(
                ref, msg, alias["title"],
            )
            alias_overlap = alias_profile.get("title_overlap")
            selected_overlap = selected.get("title_overlap")
            if (
                alias_profile.get("ordinal_conflict") is True
                or alias_profile.get("metadata_conflict") is True
                or not isinstance(alias_overlap, (int, float))
                or isinstance(selected_overlap, (int, float))
                and alias_overlap <= selected_overlap
            ):
                continue
            # Reuse the ordinary profile's scoring and its title guards. Preserve
            # the selected record's non-title evidence and canonical title.
            selected["title_overlap"] = alias_overlap
            selected["score"] = alias_profile.get("score", selected.get("score"))
            if alias_profile.get("year_mismatch_plausible") is True:
                selected["year_mismatch_plausible"] = True
            else:
                selected.pop("year_mismatch_plausible", None)
    selected.pop(_TITLELESS_NATIVE_VENUE_COMPOSITION_KEY, None)
    witness = _titleless_native_venue_composition_witness(ref, msg)
    if witness is not None:
        selected[_TITLELESS_NATIVE_VENUE_COMPOSITION_KEY] = witness
    return selected


def supports(ref: dict) -> bool:
    from core.resolve import service as resolve_mod

    return (
        not ref.get("url")
        and (
            _titleless_coordinate_details(ref) is not None
            or _generic_article_locator_source_details(ref) is not None
            or _ambiguous_boundary_search_source(ref) is not None
            or (
                resolve_mod._article_like_resolution_candidate(ref)
                and (
                    ref.get("source_type") == "article"
                    or bool(resolve_mod._article_title_candidate(ref))
                )
            )
        )
    )


def supports_identifier_fallback(ref: dict) -> bool:
    """Keep the historical hard-identifier repair eligibility, including URL refs."""
    from core.resolve import service as resolve_mod

    source_kind = ref.get("source_kind") or ref.get("source_type")
    source_type = ref.get("source_type")
    return bool(
        source_kind == "article_like"
        or source_type == "article"
        or ref.get("doi")
        or ref.get("pmid")
        or resolve_mod._article_title_candidate(ref)
    )


def discover_identifier_fallback(ref: dict) -> dict | None:
    """Run the Crossref repair contract, including its narrow short-title rule."""
    return discover(ref, identifier_fallback=True)


def supports_identifier_validation(ref: dict) -> bool:
    from core.resolve import service as resolve_mod

    return bool(ref.get("doi") and resolve_mod._article_like_resolution_candidate(ref))


def validate_discovered_identifier(
    ref: dict, identifier: dict | object,
) -> dict:
    """Validate one selected record DOI against the cited bibliographic fields."""
    if not isinstance(identifier, dict) or identifier.get("type") != "doi":
        return {"status": "unverified", "via": "crossref",
                "reason": "unsupported discovered identifier validation request"}
    from core.resolve import service as resolve_mod

    requested = resolve_mod._normalize_doi_value(identifier.get("value"))
    if not requested:
        return {"status": "unverified", "via": "crossref",
                "reason": "discovered DOI is empty or invalid"}
    result = _resolve_doi_impl(
        requested, ref=ref, require_exact_returned_doi=True,
        force_exact_returned_doi=True,
    )
    if result.get("status") == "resolved":
        result = dict(result)
        result["doi"] = requested
        result["resolved_identifier"] = {
            "type": "doi", "value": requested, "validated_via": "crossref",
        }
    return result


def supports_coordinate_occupancy(ref: dict) -> bool:
    return _crossref_coverage.supports_coordinate_occupancy(
        ref,
        article_coordinate_eligible=_article_coordinate_eligible,
        coordinate=_coordinate,
    )


def occupy_coordinates(ref: dict) -> dict:
    from core.resolve import service as resolve_mod

    return _crossref_coverage.occupy_coordinates(
        ref,
        get=resolve_mod._get,
        coordinate=_coordinate,
        complete_title=_crossref_complete_title,
        match_profile=_crossref_metadata_match_profile,
        matched_authors=_matched_authors,
        title_overlap=resolve_mod.title_overlap,
    )


def resolve_doi(doi: str, *, ref: dict | None = None) -> dict:
    """Look up a DOI while preserving the existing general lookup contract."""
    return _resolve_doi_impl(doi, ref=ref)


def _resolve_discovered_doi_exact(doi: str, *, ref: dict | None = None) -> dict:
    """Look up a metadata-discovered DOI and require its exact returned DOI."""
    return _resolve_doi_impl(
        doi, ref=ref, require_exact_returned_doi=True,
    )


def discover(ref: dict, *, identifier_fallback: bool = False) -> dict | None:
    from core.resolve import decision as decision_mod
    from core.resolve import service as resolve_mod

    title = resolve_mod._article_title_candidate(ref)
    raw = ref.get("raw_entry") or ""
    author = (ref.get("first_author") or "").casefold() or resolve_mod._first_author_key(raw)
    year = ref.get("year")
    ledger = SearchLedger(ref, identifier_fallback)

    query = (title or "")[:300]
    if author:
        query += f" {author}"
    req = DiscoverRequest(
        ref=ref, identifier_fallback=identifier_fallback,
        title=title, raw=raw, author=author, year=year, query=query,
        resolve_mod=resolve_mod, decision_mod=decision_mod,
    )

    def resolved_result_is_identity_locked(result: dict) -> bool:
        evidence = {
            "has_author": resolve_mod._has_author(ref),
            "has_year": bool(ref.get("year")),
        }
        return resolve_mod._resolved_identity_is_locked(ref, evidence, result, [])

    def resolved_result_needs_registered_coordinate_check(result: dict) -> bool:
        """Continue only when a provisional ordinary result is not identity-locked."""
        if (
            result.get("status") != "resolved"
            or _registered_titled_coordinate_details(ref) is None
        ):
            return False
        return not resolved_result_is_identity_locked(result)

    generic_result = run_generic_locator(req, ledger)
    if generic_result is not None:
        return generic_result

    if not title:
        ambiguous_boundary_anchor = _ambiguous_boundary_search_source(ref)
        if ambiguous_boundary_anchor is not None:
            return run_ambiguous_boundary(req, ledger, ambiguous_boundary_anchor)

        return run_titleless(req, ledger)

    items, year_filter_applied, initial_search_failure = ordinary_search(req, ledger)

    def evaluate_items(pool_items: list[dict]) -> dict:
        return _crossref_evaluation.evaluate_items(
            pool_items,
            ref=ref,
            identifier_fallback=identifier_fallback,
            fallback_complete=ledger.fallback_complete,
            malformed_response_seen=ledger.malformed_seen,
            year_filter_applied=year_filter_applied,
            candidate_rejections=ledger.rejections,
            candidate_is_eligible=partial(candidate_is_eligible, req),
            record_candidate_rejection=partial(record_candidate_rejection, req, ledger),
            with_candidate_rejections=ledger.with_rejections,
            identity_search=ledger.identity_search,
            via=NAME,
            title_context_field=_SELECTED_CROSSREF_TITLE_CONTEXT_FIELD,
            resolve_mod=resolve_mod,
            decision_mod=decision_mod,
            matching_profiles=_matching.profiles,
            metadata_match_profile=_crossref_metadata_match_profile,
            complete_title=_crossref_complete_title,
            crossref_doi_key=_crossref_doi_key,
            unsupported_title_fragment=_unsupported_title_fragment,
            citation_title_exactly_equivalent=_citation_title_exactly_equivalent,
            has_conflicting_cited_subtitle=_crossref_has_conflicting_cited_subtitle,
            matches_cited_book_edition_isbn=_crossref_candidate_matches_cited_book_edition_isbn,
            candidate_title_equivalent=_crossref_candidate_title_equivalent,
            matched_authors=_matched_authors,
            primary_title_match_profile=_crossref_primary_title_match_profile,
            fulltext_meta=_fulltext_meta,
            attach_title_aliases=_attach_crossref_title_aliases,
            selected_title_context=_selected_crossref_title_context,
        )

    candidate_pool = list(items)
    first_result = evaluate_items(candidate_pool)
    if (
        first_result.get("status") == "resolved"
        and not resolved_result_needs_registered_coordinate_check(first_result)
    ):
        return first_result
    raw_query = req.whole_entry
    if not raw_query:
        return first_result
    raw_failure_reason = None
    try:
        raw_items, _, _, malformed_items = issue_search(req, ledger, raw_query, None)
        ledger.record_malformed(malformed_items)
    except urllib.error.HTTPError as exc:
        ledger.fallback_complete = False
        raw_failure_reason = f"raw-citation Crossref query failed: HTTP {exc.code}"
        raw_items = []
    except _MalformedCrossrefResponse:
        ledger.fallback_complete = False
        ledger.malformed_seen = True
        raw_failure_reason = "raw-citation Crossref query returned a malformed response"
        raw_items = []
    except Exception as exc:
        if identifier_fallback:
            _raise_identifier_repair_cooldown(exc, resolve_mod)
        ledger.fallback_complete = False
        raw_failure_reason = f"raw-citation Crossref query failed: {type(exc).__name__}"
        raw_items = []
    ledger.refresh_after_ordinary()
    pool_keys = {_candidate_dedupe_key(msg) for msg in candidate_pool}
    for msg in raw_items:
        key = _candidate_dedupe_key(msg)
        if key not in pool_keys:
            pool_keys.add(key)
            candidate_pool.append(msg)
    final_result = evaluate_items(candidate_pool)
    if raw_failure_reason:
        if not candidate_pool:
            final_result["status"] = "unresolved"
        final_result["reason"] = "; ".join(filter(None, (
            final_result.get("reason"), raw_failure_reason,
        )))
        final_result["identity_search"] = ledger.identity_search("inconclusive")
    if initial_search_failure:
        final_result["reason"] = "; ".join(filter(None, (
            final_result.get("reason"), initial_search_failure,
        )))

    # A resolved ordinary row may still be provisional: only continue it when
    # the shared identity-lock predicate withholds it and the source has a
    # complete registered article tuple.  The NLM route searches complete
    # registered ISSN scopes and independently refetches one source-proved row.
    titled_details = _registered_titled_coordinate_details(ref)
    if final_result.get("status") == "resolved" and (
        titled_details is None
        or resolved_result_is_identity_locked(final_result)
    ):
        return final_result
    if titled_details is None:
        return final_result

    return run_registered_titled(req, ledger, final_result, titled_details)
