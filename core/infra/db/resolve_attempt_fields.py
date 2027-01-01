#!/usr/bin/env python3
# core/infra/db/resolve_attempt_fields.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Field, kind and table-name constants for Resolve attempt storage."""

from __future__ import annotations

from typing import Any
from .coordinate_identity_proof_storage import COORDINATE_IDENTITY_PROOF_FIELD


JsonDict = dict[str, Any]

PROVIDER_ATTEMPT_KINDS = {
    "provider_result",
    "identifier_validation",
    "identifier_fallback",
    "enrichment",
}
ATTEMPT_KINDS = PROVIDER_ATTEMPT_KINDS | {
    "pubmed_esummary_failure",
    "resolver_exception",
    "repair_exception",
    "repair_failed",
    "fetch_repair",
}

PROVIDER_TEXT_FIELDS = (
    "abstract",
    "abstract_via",
    "availability_note",
    "book_availability",
    "coordinate_finding",
    "doi",
    "error_reason",
    "error_type",
    "existence_confidence",
    "existence_corroboration",
    "fulltext_exists_refined_by",
    "identity_basis",
    "matched_title",
    "oa_declared_status",
    "oa_status",
    "paper_id",
    "pmcid",
    "pmid",
    "record_id",
    "resolution_basis",
    "retraction_basis",
    "work_type",
)
NULLABLE_PROVIDER_TEXT_FIELDS = {
    "abstract",
    "availability_note",
    "doi",
    "matched_title",
    "paper_id",
    "pmcid",
    "pmid",
    "retraction_basis",
    "work_type",
}
# Which signal flagged a record retracted (provenance). Kept equal to
# core.resolve.retraction_signals.RETRACTION_BASIS; a test pins the parity.
RETRACTION_BASIS_VALUES = ("structured", "title_marker", "retraction_watch")
PROVIDER_BOOLEAN_FIELDS = ("retracted", "retryable")
PROVIDER_COLLECTION_FIELDS = (
    "article_ids",
    "identifiers",
    "matched_authors",
    "matched_title_aliases",
    "oa_license_urls",
    "fulltext_links",
)
PROVIDER_OBJECT_FIELDS = (
    "fulltext_availability",
    "metadata_match",
    "resolved_identifier",
    "trial_registration",
    "identity_search",
    COORDINATE_IDENTITY_PROOF_FIELD,
)
CROSSREF_NATIVE_WORK_PROOF_FIELD = "_crossref_native_work_proof"
CROSSREF_NATIVE_WORK_PROOF_FIELDS = {
    "version", "requested_doi", "request_url", "http_status",
    "response_body", "response_sha256",
}
CROSSREF_NATIVE_ARTICLE_PROOF_FIELDS = CROSSREF_NATIVE_WORK_PROOF_FIELDS | {
    "source_raw_sha256",
}
DATACITE_NATIVE_DOI_PROOF_FIELD = "_datacite_native_doi_proof"
DATACITE_NATIVE_DOI_PROOF_FIELDS = {
    "version", "requested_doi", "request_url", "http_status",
    "response_body", "response_sha256",
}

PROVIDER_FIELDS = {
    "status",
    "via",
    "reason",
    *PROVIDER_TEXT_FIELDS,
    *PROVIDER_BOOLEAN_FIELDS,
    "fulltext_exists",
    "http_status",
    "matched_year",
    *PROVIDER_COLLECTION_FIELDS,
    *PROVIDER_OBJECT_FIELDS,
    CROSSREF_NATIVE_WORK_PROOF_FIELD,
    DATACITE_NATIVE_DOI_PROOF_FIELD,
    COORDINATE_IDENTITY_PROOF_FIELD,
}

METADATA_MINIMAL_FIELDS = {"title_overlap", "matched_year"}
METADATA_MINIMAL_OPTIONAL_FIELDS = {"year_match", "year_mismatch_plausible"}
METADATA_ORDINARY_FIELDS = {
    "score",
    "title_overlap",
    "author_match",
    "cited_first_author",
    "matched_first_author",
    "year_match",
    "matched_year",
    "venue_overlap",
    "matched_venue",
}
METADATA_ORDINAL_FIELDS = {
    "ordinal_conflict",
    "cited_ordinals",
    "matched_ordinals",
}
METADATA_CONFLICT_FIELDS = {
    "author_conflict",
    "year_conflict",
    "venue_conflict",
    "metadata_conflict",
    "hard_conflicts",
}
METADATA_COORDINATE_COMPARISONS_FIELD = "coordinate_comparisons"
PUBLISHER_NATIVE_URI_PROOF_FIELD = "_publisher_native_uri_proof"
GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD = "_crossref_generic_article_locator_certificate"
TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD = "_titleless_native_venue_composition"
REGISTERED_COORDINATE_CERTIFICATE_FIELD = "registered_coordinate_certificate"
REGISTERED_COORDINATE_CERTIFICATE_RULE_VERSION = "crossref-nlm-registered-coordinates/v1"
GENERIC_ARTICLE_LOCATOR_CERTIFICATE_RULE_VERSION = "crossref-generic-locator-role/v1"
GENERIC_ARTICLE_LOCATOR_SEARCH_RULE_VERSION = "crossref-complete-generic-locator-query/v1"
GENERIC_ARTICLE_LOCATOR_REGISTERED_SCOPE_RULE_VERSION = "crossref-nlm-issn-source-scope/v2"
GENERIC_NATIVE_RECORD_FIELDS = {
    "DOI", "type", "title", "subtitle", "author", "published-print",
    "published-online", "published", "issued", "container-title",
    "short-container-title", "volume", "issue", "page", "article-number",
}
GENERIC_CERTIFICATE_FIELDS = {
    "rule_version", "raw_entry_sha256", "source", "native_locator_field",
    "native_locator_value", "native_venue", "native_record_sha256",
    "native_record_snapshot",
}
PUBLISHER_NATIVE_URI_PROOF_FIELDS = {
    "version",
    "selected_doi",
    "source_uri",
    "source_pii",
    "source_entry_sha256",
    "crossref_request_url",
    "crossref_http_status",
    "crossref_response_body",
    "crossref_response_sha256",
    "publisher_request_url",
    "publisher_final_url",
    "publisher_http_status",
    "publisher_response_body",
    "publisher_response_sha256",
}
METADATA_COORDINATE_KINDS = {
    "container", "volume", "issue", "article_page_range", "chapter_page_range",
    "elocator", "article_number", "article_locator",
}
METADATA_COORDINATE_STATUSES = {"match", "mismatch", "inconclusive"}

FULLTEXT_LINK_FIELDS = {
    "url",
    "availability",
    "content_type",
    "content_version",
    "identity_context",
    "intended_application",
    "site",
    "status",
}
FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS = (
    "availability",
    "content_type",
    "content_version",
    "intended_application",
    "site",
    "status",
)
IDENTITY_CONTEXT_FIELDS = {
    "title",
    "authors",
    "year",
    "identifiers",
    "provider",
    "provider_record_id",
    "first_author",
    "source_confidence",
    "canonical_host",
    "canonical_url",
    "landing_page_url",
    "expected_document_title",
    "official",
    "official_document_relation",
}

FETCH_REPAIR_FIELDS = {
    "status",
    "via",
    "method",
    "reason",
    "pdf_url",
    "content_version",
    "corroborate_signal",
    "corroborate_score",
    "direct_attempts",
    "execution_attempts",
}
DIRECT_ATTEMPT_FIELDS = {"method", "source_ref", "outcome", "reason"}
EXECUTION_ATTEMPT_FIELDS = {
    "method",
    "url",
    "final_url",
    "kind",
    "outcome",
    "reason",
    "status",
    "content_type",
}

ATTEMPT_TABLES = (
    "resolve_attempt_states",
    "resolve_attempts",
    "resolve_attempt_provider_details",
    "resolve_attempt_identifier_values",
    "resolve_attempt_matched_authors",
    "resolve_attempt_matched_title_aliases",
    "resolve_attempt_oa_license_urls",
    "resolve_attempt_fulltext_availability",
    "resolve_attempt_resolved_identifiers",
    "resolve_attempt_trial_registrations",
    "resolve_attempt_identity_searches",
    "resolve_attempt_metadata_matches",
    "resolve_attempt_metadata_coordinate_comparisons",
    "resolve_attempt_metadata_hard_conflicts",
    "resolve_attempt_metadata_ordinals",
    "resolve_attempt_fulltext_links",
    "resolve_attempt_link_contexts",
    "resolve_attempt_link_context_authors",
    "resolve_attempt_link_context_identifiers",
    "resolve_attempt_exceptions",
    "resolve_attempt_fetch_repairs",
    "resolve_attempt_fetch_repair_direct",
    "resolve_attempt_fetch_repair_execution",
)
