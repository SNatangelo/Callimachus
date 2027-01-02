#!/usr/bin/env python3
# core/resolve/service.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
resolve.py — Phase 1b, axis 1 (existence) + text retrieval.

For a reference, tries to:
  1. verify it actually exists (DOI via Crossref, PMID via Europe PMC/PubMed,
     ISBN/title via OpenLibrary for books);
  2. retrieve the abstract / useful metadata when possible.

A distinction that must NOT be lost (status/reason never collapsed). The golden rule:
**a source is NEVER suspected as fabricated from search absence alone.** A hard unique-
identifier error or absence from an independently attested complete issue inventory may
support that suspicion; transport failures and incomplete inventories never do.

  - 'not_found'           => ONLY a unique DOI/PMID/ISBN that does NOT resolve.
                            HARD IDENTIFIER ERROR. It becomes suspected fabrication
                            only if independent metadata fallback also fails.
  - 'identifier_mismatch' => the DOI/PMID resolves, but to a work whose title CLEARLY
                            differs from the cited one. HARD IDENTIFIER ERROR
                            (wrong/copied DOI); not automatically fabrication if
                            independent metadata corroborates the cited source.
  - 'resolved'            => exists; optional abstract in --text-out. A title that only
                            partially matches adds a YELLOW WARNING
                            (title_flag='warn'), not a fabrication finding.
  - 'unverified'          => no strong identifier, or title-only search empty,
                            or PMID not in EPMC and unverifiable. NOT fabrication:
                            the report suggests "search online?" (opt-in).
  - 'unresolved'          => rate-limited (429) or network/HTTP: transient, retryable.
                            NOT fabrication.

Beyond existence, deterministically records (from service metadata) whether the full
text *exists at all*: `fulltext_exists` (true/false/unknown), `oa_status`
(open/paywalled/unknown), `work_type`. Used downstream to avoid requesting a full text
that doesn't exist (e.g. a conference abstract) and to weight verdicts seen only on the
abstract. All from metadata — no model prompts.

Book resolution (OpenLibrary + Google Books):
  - ISBN present → exact lookup (strong: not found = fabrication signal).
  - No ISBN but source_type='book' → title+author search (weak: unverified, not fabrication).
  - Books rarely have retrievable full text; fetch.py handles OA PDFs for articles.
    Attributed Google Books preview snippets may provide limited claim evidence.
  - `book_availability` (full | partial | none | unknown) records the catalog-declared
    preview scope as an ADVISORY provisioning hint (region/access dependent, never a
    verdict input); see `availability_note`.

Conference/proceedings cross-check: Crossref cannot tell a full proceedings paper from a
one-page meeting abstract, so a proceedings hit whose `fulltext_exists` is still 'unknown'
is re-checked against Europe PMC (authoritative for the 'meeting abstract' pubType). If
Europe PMC decides, its determination is adopted (`fulltext_exists_refined_by='europepmc'`),
so an abstract-only conference item is not chased as if a paywalled full text existed.

Polite pool: Crossref/Europe PMC give higher rate limits to clients that include a
contact email in the User-Agent. Pass it with --mailto or CITATION_VERIFIER_MAILTO
(recommended but optional). The email goes ONLY in the request header to those
services: it never appears in the report or project files.

Pure stdlib (urllib). Short timeouts, everything in try/except: the script NEVER
crashes on network errors; it degrades gracefully with explicit status/reason.

Usage:
  python -m core.resolve --run runs/<id> --ref-id r1 [--text-out abstract.txt]
      [--mailto you@uni.edu]
"""
import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
from datetime import datetime, timezone

try:
    from . import provider_config
    from . import sources as _sources
    from . import retraction_watch as _rw
    from . import result_metadata as _result_metadata
    from core.infra import perf as _perf
    from .providers.openalex import raw_source_pdf_url as _openalex_raw_source_pdf_url
    from .providers.europepmc import (
        _discovered_doi_metadata_candidate as _europepmc_discovered_doi_metadata_candidate,
    )
    from . import providers as resolver_modules
    from .journal_authority import assess_local_journal
    from .bibliographic_adjudication import (
        adjudicate_bibliographic_evidence,
        _declared_doi_other_work,
        _doi_within_one_edit,
        _source_doi_consistent,
        _doi_recovery_bibliography_matches,
        has_unresolved_identity_attempt,
        _resolved_identity_is_locked,
    )
    from . import policy as resolver_policy
    from .books import (
        _book_meta,
        _extract_book_title,
        _gb_availability,
        _googlebooks,
        _ol_availability,
        _openlibrary,
        _resolve_book,
    )
    from . import http as _http
    from .evidence import publisher_native as _publisher_native
    from .evidence.title_records import (
        normalize_title_aliases,
        resolution_title_alias_context,
        selected_title_aliases,
        title_alias_context_is_admissible,
        validate_title_aliases,
    )
    from .decision import (
        _build_resolution_decision,
        _has_published_journal_unit,
        _is_published_preprint_candidate,
        _metadata_identity_not_admitted,
        _prefer_metadata_candidate,
        _promote_validated_identifier,
        _result_has_pdf,
        _withhold_metadata_candidate_identity,
    )
    from .identifiers import (
        _doi_authority,
        _doi_handle_url,
        _doi_handle,
        _doi_registration_agency_url,
        _doi_registration_agency,
        _doi_authority_session,
        DoiAuthoritySession,
        bind_doi_authority_session as _bind_doi_authority_session,
        _epmc_fulltext_meta,
        _europepmc,
        _is_conference_type,
        _pmc_links_from_ids,
        _pubmed_enrich,
        _pubmed_citation_match,
        _pubmed_fetch_metadata,
        _pubmed_search_pmid,
        _xml_text,
        pubmed_exists,
    )
    from .providers._pubmed import coordinates as _pubmed_coordinates
    from .matching.titles import (
        TITLE_MISMATCH_MAX,
        TITLE_WARN_MAX,
        _article_like_resolution_candidate,
        _short_quoted_title_identifier_fallback_match,
        _title_key_contains,
        title_flag,
    )
    from .matching.authors import (
        _genuine_author_conflict,
        requires_same_work_correction_author_gate,
    )
    from .matching.titles import (
        TITLE_MIN_TOKENS,
        _abbreviated_title_tokens,
        _article_title_candidate,
        _same_work_title_match,
        _title_key,
        _title_match_score,
        _titles_exactly_match,
        title_overlap,
    )
    from .matching.authors import (
        _author_names_equivalent,
        _fold_author,
        _first_author_key,
    )
    from .matching.coordinates import _coordinate_value
    from .matching.profiles import (
        ABBREVIATED_TITLE_MAX_TOKENS,
        _article_coordinate_eligible,
        _journal_issue_eligible,
        _abbreviated_title_guard,
        _aggregate_metadata_identity_signals,
        _canonical_link_host,
        _metadata_has_canonical_host,
        _metadata_match_profile,
        _metadata_candidate_rejection_reason,
        is_unique_same_work_correction_candidate,
        is_same_work_correction_shape,
    )
    from .provider_attempts import (
        _CANDIDATE_IDENTIFIER_TYPES,
        _LIBRARY_ONLY_ATTEMPT_FIELDS,
        _PROVIDER_OUTCOMES,
        _append_doi_authority_attempts,
        _append_provider_attempt,
        _attempt_doi,
        _attempt_year,
        _crossref_metadata_search_complete,
        _provider_attempt_view,
        _take_candidate_rejections,
    )
    from .evidence.fulltext_links import (
        _FULLTEXT_CONTENT_TYPES,
        _candidate_identity_context,
        _capture_auxiliary_fulltext_links,
        _links_have_fulltext,
        _merge_fulltext_links,
        _result_doi,
        _result_has_fulltext,
        _without_published_preprint_links,
    )
    from .identifier_trace import (
        _resolved_identifier_from_strong_trace,
        _resolved_identifier_summary,
    )
    from .doi_values import (
        _DOI_TRAILING_NOISE_RE,
        _REFERENCE_WORK_DOI_RE,
        _declared_doi_points_to_journal_container,
        _doi_authority_attempt_method,
        _doi_authority_observation_from_attempt,
        _doi_is_superseded_by_authority,
        _identifier_repair_candidate_doi,
        _normalize_doi_value,
        _normalized_declared_doi,
        _official_oa_doi_prefixes,
        _reference_work_doi,
        bind_doi_authority_session,
        new_doi_authority_session,
    )
    from .identifier_repair import (
        ProviderDeferredWork,
        _append_identifier_repair_attempt,
        _append_identifier_repair_deferred,
        _cancel_identifier_repair_searches,
        _fallback_evidence_view,
        _identifier_repair_attempt_for_deferred,
        _identifier_repair_fallback_view,
        _identifier_repair_module_via,
        _identifier_repair_record_fallback,
        _identifier_repair_without_unverified_doi,
        _queue_identifier_repair_task,
        _strict_identifier_repair_eligible,
        _validate_identifier_repair_state,
    )
    from .reference_status import (
        INDEX_ERA_MIN,
        METADATA_BORDERLINE_MIN,
        SYNTHETIC_RISK_HIGH_MIN,
        SYNTHETIC_RISK_MEDIUM_MIN,
        _checks_completed,
        _has_author,
        _has_venue,
        _minimum_checks_completed,
        _pre_index_era,
        _reference_status_tag,
        _refine_reference_status_after_admission,
        _synthetic_reference_risk,
    )
    from .identifier_repair_admission import (
        _identifier_repair_candidate_admitted,
        _identifier_repair_doi_authority,
        _identifier_repair_explicit_rejection_reason,
    )
    from .identifier_repair_execution import (
        _continue_identifier_repair,
        _execute_identifier_repair_pubmed,
        _execute_identifier_repair_search,
        _execute_identifier_repair_validation,
        _finish_identifier_repair_state,
        _new_identifier_repair_state,
    )
    from .metadata_alias_merge import (
        _apply_attested_alias_title_profiles,
        _copy_verified_identifiers,
        _effective_enrichment_ref,
        _epmc_title_search_requires_crossref,
        _merge_admitted_title_aliases,
        _resolved_identifier_type,
        _selected_crossref_scoring_message,
    )
    from .metadata_enrichment import (
        _apply_registry_enrichment,
        _attest_repository_record,
        _co_identified,
        _enrich_resolved_metadata,
        _harvest_co_identified_siblings,
    )
    from .recovered_content import (
        _annotate_primary_fulltext_links,
        _issue_attestation_checks,
        _issue_member_result,
        _project_recovered_content,
    )
    from .title_equivalence import (
        _adopt_preferred_metadata_candidate,
        _final_title_overlap,
        _metadata_result_title_equivalent,
        _project_bound_title_aliases,
        _promote_validated_identifier_once,
        _result_title_overlap,
    )
    from .evidence_profile import (
        _bound_declared_coordinate_candidate,
        _reference_evidence_profile,
        _selected_declared_coordinate_proof,
    )
    from .optional_discovery import (
        _apply_optional_result,
        _complete_discovery_after_optional,
        _run_optional_resolvers,
        exhaust_provider_cooldown,
    )
    from .datacite_candidates import (
        _datacite_publisher_linked_pdf_candidate,
        _datacite_validation_candidate,
        _publisher_native_uri_proof_is_valid,
    )
    from .resolver_fallback import (
        _DISCOVERY_FALLBACK_STATE_KEYS,
        _continue_resolver_fallback,
        _try_resolvers_with_fallback,
        _validate_discovery_fallback_state,
    )
    from .resolve_entry import (
        _identifier_fallback_search, _without_ecitmatch_audit, _has_searchable_title,
        resolve, _discover_resolution, _finalize_discovery, _apply_openalex_result,
        _complete_discovery_after_openalex, resume_semantic_scholar_cooldown, main,
    )
    from .resolve_discovery import (
        _resolve_impl,
    )
    from .resolve_finalize import (
        _finalize_resolution, _finish_resolution_after_identifier_repair,
    )
    from .registry_sessions import (
        _tex_strip_braces, _configured_key, prime_doi_authority_session,
        _routing_authority_for_batch, _content_type_hint, _resolver_registry,
        new_openalex_batch_session, bind_openalex_batch_session,
        _declared_doi_batch_items, prime_openalex_batch_session,
        new_semantic_scholar_batch_session, bind_semantic_scholar_batch_session,
        new_pubmed_batch_session, bind_pubmed_batch_session,
        new_pmc_idconv_batch_session, bind_pmc_idconv_batch_session,
        prime_pmc_idconv_batch_session, prime_pubmed_batch_session,
        _load_fallback_order, _crossref_resolver_module, _acl_resolver_module,
        new_scholar_archive_circuit_session, bind_scholar_archive_circuit_session,
        _call_registry_resolver,
    )
except ImportError:  # direct execution
    import importlib
    from resolve import provider_config
    from resolve import sources as _sources
    from resolve import retraction_watch as _rw
    from resolve import result_metadata as _result_metadata
    import perf as _perf
    from resolve.providers.openalex import raw_source_pdf_url as _openalex_raw_source_pdf_url
    from resolve.providers.europepmc import (
        _discovered_doi_metadata_candidate as _europepmc_discovered_doi_metadata_candidate,
    )
    from resolve import providers as resolver_modules
    from resolve.journal_authority import assess_local_journal
    from resolve.bibliographic_adjudication import (
        adjudicate_bibliographic_evidence,
        _declared_doi_other_work,
        _doi_within_one_edit,
        _source_doi_consistent,
        _doi_recovery_bibliography_matches,
        has_unresolved_identity_attempt,
        _resolved_identity_is_locked,
    )
    from resolve import policy as resolver_policy
    from resolve.books import (
        _book_meta,
        _extract_book_title,
        _gb_availability,
        _googlebooks,
        _ol_availability,
        _openlibrary,
        _resolve_book,
    )
    from resolve.decision import (
        _build_resolution_decision,
        _has_published_journal_unit,
        _is_published_preprint_candidate,
        _metadata_identity_not_admitted,
        _prefer_metadata_candidate,
        _promote_validated_identifier,
        _result_has_pdf,
        _withhold_metadata_candidate_identity,
    )
    _http = importlib.import_module("resolve.http")
    from resolve.evidence import publisher_native as _publisher_native
    from resolve.evidence.title_records import (
        normalize_title_aliases,
        resolution_title_alias_context,
        selected_title_aliases,
        title_alias_context_is_admissible,
        validate_title_aliases,
    )
    from resolve.identifiers import (
        _doi_authority,
        _doi_handle_url,
        _doi_handle,
        _doi_registration_agency_url,
        _doi_registration_agency,
        _doi_authority_session,
        DoiAuthoritySession,
        bind_doi_authority_session as _bind_doi_authority_session,
        _epmc_fulltext_meta,
        _europepmc,
        _is_conference_type,
        _pmc_links_from_ids,
        _pubmed_enrich,
        _pubmed_citation_match,
        _pubmed_fetch_metadata,
        _pubmed_search_pmid,
        _xml_text,
        pubmed_exists,
    )
    from resolve.providers._pubmed import coordinates as _pubmed_coordinates
    from resolve.matching.titles import (
        TITLE_MISMATCH_MAX,
        TITLE_WARN_MAX,
        _article_like_resolution_candidate,
        _short_quoted_title_identifier_fallback_match,
        _title_key_contains,
        title_flag,
    )
    from resolve.matching.authors import (
        _genuine_author_conflict,
        requires_same_work_correction_author_gate,
    )
    from resolve.matching.titles import (
        TITLE_MIN_TOKENS,
        _abbreviated_title_tokens,
        _article_title_candidate,
        _same_work_title_match,
        _title_key,
        _title_match_score,
        _titles_exactly_match,
        title_overlap,
    )
    from resolve.matching.authors import (
        _author_names_equivalent,
        _fold_author,
        _first_author_key,
    )
    from resolve.matching.coordinates import _coordinate_value
    from resolve.matching.profiles import (
        ABBREVIATED_TITLE_MAX_TOKENS,
        _article_coordinate_eligible,
        _journal_issue_eligible,
        _abbreviated_title_guard,
        _aggregate_metadata_identity_signals,
        _canonical_link_host,
        _metadata_has_canonical_host,
        _metadata_match_profile,
        _metadata_candidate_rejection_reason,
        is_unique_same_work_correction_candidate,
        is_same_work_correction_shape,
    )

    from resolve.provider_attempts import (
        _CANDIDATE_IDENTIFIER_TYPES,
        _LIBRARY_ONLY_ATTEMPT_FIELDS,
        _PROVIDER_OUTCOMES,
        _append_doi_authority_attempts,
        _append_provider_attempt,
        _attempt_doi,
        _attempt_year,
        _crossref_metadata_search_complete,
        _provider_attempt_view,
        _take_candidate_rejections,
    )
    from resolve.evidence.fulltext_links import (
        _FULLTEXT_CONTENT_TYPES,
        _candidate_identity_context,
        _capture_auxiliary_fulltext_links,
        _links_have_fulltext,
        _merge_fulltext_links,
        _result_doi,
        _result_has_fulltext,
        _without_published_preprint_links,
    )
    from resolve.identifier_trace import (
        _resolved_identifier_from_strong_trace,
        _resolved_identifier_summary,
    )
    from resolve.doi_values import (
        _DOI_TRAILING_NOISE_RE,
        _REFERENCE_WORK_DOI_RE,
        _declared_doi_points_to_journal_container,
        _doi_authority_attempt_method,
        _doi_authority_observation_from_attempt,
        _doi_is_superseded_by_authority,
        _identifier_repair_candidate_doi,
        _normalize_doi_value,
        _normalized_declared_doi,
        _official_oa_doi_prefixes,
        _reference_work_doi,
        bind_doi_authority_session,
        new_doi_authority_session,
    )
    from resolve.identifier_repair import (
        ProviderDeferredWork,
        _append_identifier_repair_attempt,
        _append_identifier_repair_deferred,
        _cancel_identifier_repair_searches,
        _fallback_evidence_view,
        _identifier_repair_attempt_for_deferred,
        _identifier_repair_fallback_view,
        _identifier_repair_module_via,
        _identifier_repair_record_fallback,
        _identifier_repair_without_unverified_doi,
        _queue_identifier_repair_task,
        _strict_identifier_repair_eligible,
        _validate_identifier_repair_state,
    )
    from resolve.reference_status import (
        INDEX_ERA_MIN,
        METADATA_BORDERLINE_MIN,
        SYNTHETIC_RISK_HIGH_MIN,
        SYNTHETIC_RISK_MEDIUM_MIN,
        _checks_completed,
        _has_author,
        _has_venue,
        _minimum_checks_completed,
        _pre_index_era,
        _reference_status_tag,
        _refine_reference_status_after_admission,
        _synthetic_reference_risk,
    )
    from resolve.identifier_repair_admission import (
        _identifier_repair_candidate_admitted,
        _identifier_repair_doi_authority,
        _identifier_repair_explicit_rejection_reason,
    )
    from resolve.identifier_repair_execution import (
        _continue_identifier_repair,
        _execute_identifier_repair_pubmed,
        _execute_identifier_repair_search,
        _execute_identifier_repair_validation,
        _finish_identifier_repair_state,
        _new_identifier_repair_state,
    )
    from resolve.metadata_alias_merge import (
        _apply_attested_alias_title_profiles,
        _copy_verified_identifiers,
        _effective_enrichment_ref,
        _epmc_title_search_requires_crossref,
        _merge_admitted_title_aliases,
        _resolved_identifier_type,
        _selected_crossref_scoring_message,
    )
    from resolve.metadata_enrichment import (
        _apply_registry_enrichment,
        _attest_repository_record,
        _co_identified,
        _enrich_resolved_metadata,
        _harvest_co_identified_siblings,
    )
    from resolve.recovered_content import (
        _annotate_primary_fulltext_links,
        _issue_attestation_checks,
        _issue_member_result,
        _project_recovered_content,
    )
    from resolve.title_equivalence import (
        _adopt_preferred_metadata_candidate,
        _final_title_overlap,
        _metadata_result_title_equivalent,
        _project_bound_title_aliases,
        _promote_validated_identifier_once,
        _result_title_overlap,
    )
    from resolve.evidence_profile import (
        _bound_declared_coordinate_candidate,
        _reference_evidence_profile,
        _selected_declared_coordinate_proof,
    )
    from resolve.optional_discovery import (
        _apply_optional_result,
        _complete_discovery_after_optional,
        _run_optional_resolvers,
        exhaust_provider_cooldown,
    )
    from resolve.datacite_candidates import (
        _datacite_publisher_linked_pdf_candidate,
        _datacite_validation_candidate,
        _publisher_native_uri_proof_is_valid,
    )
    from resolve.resolver_fallback import (
        _DISCOVERY_FALLBACK_STATE_KEYS,
        _continue_resolver_fallback,
        _try_resolvers_with_fallback,
        _validate_discovery_fallback_state,
    )
    from resolve.resolve_entry import (
        _identifier_fallback_search, _without_ecitmatch_audit, _has_searchable_title,
        resolve, _discover_resolution, _finalize_discovery, _apply_openalex_result,
        _complete_discovery_after_openalex, resume_semantic_scholar_cooldown, main,
    )
    from resolve.resolve_discovery import (
        _resolve_impl,
    )
    from resolve.resolve_finalize import (
        _finalize_resolution, _finish_resolution_after_identifier_repair,
    )
    from resolve.registry_sessions import (
        _tex_strip_braces, _configured_key, prime_doi_authority_session,
        _routing_authority_for_batch, _content_type_hint, _resolver_registry,
        new_openalex_batch_session, bind_openalex_batch_session,
        _declared_doi_batch_items, prime_openalex_batch_session,
        new_semantic_scholar_batch_session, bind_semantic_scholar_batch_session,
        new_pubmed_batch_session, bind_pubmed_batch_session,
        new_pmc_idconv_batch_session, bind_pmc_idconv_batch_session,
        prime_pmc_idconv_batch_session, prime_pubmed_batch_session,
        _load_fallback_order, _crossref_resolver_module, _acl_resolver_module,
        new_scholar_archive_circuit_session, bind_scholar_archive_circuit_session,
        _call_registry_resolver,
    )
from .word_lists import word_list
BASE_UA = _http.BASE_UA
TIMEOUT = _http.TIMEOUT
MAX_RETRY_AFTER = _http.MAX_RETRY_AFTER
open_request = _http.open_request
request_headers = _http.request_headers
user_agent_with_mailto = _http.user_agent_with_mailto
configured_user_agent = _http.configured_user_agent
_OPENALEX_API_KEY = os.environ.get("OPENALEX_API_KEY", "").strip() or None
_CORE_API_KEY = os.environ.get("CORE_API_KEY", "").strip() or None
# API-key env names for the recovered Semantic Scholar / Lens resolvers.
# Read lazily via _configured_key() so the keys can be set after import.
ENV_SEMANTIC_SCHOLAR_API_KEY = "SEMANTIC_SCHOLAR_API_KEY"
ENV_LENS_API_KEY = "LENS_API_KEY"


METADATA_VERIFY_MIN = 0.55       # enough combined metadata signal to corroborate a source

# Stop words used only for the arXiv all: fallback query — common title words
# that add noise without signal in keyword searches.
_STOP_TITLE = set(word_list("title_words", "common_words_in_searches"))


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def __getattr__(name: str):
    if name in {"_UA", "_CONTACT_EMAIL"}:
        return getattr(_http, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def set_contact(mailto: str | None):
    _http.set_contact(mailto)


def _refresh_http_test_seam() -> None:
    _http.open_request = open_request


def _shared_host_limiter():
    return _http._shared_host_limiter()


def _get(
    url: str,
    accept: str = "application/json",
    headers_extra: dict[str, str] | None = None,
    *,
    preserve_cooldown_after_429: bool = False,
):
    _refresh_http_test_seam()
    return _http._get(
        url, accept=accept, headers_extra=headers_extra,
        preserve_cooldown_after_429=preserve_cooldown_after_429,
    )


def _get_with_final_url(
    url: str,
    accept: str = "application/json",
    headers_extra: dict[str, str] | None = None,
    *,
    preserve_cooldown_after_429: bool = False,
):
    _refresh_http_test_seam()
    return _http._get_with_final_url(
        url, accept=accept, headers_extra=headers_extra,
        preserve_cooldown_after_429=preserve_cooldown_after_429,
    )


def _get_bytes(
    url: str,
    accept: str = "application/octet-stream",
    headers_extra: dict[str, str] | None = None,
    *,
    preserve_cooldown_after_429: bool = False,
):
    _refresh_http_test_seam()
    return _http._get_bytes(
        url,
        accept=accept,
        headers_extra=headers_extra,
        preserve_cooldown_after_429=preserve_cooldown_after_429,
    )


def _get_bytes_with_final_url(
    url: str,
    accept: str = "application/octet-stream",
    headers_extra: dict[str, str] | None = None,
    *,
    preserve_cooldown_after_429: bool = False,
):
    _refresh_http_test_seam()
    return _http._get_bytes_with_final_url(
        url,
        accept=accept,
        headers_extra=headers_extra,
        preserve_cooldown_after_429=preserve_cooldown_after_429,
    )


def _ncbi_url(base: str, params: dict[str, str]) -> str:
    return _http._ncbi_url(base, params)


def _retry_after_seconds(err) -> float:
    return _http._retry_after_seconds(err)


if __name__ == "__main__":
    main()


# ===========================================================================
# Semantic Scholar + Lens.org resolvers
# ===========================================================================


def _post_json(
    url: str,
    payload: dict,
    *,
    accept: str = "application/json",
    headers_extra: dict[str, str] | None = None,
    preserve_cooldown_after_429: bool = False,
):
    _refresh_http_test_seam()
    return _http._post_json(
        url,
        payload,
        accept=accept,
        headers_extra=headers_extra,
        preserve_cooldown_after_429=preserve_cooldown_after_429,
    )


def prime_semantic_scholar_batch_session(session, refs: list[dict]) -> None:
    """Prime eligible declared DOI enrichments without resolver semantics."""
    from .providers import semantic_scholar

    headers = semantic_scholar._headers(sys.modules[__name__])
    if headers is None:
        return
    items = _declared_doi_batch_items(refs)
    if items:
        with resolver_modules.credential_scope_for_resolver(semantic_scholar):
            session.prime_many(
                items,
                post_fn=lambda url, payload, **kwargs: _post_json(
                    url, payload, preserve_cooldown_after_429=True, **kwargs
                ),
                normalize_doi=_normalize_doi_value,
                headers=headers,
            )


