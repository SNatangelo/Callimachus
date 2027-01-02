#!/usr/bin/env python3
# core/infra/db/resolve_attempt_ddl.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DDL text and triggers for the Resolve attempt tables."""

from __future__ import annotations

from .resolve_attempt_fields import (
    ATTEMPT_KINDS,
    ATTEMPT_TABLES,
    FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS,
    PROVIDER_TEXT_FIELDS,
    RETRACTION_BASIS_VALUES,
)


def _present_columns(names: tuple[str, ...]) -> str:
    return ",\n  ".join(
        f"{name} TEXT, {name}_present INTEGER NOT NULL CHECK({name}_present IN (0,1))"
        for name in names
    )


def _presence_checks(names: tuple[str, ...]) -> str:
    return ",\n  ".join(
        f"CHECK({name}_present=1 OR {name} IS NULL)" for name in names
    )


_PROVIDER_TEXT_DDL = _present_columns(PROVIDER_TEXT_FIELDS)
_LINK_TEXT_DDL = _present_columns(FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS)
_PROVIDER_TEXT_CHECKS = _presence_checks(PROVIDER_TEXT_FIELDS)
_LINK_TEXT_CHECKS = _presence_checks(FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS)
_RETRACTION_BASIS_VALUES = ",".join(repr(value) for value in RETRACTION_BASIS_VALUES)

ATTEMPT_DDL = f"""
CREATE TABLE IF NOT EXISTS resolve_attempt_states (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  state TEXT NOT NULL CHECK(state IN ('produced','attempts_not_produced')),
  attempt_count INTEGER NOT NULL CHECK(typeof(attempt_count)='integer' AND attempt_count>=0),
  CHECK(state='produced' OR attempt_count=0)
);

CREATE TABLE IF NOT EXISTS resolve_attempts (
  ref_id TEXT NOT NULL REFERENCES resolve_attempt_states(ref_id) ON DELETE CASCADE,
  attempt_order INTEGER NOT NULL CHECK(typeof(attempt_order)='integer' AND attempt_order>=0),
  attempt_kind TEXT NOT NULL CHECK(attempt_kind IN ({','.join(repr(kind) for kind in sorted(ATTEMPT_KINDS))})),
  status TEXT,
  status_present INTEGER NOT NULL CHECK(status_present IN (0,1)),
  via TEXT NOT NULL CHECK(typeof(via)='text' AND length(trim(via))>0 AND instr(via,char(0))=0),
  reason TEXT,
  reason_present INTEGER NOT NULL CHECK(reason_present IN (0,1)),
  identifier_type TEXT,
  identifier_value TEXT,
  provider_via TEXT,
  provider_via_present INTEGER NOT NULL CHECK(provider_via_present IN (0,1)),
  PRIMARY KEY(ref_id,attempt_order),
  CHECK((status_present=0 AND status IS NULL) OR
        (status_present=1 AND typeof(status)='text' AND length(trim(status))>0 AND instr(status,char(0))=0)),
  CHECK(reason_present=1 OR reason IS NULL),
  CHECK(provider_via_present=1 OR provider_via IS NULL),
  CHECK((attempt_kind='pubmed_esummary_failure' AND status_present=0) OR
        (attempt_kind!='pubmed_esummary_failure' AND status_present=1)),
  CHECK((attempt_kind='identifier_validation' AND identifier_type='doi' AND
         typeof(identifier_value)='text' AND length(trim(identifier_value))>0) OR
        (attempt_kind!='identifier_validation' AND identifier_type IS NULL AND identifier_value IS NULL)),
  CHECK((attempt_kind='identifier_fallback' AND provider_via_present=1) OR
        (attempt_kind!='identifier_fallback' AND provider_via_present=0 AND provider_via IS NULL))
);

CREATE TABLE IF NOT EXISTS resolve_attempt_provider_details (
  ref_id TEXT NOT NULL,
  attempt_order INTEGER NOT NULL,
  {_PROVIDER_TEXT_DDL},
  retracted INTEGER,
  retracted_present INTEGER NOT NULL CHECK(retracted_present IN (0,1)),
  retryable INTEGER,
  retryable_present INTEGER NOT NULL CHECK(retryable_present IN (0,1)),
  http_status INTEGER,
  http_status_present INTEGER NOT NULL CHECK(http_status_present IN (0,1)),
  fulltext_exists_kind TEXT NOT NULL CHECK(fulltext_exists_kind IN ('absent','boolean','text')),
  fulltext_exists_boolean INTEGER CHECK(fulltext_exists_boolean IN (0,1)),
  fulltext_exists_text TEXT,
  matched_year_kind TEXT NOT NULL CHECK(matched_year_kind IN ('absent','null','integer','text')),
  matched_year_integer INTEGER,
  matched_year_text TEXT,
  article_ids_present INTEGER NOT NULL CHECK(article_ids_present IN (0,1)),
  article_ids_count INTEGER NOT NULL CHECK(article_ids_count>=0),
  identifiers_present INTEGER NOT NULL CHECK(identifiers_present IN (0,1)),
  identifiers_count INTEGER NOT NULL CHECK(identifiers_count>=0),
  matched_authors_present INTEGER NOT NULL CHECK(matched_authors_present IN (0,1)),
  matched_authors_count INTEGER NOT NULL CHECK(matched_authors_count>=0),
  matched_title_aliases_present INTEGER NOT NULL CHECK(matched_title_aliases_present IN (0,1)),
  matched_title_aliases_count INTEGER NOT NULL CHECK(matched_title_aliases_count>=0),
  oa_license_urls_present INTEGER NOT NULL CHECK(oa_license_urls_present IN (0,1)),
  oa_license_urls_count INTEGER NOT NULL CHECK(oa_license_urls_count>=0),
  fulltext_links_present INTEGER NOT NULL CHECK(fulltext_links_present IN (0,1)),
  fulltext_links_count INTEGER NOT NULL CHECK(fulltext_links_count>=0),
  fulltext_availability_present INTEGER NOT NULL CHECK(fulltext_availability_present IN (0,1)),
  metadata_match_present INTEGER NOT NULL CHECK(metadata_match_present IN (0,1)),
  resolved_identifier_present INTEGER NOT NULL CHECK(resolved_identifier_present IN (0,1)),
  trial_registration_present INTEGER NOT NULL CHECK(trial_registration_present IN (0,1)),
  identity_search_present INTEGER NOT NULL CHECK(identity_search_present IN (0,1)),
  coordinate_identity_proof_present INTEGER NOT NULL CHECK(coordinate_identity_proof_present IN (0,1)),
  crossref_native_work_proof_json TEXT,
  crossref_native_work_proof_present INTEGER NOT NULL CHECK(crossref_native_work_proof_present IN (0,1)),
  datacite_native_doi_proof_json TEXT,
  datacite_native_doi_proof_present INTEGER NOT NULL CHECK(datacite_native_doi_proof_present IN (0,1)),
  PRIMARY KEY(ref_id,attempt_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempts(ref_id,attempt_order) ON DELETE CASCADE,
  {_PROVIDER_TEXT_CHECKS},
  CHECK((retracted_present=0 AND retracted IS NULL) OR (retracted_present=1 AND retracted IN (0,1))),
  CHECK(retraction_basis IS NULL OR (retraction_basis IN ({_RETRACTION_BASIS_VALUES}) AND
        retracted_present=1 AND retracted=1)),
  CHECK((retryable_present=0 AND retryable IS NULL) OR (retryable_present=1 AND retryable IN (0,1))),
  CHECK((http_status_present=0 AND http_status IS NULL) OR
        (http_status_present=1 AND typeof(http_status)='integer')),
  CHECK((fulltext_exists_kind='absent' AND fulltext_exists_boolean IS NULL AND fulltext_exists_text IS NULL) OR
        (fulltext_exists_kind='boolean' AND fulltext_exists_boolean IN (0,1) AND fulltext_exists_text IS NULL) OR
        (fulltext_exists_kind='text' AND fulltext_exists_boolean IS NULL AND fulltext_exists_text='unknown')),
  CHECK((matched_year_kind IN ('absent','null') AND matched_year_integer IS NULL AND matched_year_text IS NULL) OR
        (matched_year_kind='integer' AND typeof(matched_year_integer)='integer' AND matched_year_text IS NULL) OR
        (matched_year_kind='text' AND matched_year_integer IS NULL AND typeof(matched_year_text)='text')),
  CHECK(article_ids_present=1 OR article_ids_count=0),
  CHECK(identifiers_present=1 OR identifiers_count=0),
  CHECK(matched_authors_present=1 OR matched_authors_count=0),
  CHECK(matched_title_aliases_present=1 OR matched_title_aliases_count=0),
  CHECK(oa_license_urls_present=1 OR oa_license_urls_count=0),
  CHECK(fulltext_links_present=1 OR fulltext_links_count=0),
  CHECK((crossref_native_work_proof_present=0 AND crossref_native_work_proof_json IS NULL) OR
        (crossref_native_work_proof_present=1 AND typeof(crossref_native_work_proof_json)='text')),
  CHECK((datacite_native_doi_proof_present=0 AND datacite_native_doi_proof_json IS NULL) OR
        (datacite_native_doi_proof_present=1 AND typeof(datacite_native_doi_proof_json)='text'))
);

CREATE TABLE IF NOT EXISTS resolve_attempt_identifier_values (
  ref_id TEXT NOT NULL,
  attempt_order INTEGER NOT NULL,
  identifier_family TEXT NOT NULL CHECK(identifier_family IN ('article_ids','identifiers')),
  identifier_order INTEGER NOT NULL CHECK(typeof(identifier_order)='integer' AND identifier_order>=0),
  identifier_type TEXT NOT NULL CHECK(length(trim(identifier_type))>0),
  identifier_value TEXT NOT NULL CHECK(length(trim(identifier_value))>0),
  PRIMARY KEY(ref_id,attempt_order,identifier_family,identifier_order),
  UNIQUE(ref_id,attempt_order,identifier_family,identifier_type),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_matched_authors (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  author_order INTEGER NOT NULL CHECK(typeof(author_order)='integer' AND author_order>=0),
  author TEXT NOT NULL CHECK(length(trim(author))>0),
  PRIMARY KEY(ref_id,attempt_order,author_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_matched_title_aliases (
  ref_id TEXT NOT NULL,
  attempt_order INTEGER NOT NULL,
  alias_order INTEGER NOT NULL CHECK(typeof(alias_order)='integer' AND alias_order>=0),
  title TEXT NOT NULL CHECK(typeof(title)='text' AND length(trim(title))>0 AND instr(title,char(0))=0),
  provider TEXT NOT NULL CHECK(typeof(provider)='text' AND length(trim(provider))>0 AND instr(provider,char(0))=0),
  provider_record_id TEXT NOT NULL CHECK(typeof(provider_record_id)='text' AND length(trim(provider_record_id))>0 AND instr(provider_record_id,char(0))=0),
  identifier_scheme TEXT NOT NULL CHECK(typeof(identifier_scheme)='text' AND length(trim(identifier_scheme))>0 AND instr(identifier_scheme,char(0))=0),
  identifier_value TEXT NOT NULL CHECK(typeof(identifier_value)='text' AND length(trim(identifier_value))>0 AND instr(identifier_value,char(0))=0),
  source_field TEXT NOT NULL CHECK(typeof(source_field)='text' AND length(trim(source_field))>0 AND instr(source_field,char(0))=0),
  PRIMARY KEY(ref_id,attempt_order,alias_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_oa_license_urls (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  license_order INTEGER NOT NULL CHECK(typeof(license_order)='integer' AND license_order>=0),
  license_url TEXT NOT NULL CHECK(length(trim(license_url))>0),
  PRIMARY KEY(ref_id,attempt_order,license_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_fulltext_availability (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  status TEXT NOT NULL CHECK(length(trim(status))>0),
  scope TEXT NOT NULL CHECK(length(trim(scope))>0),
  observed_by TEXT NOT NULL CHECK(length(trim(observed_by))>0),
  reason TEXT, reason_present INTEGER NOT NULL CHECK(reason_present IN (0,1)),
  PRIMARY KEY(ref_id,attempt_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE,
  CHECK(reason_present=1 OR reason IS NULL)
);
CREATE TABLE IF NOT EXISTS resolve_attempt_identity_searches (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  resolver TEXT NOT NULL, query_contract TEXT NOT NULL,
  completion TEXT NOT NULL CHECK(completion IN ('complete','incomplete')),
  outcome TEXT NOT NULL CHECK(outcome IN ('no_compatible_identity','candidate_incompatible','compatible_identity','inconclusive')),
  PRIMARY KEY(ref_id,attempt_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_resolved_identifiers (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  identifier_type TEXT NOT NULL CHECK(length(trim(identifier_type))>0),
  identifier_value TEXT NOT NULL CHECK(length(trim(identifier_value))>0),
  validated_via TEXT NOT NULL CHECK(length(trim(validated_via))>0),
  PRIMARY KEY(ref_id,attempt_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_trial_registrations (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  registry TEXT NOT NULL CHECK(length(trim(registry))>0),
  registration_id TEXT NOT NULL CHECK(length(trim(registration_id))>0),
  status TEXT,
  url TEXT,
  PRIMARY KEY(ref_id,attempt_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_metadata_matches (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  metadata_kind TEXT NOT NULL CHECK(metadata_kind IN ('minimal','ordinary')),
  publisher_native_uri_proof_json TEXT,
  registered_coordinate_certificate_json TEXT,
  generic_article_locator_certificate_json TEXT,
  titleless_native_venue_composition_json TEXT,
  score REAL, score_present INTEGER NOT NULL CHECK(score_present IN (0,1)),
  title_overlap REAL, title_overlap_present INTEGER NOT NULL CHECK(title_overlap_present IN (0,1)),
  author_match INTEGER, author_match_present INTEGER NOT NULL CHECK(author_match_present IN (0,1)),
  cited_first_author TEXT, cited_first_author_present INTEGER NOT NULL CHECK(cited_first_author_present IN (0,1)),
  matched_first_author TEXT, matched_first_author_present INTEGER NOT NULL CHECK(matched_first_author_present IN (0,1)),
  year_match INTEGER, year_match_present INTEGER NOT NULL CHECK(year_match_present IN (0,1)),
  matched_year INTEGER, matched_year_present INTEGER NOT NULL CHECK(matched_year_present IN (0,1)),
  venue_overlap REAL, venue_overlap_present INTEGER NOT NULL CHECK(venue_overlap_present IN (0,1)),
  matched_venue TEXT, matched_venue_present INTEGER NOT NULL CHECK(matched_venue_present IN (0,1)),
  year_mismatch_plausible INTEGER, year_mismatch_plausible_present INTEGER NOT NULL CHECK(year_mismatch_plausible_present IN (0,1)),
  ordinal_conflict INTEGER, ordinal_conflict_present INTEGER NOT NULL CHECK(ordinal_conflict_present IN (0,1)),
  author_conflict INTEGER, author_conflict_present INTEGER NOT NULL CHECK(author_conflict_present IN (0,1)),
  year_conflict INTEGER, year_conflict_present INTEGER NOT NULL CHECK(year_conflict_present IN (0,1)),
  venue_conflict INTEGER, venue_conflict_present INTEGER NOT NULL CHECK(venue_conflict_present IN (0,1)),
  metadata_conflict INTEGER, metadata_conflict_present INTEGER NOT NULL CHECK(metadata_conflict_present IN (0,1)),
  cited_ordinals_present INTEGER NOT NULL CHECK(cited_ordinals_present IN (0,1)),
  cited_ordinals_count INTEGER NOT NULL CHECK(cited_ordinals_count>=0),
  matched_ordinals_present INTEGER NOT NULL CHECK(matched_ordinals_present IN (0,1)),
  matched_ordinals_count INTEGER NOT NULL CHECK(matched_ordinals_count>=0),
  hard_conflicts_present INTEGER NOT NULL CHECK(hard_conflicts_present IN (0,1)),
  hard_conflicts_count INTEGER NOT NULL CHECK(hard_conflicts_count>=0),
  coordinate_comparisons_present INTEGER NOT NULL CHECK(coordinate_comparisons_present IN (0,1)),
  coordinate_comparisons_count INTEGER NOT NULL CHECK(coordinate_comparisons_count>=0),
  PRIMARY KEY(ref_id,attempt_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE,
  CHECK((coordinate_comparisons_present=0 AND coordinate_comparisons_count=0) OR
        (coordinate_comparisons_present=1 AND coordinate_comparisons_count>0))
);

CREATE TABLE IF NOT EXISTS resolve_attempt_metadata_coordinate_comparisons (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  comparison_order INTEGER NOT NULL CHECK(typeof(comparison_order)='integer' AND comparison_order>=0),
  coordinate_kind TEXT NOT NULL CHECK(coordinate_kind IN ('container','volume','issue','article_page_range','chapter_page_range','elocator','article_number','article_locator')),
  cited_value TEXT NOT NULL CHECK(length(trim(cited_value))>0),
  matched_value TEXT,
  status TEXT NOT NULL CHECK(status IN ('match','mismatch','inconclusive')),
  PRIMARY KEY(ref_id,attempt_order,comparison_order),
  UNIQUE(ref_id,attempt_order,coordinate_kind),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_metadata_matches(ref_id,attempt_order) ON DELETE CASCADE,
  CHECK((status='inconclusive' AND (matched_value IS NULL OR length(trim(matched_value))>0)) OR
        (status IN ('match','mismatch') AND matched_value IS NOT NULL AND length(trim(matched_value))>0))
);

CREATE TABLE IF NOT EXISTS resolve_attempt_metadata_hard_conflicts (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  conflict_order INTEGER NOT NULL CHECK(typeof(conflict_order)='integer' AND conflict_order>=0),
  conflict TEXT NOT NULL CHECK(conflict IN ('author','year','venue')),
  PRIMARY KEY(ref_id,attempt_order,conflict_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_metadata_matches(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_metadata_ordinals (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  ordinal_kind TEXT NOT NULL CHECK(ordinal_kind IN ('cited','matched')),
  ordinal_order INTEGER NOT NULL CHECK(typeof(ordinal_order)='integer' AND ordinal_order>=0),
  ordinal_value INTEGER NOT NULL CHECK(typeof(ordinal_value)='integer'),
  PRIMARY KEY(ref_id,attempt_order,ordinal_kind,ordinal_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_metadata_matches(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_fulltext_links (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  link_order INTEGER NOT NULL CHECK(typeof(link_order)='integer' AND link_order>=0),
  url TEXT NOT NULL CHECK(length(trim(url))>0),
  {_LINK_TEXT_DDL},
  identity_context_present INTEGER NOT NULL CHECK(identity_context_present IN (0,1)),
  PRIMARY KEY(ref_id,attempt_order,link_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE,
  {_LINK_TEXT_CHECKS}
);

CREATE TABLE IF NOT EXISTS resolve_attempt_link_contexts (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL, link_order INTEGER NOT NULL,
  title TEXT, title_present INTEGER NOT NULL CHECK(title_present IN (0,1)),
  year_kind TEXT NOT NULL CHECK(year_kind IN ('absent','null','integer','text')),
  year_integer INTEGER, year_text TEXT,
  provider TEXT, provider_present INTEGER NOT NULL CHECK(provider_present IN (0,1)),
 provider_record_id TEXT, provider_record_id_present INTEGER NOT NULL CHECK(provider_record_id_present IN (0,1)),
 first_author TEXT, first_author_present INTEGER NOT NULL CHECK(first_author_present IN (0,1)),
  source_confidence_kind TEXT NOT NULL CHECK(source_confidence_kind IN ('absent','null','integer','real')),
  source_confidence_integer INTEGER, source_confidence_real REAL,
 canonical_host INTEGER, canonical_host_present INTEGER NOT NULL CHECK(canonical_host_present IN (0,1)),
 canonical_url TEXT, canonical_url_present INTEGER NOT NULL CHECK(canonical_url_present IN (0,1)),
 landing_page_url TEXT, landing_page_url_present INTEGER NOT NULL CHECK(landing_page_url_present IN (0,1)),
 expected_document_title TEXT, expected_document_title_present INTEGER NOT NULL CHECK(expected_document_title_present IN (0,1)),
 official INTEGER, official_present INTEGER NOT NULL CHECK(official_present IN (0,1)),
 official_document_relation TEXT, official_document_relation_present INTEGER NOT NULL CHECK(official_document_relation_present IN (0,1)),
  authors_present INTEGER NOT NULL CHECK(authors_present IN (0,1)),
  authors_count INTEGER NOT NULL CHECK(authors_count>=0),
  identifiers_present INTEGER NOT NULL CHECK(identifiers_present IN (0,1)),
  identifiers_count INTEGER NOT NULL CHECK(identifiers_count>=0),
  PRIMARY KEY(ref_id,attempt_order,link_order),
  FOREIGN KEY(ref_id,attempt_order,link_order) REFERENCES resolve_attempt_fulltext_links(ref_id,attempt_order,link_order) ON DELETE CASCADE,
  CHECK(title_present=1 OR title IS NULL),
  CHECK(provider_present=1 OR provider IS NULL),
 CHECK(provider_record_id_present=1 OR provider_record_id IS NULL),
 CHECK(first_author_present=1 OR first_author IS NULL),
  CHECK((year_kind IN ('absent','null') AND year_integer IS NULL AND year_text IS NULL) OR
        (year_kind='integer' AND typeof(year_integer)='integer' AND year_text IS NULL) OR
        (year_kind='text' AND year_integer IS NULL AND typeof(year_text)='text')),
  CHECK((source_confidence_kind IN ('absent','null') AND source_confidence_integer IS NULL AND source_confidence_real IS NULL) OR
        (source_confidence_kind='integer' AND typeof(source_confidence_integer)='integer' AND source_confidence_real IS NULL) OR
        (source_confidence_kind='real' AND source_confidence_integer IS NULL AND typeof(source_confidence_real)='real')),
 CHECK((canonical_host_present=0 AND canonical_host IS NULL) OR
        (canonical_host_present=1 AND canonical_host IN (0,1))),
 CHECK(canonical_url_present=1 OR canonical_url IS NULL),
 CHECK(landing_page_url_present=1 OR landing_page_url IS NULL),
 CHECK(expected_document_title_present=1 OR expected_document_title IS NULL),
 CHECK((official_present=0 AND official IS NULL) OR (official_present=1 AND official IN (0,1))),
 CHECK(official_document_relation_present=1 OR official_document_relation IS NULL),
 CHECK(authors_present=1 OR authors_count=0),
  CHECK(identifiers_present=1 OR identifiers_count=0)
);

CREATE TABLE IF NOT EXISTS resolve_attempt_link_context_authors (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL, link_order INTEGER NOT NULL,
  author_order INTEGER NOT NULL CHECK(typeof(author_order)='integer' AND author_order>=0),
  author TEXT NOT NULL CHECK(length(trim(author))>0),
  PRIMARY KEY(ref_id,attempt_order,link_order,author_order),
  FOREIGN KEY(ref_id,attempt_order,link_order) REFERENCES resolve_attempt_link_contexts(ref_id,attempt_order,link_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_link_context_identifiers (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL, link_order INTEGER NOT NULL,
  identifier_order INTEGER NOT NULL CHECK(typeof(identifier_order)='integer' AND identifier_order>=0),
  identifier_type TEXT NOT NULL CHECK(length(trim(identifier_type))>0),
  identifier_value TEXT NOT NULL CHECK(length(trim(identifier_value))>0),
  PRIMARY KEY(ref_id,attempt_order,link_order,identifier_order),
  UNIQUE(ref_id,attempt_order,link_order,identifier_type),
  FOREIGN KEY(ref_id,attempt_order,link_order) REFERENCES resolve_attempt_link_contexts(ref_id,attempt_order,link_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_exceptions (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  exception_type TEXT NOT NULL,
  message TEXT NOT NULL,
  traceback TEXT NOT NULL,
  PRIMARY KEY(ref_id,attempt_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempts(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_fetch_repairs (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  method TEXT, pdf_url TEXT, content_version TEXT, corroborate_signal TEXT,
  corroborate_score_kind TEXT NOT NULL CHECK(corroborate_score_kind IN ('null','integer','real')),
  corroborate_score_integer INTEGER,
  corroborate_score_real REAL,
  direct_attempt_count INTEGER NOT NULL CHECK(direct_attempt_count>=0),
  execution_attempt_count INTEGER NOT NULL CHECK(execution_attempt_count>=0),
  PRIMARY KEY(ref_id,attempt_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempts(ref_id,attempt_order) ON DELETE CASCADE,
  CHECK((corroborate_score_kind='null' AND corroborate_score_integer IS NULL AND corroborate_score_real IS NULL) OR
        (corroborate_score_kind='integer' AND typeof(corroborate_score_integer)='integer' AND corroborate_score_real IS NULL) OR
        (corroborate_score_kind='real' AND corroborate_score_integer IS NULL AND typeof(corroborate_score_real)='real'))
);

CREATE TABLE IF NOT EXISTS resolve_attempt_fetch_repair_direct (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  direct_order INTEGER NOT NULL CHECK(typeof(direct_order)='integer' AND direct_order>=0),
  method TEXT NOT NULL CHECK(length(trim(method))>0),
  source_ref TEXT,
  outcome TEXT NOT NULL CHECK(length(trim(outcome))>0),
  reason TEXT,
  PRIMARY KEY(ref_id,attempt_order,direct_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_fetch_repairs(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolve_attempt_fetch_repair_execution (
  ref_id TEXT NOT NULL, attempt_order INTEGER NOT NULL,
  execution_order INTEGER NOT NULL CHECK(typeof(execution_order)='integer' AND execution_order>=0),
  method TEXT, url TEXT, final_url TEXT, kind TEXT, outcome TEXT, reason TEXT,
  status INTEGER, content_type TEXT,
  PRIMARY KEY(ref_id,attempt_order,execution_order),
  FOREIGN KEY(ref_id,attempt_order) REFERENCES resolve_attempt_fetch_repairs(ref_id,attempt_order) ON DELETE CASCADE
);

CREATE TRIGGER IF NOT EXISTS resolve_attempt_state_no_update
BEFORE UPDATE ON resolve_attempt_states BEGIN SELECT RAISE(ABORT,'resolve attempts are replace-only'); END;
CREATE TRIGGER IF NOT EXISTS resolve_attempt_insert_guard
BEFORE INSERT ON resolve_attempts
WHEN NOT EXISTS (
  SELECT 1 FROM resolve_attempt_states
  WHERE ref_id=NEW.ref_id AND state='produced' AND NEW.attempt_order<attempt_count
)
BEGIN SELECT RAISE(ABORT,'resolve attempt storage is inconsistent'); END;
CREATE TRIGGER IF NOT EXISTS resolve_attempt_provider_insert_guard
BEFORE INSERT ON resolve_attempt_provider_details
WHEN NOT EXISTS (
  SELECT 1 FROM resolve_attempts
  WHERE ref_id=NEW.ref_id AND attempt_order=NEW.attempt_order
    AND attempt_kind IN ('provider_result','identifier_validation','identifier_fallback','enrichment')
)
BEGIN SELECT RAISE(ABORT,'resolve attempt provider kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS resolve_attempt_exception_insert_guard
BEFORE INSERT ON resolve_attempt_exceptions
WHEN NOT EXISTS (
  SELECT 1 FROM resolve_attempts
  WHERE ref_id=NEW.ref_id AND attempt_order=NEW.attempt_order
    AND attempt_kind IN ('resolver_exception','repair_exception')
)
BEGIN SELECT RAISE(ABORT,'resolve attempt exception kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS resolve_attempt_fetch_repair_insert_guard
BEFORE INSERT ON resolve_attempt_fetch_repairs
WHEN NOT EXISTS (
  SELECT 1 FROM resolve_attempts
  WHERE ref_id=NEW.ref_id AND attempt_order=NEW.attempt_order
    AND attempt_kind='fetch_repair'
)
BEGIN SELECT RAISE(ABORT,'resolve attempt fetch-repair kind mismatch'); END;
"""

for _table in ATTEMPT_TABLES[1:]:
    ATTEMPT_DDL += (
        f"CREATE TRIGGER IF NOT EXISTS {_table}_no_update BEFORE UPDATE ON {_table} "
        "BEGIN SELECT RAISE(ABORT,'resolve attempts are replace-only'); END;\n"
    )

ATTEMPT_TRIGGERS = (
    "resolve_attempt_state_no_update",
    "resolve_attempt_insert_guard",
    "resolve_attempt_provider_insert_guard",
    "resolve_attempt_exception_insert_guard",
    "resolve_attempt_fetch_repair_insert_guard",
    *(f"{table}_no_update" for table in ATTEMPT_TABLES[1:]),
)
