#!/usr/bin/env python3
# core/infra/db/schema_sql_resolve.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DDL for Resolve result, trace, fulltext and evidence tables."""

from __future__ import annotations


SCHEMA_SQL_RESOLVE = """CREATE TABLE IF NOT EXISTS resolve_results (
  ref_id TEXT PRIMARY KEY REFERENCES operational_references(ref_id) ON DELETE CASCADE,
  status TEXT NOT NULL,
  via TEXT,
  matched_title TEXT,
  abstract TEXT,
  abstract_via TEXT,
  retracted INTEGER NOT NULL DEFAULT 0,
  fulltext_exists TEXT NOT NULL DEFAULT 'null' CHECK (fulltext_exists IN ('true','false','unknown','null')),
  oa_status TEXT,
  work_type TEXT,
  resolution_basis TEXT,
  existence_confidence TEXT,
  reason TEXT,
  reference_status_tag TEXT,
  fabrication_risk TEXT,
  resolved_identifier_type TEXT,
  resolved_identifier_value TEXT,
  resolved_identifier_validated_via TEXT,
  coordinate_identity_proof_present INTEGER NOT NULL DEFAULT 0 CHECK(coordinate_identity_proof_present IN (0,1)),
  title_discrepancy_present INTEGER NOT NULL DEFAULT 0 CHECK(typeof(title_discrepancy_present)='integer' AND title_discrepancy_present IN (0,1)),
  updated_at TEXT NOT NULL,
  tag_reason TEXT,
  -- A Library-reused resolution keeps the provider check time of the run that
  -- produced it; the marker and that instant are stored together or not at all.
  library_reused INTEGER NOT NULL DEFAULT 0 CHECK(typeof(library_reused)='integer' AND library_reused IN (0,1)),
  library_checked_at TEXT,
  CHECK (
    (library_reused = 0 AND library_checked_at IS NULL)
    OR (library_reused = 1 AND library_checked_at IS NOT NULL AND length(trim(library_checked_at)) > 0)
  ),
  CHECK (
    (
      resolved_identifier_type IS NULL
      AND resolved_identifier_value IS NULL
      AND resolved_identifier_validated_via IS NULL
    )
    OR (
      resolved_identifier_type IS NOT NULL
      AND resolved_identifier_value IS NOT NULL
      AND length(trim(resolved_identifier_type)) > 0
      AND length(trim(resolved_identifier_value)) > 0
      AND (resolved_identifier_validated_via IS NULL OR length(trim(resolved_identifier_validated_via)) > 0)
    )
  )
);

-- The resolver's own output that the report, Fetch and the Library read back:
-- the title check, existence corroboration, a recovered one-edit identifier,
-- the declared open-access state and the selected record's metadata.  The
-- store refuses a payload key it does not keep, so none of these is dropped.
CREATE TABLE IF NOT EXISTS resolve_result_fields (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  title_overlap REAL CHECK(title_overlap IS NULL OR (typeof(title_overlap)='real' AND title_overlap>=0 AND title_overlap<=1)),
  title_flag TEXT CHECK(title_flag IS NULL OR title_flag IN ('warn','mismatch')),
  existence_corroboration TEXT CHECK(existence_corroboration IS NULL OR existence_corroboration IN ('corroborated','searched_not_found','none')),
  identifier_error_recovered INTEGER CHECK(identifier_error_recovered IS NULL OR (typeof(identifier_error_recovered)='integer' AND identifier_error_recovered IN (0,1))),
  oa_declared_status TEXT,
  book_availability TEXT,
  availability_note TEXT,
  fulltext_exists_refined_by TEXT,
  title_guard TEXT,
  identifier_check_json TEXT CHECK(identifier_check_json IS NULL OR (json_valid(identifier_check_json) AND json_type(identifier_check_json)='object')),
  identifiers_json TEXT CHECK(identifiers_json IS NULL OR (json_valid(identifiers_json) AND json_type(identifiers_json)='object')),
  oa_license_urls_json TEXT CHECK(oa_license_urls_json IS NULL OR (json_valid(oa_license_urls_json) AND json_type(oa_license_urls_json)='array')),
  matched_authors_json TEXT CHECK(matched_authors_json IS NULL OR (json_valid(matched_authors_json) AND json_type(matched_authors_json)='array')),
  matched_author_records_json TEXT CHECK(matched_author_records_json IS NULL OR (json_valid(matched_author_records_json) AND json_type(matched_author_records_json)='array')),
  matched_metadata_json TEXT CHECK(matched_metadata_json IS NULL OR (json_valid(matched_metadata_json) AND json_type(matched_metadata_json)='object'))
);

-- Alternate provider titles are ordered source facts bound to one selected
-- result identifier.  Provider-native identifiers are stored separately so
-- readers can replay that binding without trusting the alias row itself.
CREATE TABLE IF NOT EXISTS resolve_title_aliases (
  ref_id TEXT NOT NULL REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  title TEXT NOT NULL CHECK(typeof(title)='text' AND length(trim(title))>0 AND instr(title,char(0))=0),
  provider TEXT NOT NULL CHECK(provider IN ('crossref','pubmed','europepmc','openalex')),
  provider_record_id TEXT NOT NULL CHECK(typeof(provider_record_id)='text' AND length(trim(provider_record_id))>0 AND instr(provider_record_id,char(0))=0),
  identifier_scheme TEXT NOT NULL CHECK(typeof(identifier_scheme)='text' AND length(trim(identifier_scheme))>0 AND identifier_scheme=lower(identifier_scheme) AND instr(identifier_scheme,char(0))=0),
  identifier_value TEXT NOT NULL CHECK(typeof(identifier_value)='text' AND length(trim(identifier_value))>0 AND instr(identifier_value,char(0))=0),
  source_field TEXT NOT NULL CHECK(typeof(source_field)='text' AND length(trim(source_field))>0 AND instr(source_field,char(0))=0),
  PRIMARY KEY(ref_id,ordinal)
);
CREATE TABLE IF NOT EXISTS resolve_result_identifiers (
  ref_id TEXT NOT NULL REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  scheme TEXT NOT NULL CHECK(typeof(scheme)='text' AND length(trim(scheme))>0 AND scheme=lower(scheme) AND instr(scheme,char(0))=0),
  value TEXT NOT NULL CHECK(typeof(value)='text' AND length(trim(value))>0 AND instr(value,char(0))=0),
  PRIMARY KEY(ref_id,ordinal),
  UNIQUE(ref_id,scheme)
);

CREATE TABLE IF NOT EXISTS resolve_trace_state (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  state TEXT NOT NULL CHECK(state IN ('produced','trace_not_produced')),
  stage_count INTEGER NOT NULL CHECK(typeof(stage_count)='integer' AND stage_count>=0),
  CHECK(
    (state='produced' AND stage_count BETWEEN 4 AND 8)
    OR (state='trace_not_produced' AND stage_count=0)
  )
);
CREATE TABLE IF NOT EXISTS resolve_trace_stages (
  ref_id TEXT NOT NULL REFERENCES resolve_trace_state(ref_id) ON DELETE CASCADE,
  stage_order INTEGER NOT NULL CHECK(typeof(stage_order)='integer' AND stage_order>=0),
  stage TEXT NOT NULL CHECK(stage IN ('declared_present','declared_cache_lookup','declared_validation','strong_discovery','discovered_validation','strong_confirmed','weak_aggregation','retraction_check','final_resolution')),
  outcome TEXT NOT NULL CHECK(typeof(outcome)='text' AND length(trim(outcome))>0 AND instr(outcome,char(0))=0),
  PRIMARY KEY(ref_id,stage_order),
  CHECK(
    (stage='declared_present' AND outcome IN ('present','absent'))
    OR (stage='declared_cache_lookup' AND outcome='not_checked')
    OR (stage='declared_validation' AND outcome IN ('matched','failed','inconclusive'))
    OR (stage='strong_discovery' AND outcome='found')
    OR (stage='discovered_validation' AND outcome='matched')
    OR (stage='strong_confirmed' AND outcome='confirmed')
    OR (stage IN ('weak_aggregation','final_resolution') AND outcome IN ('resolved_strong_declared','resolved_strong_discovered','declared_identifier_failed','weakly_corroborated','unverified','fabricated'))
    OR (stage='retraction_check' AND outcome IN ('not_retracted','retracted','unknown'))
  )
);
CREATE TABLE IF NOT EXISTS resolve_trace_identifier_details (
  ref_id TEXT NOT NULL, stage_order INTEGER NOT NULL,
  class_ TEXT NOT NULL CHECK(class_ IN ('global','authority_local','none')),
  is_strong INTEGER NOT NULL CHECK(typeof(is_strong)='integer' AND is_strong IN(0,1)),
  scheme TEXT NOT NULL CHECK(typeof(scheme)='text' AND length(trim(scheme))>0 AND instr(scheme,char(0))=0),
  value TEXT NOT NULL CHECK(typeof(value)='text' AND instr(value,char(0))=0),
  PRIMARY KEY(ref_id,stage_order),
  FOREIGN KEY(ref_id,stage_order) REFERENCES resolve_trace_stages(ref_id,stage_order) ON DELETE CASCADE,
  CHECK(
    (scheme IN ('doi','pmid','isbn','arxiv_id','pmcid') AND class_='global' AND is_strong=1 AND length(trim(value))>0)
    OR (scheme IN ('acl_id','ssrn_abstract_id') AND class_='authority_local' AND is_strong=1 AND length(trim(value))>0)
    OR (scheme='url' AND class_='authority_local' AND is_strong=0 AND length(trim(value))>0)
    OR (scheme='none' AND class_='none' AND is_strong=0 AND value='')
  )
);
CREATE TABLE IF NOT EXISTS resolve_trace_reason_details (
  ref_id TEXT NOT NULL, stage_order INTEGER NOT NULL,
  reason TEXT NOT NULL CHECK(reason='resolver has no declared-identity cache gate'),
  PRIMARY KEY(ref_id,stage_order), FOREIGN KEY(ref_id,stage_order) REFERENCES resolve_trace_stages(ref_id,stage_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_trace_status_details (
  ref_id TEXT NOT NULL, stage_order INTEGER NOT NULL,
  status TEXT NOT NULL CHECK(typeof(status)='text' AND length(trim(status))>0 AND instr(status,char(0))=0),
  via TEXT CHECK(via IS NULL OR (typeof(via)='text' AND length(trim(via))>0 AND instr(via,char(0))=0)),
  PRIMARY KEY(ref_id,stage_order), FOREIGN KEY(ref_id,stage_order) REFERENCES resolve_trace_stages(ref_id,stage_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_trace_confirmed_details (
  ref_id TEXT NOT NULL, stage_order INTEGER NOT NULL,
  identity_state TEXT NOT NULL CHECK(identity_state IN ('resolved_strong_declared','resolved_strong_discovered')),
  resolution_basis TEXT CHECK(resolution_basis IS NULL OR (typeof(resolution_basis)='text' AND length(trim(resolution_basis))>0 AND instr(resolution_basis,char(0))=0)),
  PRIMARY KEY(ref_id,stage_order), FOREIGN KEY(ref_id,stage_order) REFERENCES resolve_trace_stages(ref_id,stage_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_trace_weak_details (
  ref_id TEXT NOT NULL, stage_order INTEGER NOT NULL,
  status TEXT NOT NULL CHECK(typeof(status)='text' AND length(trim(status))>0 AND instr(status,char(0))=0),
  reference_status_tag TEXT CHECK(reference_status_tag IS NULL OR (typeof(reference_status_tag)='text' AND length(trim(reference_status_tag))>0 AND instr(reference_status_tag,char(0))=0)),
  fabrication_risk TEXT CHECK(fabrication_risk IS NULL OR (typeof(fabrication_risk)='text' AND length(trim(fabrication_risk))>0 AND instr(fabrication_risk,char(0))=0)),
  PRIMARY KEY(ref_id,stage_order), FOREIGN KEY(ref_id,stage_order) REFERENCES resolve_trace_stages(ref_id,stage_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_trace_retraction_details (
  ref_id TEXT NOT NULL, stage_order INTEGER NOT NULL,
  checked_via TEXT NOT NULL CHECK(checked_via IN ('retraction_watch','authority_metadata','none')),
  retracted INTEGER NOT NULL CHECK(typeof(retracted)='integer' AND retracted IN(0,1)),
  -- Retraction Watch data was usable when the retraction check was recorded for
  -- the source; a reinstatement is an informational note on a work that stays
  -- retracted.
  registry_available INTEGER NOT NULL CHECK(typeof(registry_available)='integer' AND registry_available IN(0,1)),
  registry_reinstated INTEGER NOT NULL CHECK(typeof(registry_reinstated)='integer' AND registry_reinstated IN(0,1)),
  PRIMARY KEY(ref_id,stage_order), FOREIGN KEY(ref_id,stage_order) REFERENCES resolve_trace_stages(ref_id,stage_order) ON DELETE CASCADE,
  CHECK(registry_reinstated=0 OR retracted=1)
);
CREATE TABLE IF NOT EXISTS resolve_trace_final_details (
  ref_id TEXT NOT NULL, stage_order INTEGER NOT NULL,
  status TEXT NOT NULL CHECK(typeof(status)='text' AND length(trim(status))>0 AND instr(status,char(0))=0),
  via TEXT CHECK(via IS NULL OR (typeof(via)='text' AND length(trim(via))>0 AND instr(via,char(0))=0)),
  PRIMARY KEY(ref_id,stage_order), FOREIGN KEY(ref_id,stage_order) REFERENCES resolve_trace_stages(ref_id,stage_order) ON DELETE CASCADE
);

CREATE TRIGGER IF NOT EXISTS resolve_trace_state_no_update
BEFORE UPDATE ON resolve_trace_state BEGIN SELECT RAISE(ABORT, 'resolve trace state is replace-only'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_stage_insert_guard
BEFORE INSERT ON resolve_trace_stages
WHEN NOT EXISTS (
  SELECT 1 FROM resolve_trace_state
  WHERE ref_id=NEW.ref_id AND state='produced' AND NEW.stage_order<stage_count
)
BEGIN SELECT RAISE(ABORT, 'resolve trace stage is inconsistent'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_stage_no_update
BEFORE UPDATE ON resolve_trace_stages BEGIN SELECT RAISE(ABORT, 'resolve trace stages are replace-only'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_identifier_kind_guard
BEFORE INSERT ON resolve_trace_identifier_details
WHEN NOT EXISTS (
  SELECT 1 FROM resolve_trace_stages
  WHERE ref_id=NEW.ref_id AND stage_order=NEW.stage_order
    AND stage IN ('declared_present','strong_discovery')
    AND (stage!='strong_discovery' OR NEW.is_strong=1)
)
BEGIN SELECT RAISE(ABORT, 'resolve trace detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_reason_kind_guard
BEFORE INSERT ON resolve_trace_reason_details
WHEN NOT EXISTS (SELECT 1 FROM resolve_trace_stages WHERE ref_id=NEW.ref_id AND stage_order=NEW.stage_order AND stage='declared_cache_lookup')
BEGIN SELECT RAISE(ABORT, 'resolve trace detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_status_kind_guard
BEFORE INSERT ON resolve_trace_status_details
WHEN NOT EXISTS (SELECT 1 FROM resolve_trace_stages WHERE ref_id=NEW.ref_id AND stage_order=NEW.stage_order AND stage IN ('declared_validation','discovered_validation'))
BEGIN SELECT RAISE(ABORT, 'resolve trace detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_confirmed_kind_guard
BEFORE INSERT ON resolve_trace_confirmed_details
WHEN NOT EXISTS (SELECT 1 FROM resolve_trace_stages WHERE ref_id=NEW.ref_id AND stage_order=NEW.stage_order AND stage='strong_confirmed')
BEGIN SELECT RAISE(ABORT, 'resolve trace detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_weak_kind_guard
BEFORE INSERT ON resolve_trace_weak_details
WHEN NOT EXISTS (SELECT 1 FROM resolve_trace_stages WHERE ref_id=NEW.ref_id AND stage_order=NEW.stage_order AND stage='weak_aggregation')
BEGIN SELECT RAISE(ABORT, 'resolve trace detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_retraction_kind_guard
BEFORE INSERT ON resolve_trace_retraction_details
WHEN NOT EXISTS (SELECT 1 FROM resolve_trace_stages WHERE ref_id=NEW.ref_id AND stage_order=NEW.stage_order AND stage='retraction_check')
BEGIN SELECT RAISE(ABORT, 'resolve trace detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_final_kind_guard
BEFORE INSERT ON resolve_trace_final_details
WHEN NOT EXISTS (SELECT 1 FROM resolve_trace_stages WHERE ref_id=NEW.ref_id AND stage_order=NEW.stage_order AND stage='final_resolution')
BEGIN SELECT RAISE(ABORT, 'resolve trace detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_identifier_no_update BEFORE UPDATE ON resolve_trace_identifier_details BEGIN SELECT RAISE(ABORT, 'resolve trace details are replace-only'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_reason_no_update BEFORE UPDATE ON resolve_trace_reason_details BEGIN SELECT RAISE(ABORT, 'resolve trace details are replace-only'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_status_no_update BEFORE UPDATE ON resolve_trace_status_details BEGIN SELECT RAISE(ABORT, 'resolve trace details are replace-only'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_confirmed_no_update BEFORE UPDATE ON resolve_trace_confirmed_details BEGIN SELECT RAISE(ABORT, 'resolve trace details are replace-only'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_weak_no_update BEFORE UPDATE ON resolve_trace_weak_details BEGIN SELECT RAISE(ABORT, 'resolve trace details are replace-only'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_retraction_no_update BEFORE UPDATE ON resolve_trace_retraction_details BEGIN SELECT RAISE(ABORT, 'resolve trace details are replace-only'); END;
CREATE TRIGGER IF NOT EXISTS resolve_trace_final_no_update BEFORE UPDATE ON resolve_trace_final_details BEGIN SELECT RAISE(ABORT, 'resolve trace details are replace-only'); END;

CREATE TABLE IF NOT EXISTS resolve_fulltext_link_sets (
  ref_id TEXT NOT NULL REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('primary','auxiliary')),
  is_null INTEGER NOT NULL CHECK (is_null IN (0,1)),
  PRIMARY KEY (ref_id, role)
);
CREATE TABLE IF NOT EXISTS resolve_fulltext_links (
  ref_id TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('primary','auxiliary')),
  link_order INTEGER NOT NULL CHECK (typeof(link_order)='integer' AND link_order >= 0),
  url TEXT NOT NULL CHECK (length(trim(url)) > 0), availability TEXT, availability_present INTEGER NOT NULL CHECK(availability_present IN (0,1)), site TEXT, site_present INTEGER NOT NULL CHECK(site_present IN (0,1)), content_type TEXT, content_type_present INTEGER NOT NULL CHECK(content_type_present IN (0,1)),
  content_version TEXT, content_version_present INTEGER NOT NULL CHECK(content_version_present IN (0,1)), intended_application TEXT, intended_application_present INTEGER NOT NULL CHECK(intended_application_present IN (0,1)), discovered_via TEXT, discovered_via_present INTEGER NOT NULL CHECK(discovered_via_present IN (0,1)),
  identity_context_conflict INTEGER CHECK (identity_context_conflict IN (0,1)),
  provenance_present INTEGER NOT NULL CHECK (provenance_present IN (0,1)),
  identity_context_present INTEGER NOT NULL CHECK(identity_context_present IN (0,1)), identity_contexts_present INTEGER NOT NULL CHECK(identity_contexts_present IN (0,1)),
  CHECK(availability_present=1 OR availability IS NULL),
  CHECK(site_present=1 OR site IS NULL),
  CHECK(content_type_present=1 OR content_type IS NULL),
  CHECK(content_version_present=1 OR content_version IS NULL),
  CHECK(intended_application_present=1 OR intended_application IS NULL),
  CHECK(discovered_via_present=1 OR discovered_via IS NULL),
  PRIMARY KEY(ref_id,role,link_order), UNIQUE(ref_id,role,url),
  FOREIGN KEY(ref_id,role) REFERENCES resolve_fulltext_link_sets(ref_id,role) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_fulltext_link_provenance (
  ref_id TEXT NOT NULL, role TEXT NOT NULL, link_order INTEGER NOT NULL,
  provenance_order INTEGER NOT NULL CHECK (provenance_order >= 0), value TEXT NOT NULL,
  PRIMARY KEY(ref_id,role,link_order,provenance_order),
  FOREIGN KEY(ref_id,role,link_order) REFERENCES resolve_fulltext_links(ref_id,role,link_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_fulltext_link_contexts (
  ref_id TEXT NOT NULL, role TEXT NOT NULL, link_order INTEGER NOT NULL,
  context_kind TEXT NOT NULL CHECK(context_kind IN ('primary','accumulated')), context_order INTEGER NOT NULL CHECK (context_order >= 0), title TEXT, title_present INTEGER NOT NULL CHECK(title_present IN (0,1)),
  year_kind TEXT NOT NULL CHECK(year_kind IN ('absent','null','integer','text')),
  year_integer INTEGER, year_text TEXT,
  provider TEXT, provider_present INTEGER NOT NULL CHECK(provider_present IN (0,1)), provider_record_id TEXT, provider_record_id_present INTEGER NOT NULL CHECK(provider_record_id_present IN (0,1)), first_author TEXT, first_author_present INTEGER NOT NULL CHECK(first_author_present IN (0,1)), source_confidence REAL, source_confidence_present INTEGER NOT NULL CHECK(source_confidence_present IN (0,1)),
  canonical_host INTEGER CHECK(canonical_host IN (0,1)), canonical_host_present INTEGER NOT NULL CHECK(canonical_host_present IN (0,1)), canonical_url TEXT, canonical_url_present INTEGER NOT NULL CHECK(canonical_url_present IN (0,1)), landing_page_url TEXT, landing_page_url_present INTEGER NOT NULL CHECK(landing_page_url_present IN (0,1)), expected_document_title TEXT, expected_document_title_present INTEGER NOT NULL CHECK(expected_document_title_present IN (0,1)), official INTEGER CHECK(official IN (0,1)), official_present INTEGER NOT NULL CHECK(official_present IN (0,1)), official_document_relation TEXT, official_document_relation_present INTEGER NOT NULL CHECK(official_document_relation_present IN (0,1)),
  authors_present INTEGER NOT NULL CHECK(authors_present IN (0,1)),
  identifiers_present INTEGER NOT NULL CHECK(identifiers_present IN (0,1)),
  CHECK(title_present=1 OR title IS NULL),
  CHECK(provider_present=1 OR provider IS NULL),
  CHECK(provider_record_id_present=1 OR provider_record_id IS NULL), CHECK(first_author_present=1 OR first_author IS NULL),
  CHECK(source_confidence_present=1 OR source_confidence IS NULL),
  CHECK((canonical_host_present=0 AND canonical_host IS NULL) OR (canonical_host_present=1 AND canonical_host IN (0,1))), CHECK(canonical_url_present=1 OR canonical_url IS NULL), CHECK(landing_page_url_present=1 OR landing_page_url IS NULL), CHECK(expected_document_title_present=1 OR expected_document_title IS NULL), CHECK((official_present=0 AND official IS NULL) OR (official_present=1 AND official IN (0,1))), CHECK(official_document_relation_present=1 OR official_document_relation IS NULL),
  CHECK(
    (year_kind IN ('absent','null') AND year_integer IS NULL AND year_text IS NULL)
    OR (year_kind='integer' AND typeof(year_integer)='integer' AND year_text IS NULL)
    OR (year_kind='text' AND year_integer IS NULL AND typeof(year_text)='text')
  ),
  PRIMARY KEY(ref_id,role,link_order,context_kind,context_order),
  FOREIGN KEY(ref_id,role,link_order) REFERENCES resolve_fulltext_links(ref_id,role,link_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_fulltext_link_context_authors (
  ref_id TEXT NOT NULL, role TEXT NOT NULL, link_order INTEGER NOT NULL, context_kind TEXT NOT NULL, context_order INTEGER NOT NULL,
  author_order INTEGER NOT NULL CHECK(author_order >= 0), author TEXT NOT NULL,
  PRIMARY KEY(ref_id,role,link_order,context_kind,context_order,author_order),
  FOREIGN KEY(ref_id,role,link_order,context_kind,context_order) REFERENCES resolve_fulltext_link_contexts(ref_id,role,link_order,context_kind,context_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_fulltext_link_context_identifiers (
  ref_id TEXT NOT NULL, role TEXT NOT NULL, link_order INTEGER NOT NULL, context_kind TEXT NOT NULL, context_order INTEGER NOT NULL,
  identifier_type TEXT NOT NULL, identifier_value TEXT NOT NULL,
  PRIMARY KEY(ref_id,role,link_order,context_kind,context_order,identifier_type),
  FOREIGN KEY(ref_id,role,link_order,context_kind,context_order) REFERENCES resolve_fulltext_link_contexts(ref_id,role,link_order,context_kind,context_order) ON DELETE CASCADE
);

-- Evidence profiles are a small, closed Resolve domain, not an opaque
-- payload.  Presence bits distinguish an absent optional field from JSON null.
CREATE TABLE IF NOT EXISTS resolve_evidence_profile_states (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  is_null INTEGER NOT NULL CHECK(is_null IN (0,1))
);
CREATE TABLE IF NOT EXISTS resolve_evidence_profiles (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  profile_kind TEXT NOT NULL CHECK(profile_kind IN ('normal','resolver_exception')),
  has_identifier INTEGER NOT NULL CHECK(has_identifier IN (0,1)),
  has_searchable_title INTEGER, has_searchable_title_present INTEGER NOT NULL CHECK(has_searchable_title_present IN (0,1)),
  has_author INTEGER, has_author_present INTEGER NOT NULL CHECK(has_author_present IN (0,1)),
  has_year INTEGER, has_year_present INTEGER NOT NULL CHECK(has_year_present IN (0,1)),
  has_venue INTEGER, has_venue_present INTEGER NOT NULL CHECK(has_venue_present IN (0,1)),
  source_kind TEXT, source_kind_present INTEGER NOT NULL CHECK(source_kind_present IN (0,1)),
  source_type_confidence TEXT, source_type_confidence_present INTEGER NOT NULL CHECK(source_type_confidence_present IN (0,1)),
  indexability TEXT, indexability_present INTEGER NOT NULL CHECK(indexability_present IN (0,1)),
  minimum_checks_completed INTEGER, minimum_checks_completed_present INTEGER NOT NULL CHECK(minimum_checks_completed_present IN (0,1)),
  resolution_basis TEXT NOT NULL,
  existence_confidence TEXT, existence_confidence_present INTEGER NOT NULL CHECK(existence_confidence_present IN (0,1)),
  title_overlap REAL, title_overlap_present INTEGER NOT NULL CHECK(title_overlap_present IN (0,1)),
  checks_count INTEGER NOT NULL CHECK(checks_count >= 0),
  source_type_evidence_count INTEGER NOT NULL CHECK(source_type_evidence_count >= 0),
  best_candidate_is_null INTEGER NOT NULL CHECK(best_candidate_is_null IN (0,1)),
  metadata_match_is_null INTEGER NOT NULL CHECK(metadata_match_is_null IN (0,1)),
  identifier_fallback_is_null INTEGER NOT NULL CHECK(identifier_fallback_is_null IN (0,1)),
  fulltext_availability_present INTEGER NOT NULL CHECK(fulltext_availability_present IN (0,1)),
  exception_present INTEGER NOT NULL CHECK(exception_present IN (0,1)),
  repair_exception_present INTEGER NOT NULL CHECK(repair_exception_present IN (0,1)),
  repair_failed_present INTEGER NOT NULL CHECK(repair_failed_present IN (0,1)),
  fetch_repair_present INTEGER NOT NULL CHECK(fetch_repair_present IN (0,1)),
  journal_authority_present INTEGER NOT NULL CHECK(journal_authority_present IN (0,1)),
  journal_alias_assessment_present INTEGER NOT NULL CHECK(journal_alias_assessment_present IN (0,1)),
  bibliographic_suspicion_present INTEGER NOT NULL CHECK(bibliographic_suspicion_present IN (0,1)),
  issue_attestations_present INTEGER NOT NULL CHECK(issue_attestations_present IN (0,1)),
  issue_attestations_count INTEGER NOT NULL CHECK(issue_attestations_count >= 0),
  bibliographic_adjudication_present INTEGER NOT NULL CHECK(bibliographic_adjudication_present IN (0,1)),
  CHECK((issue_attestations_present=1 AND issue_attestations_count>0)
        OR (issue_attestations_present=0 AND issue_attestations_count=0))
);
CREATE TABLE IF NOT EXISTS resolve_evidence_journal_authorities (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK(status='recognized'),
  registry TEXT NOT NULL CHECK(length(trim(registry))>0),
  registry_version TEXT NOT NULL CHECK(length(trim(registry_version))>0),
  record_id TEXT NOT NULL CHECK(length(trim(record_id))>0),
  cited_venue TEXT NOT NULL CHECK(length(trim(cited_venue))>0),
  canonical_title TEXT NOT NULL CHECK(length(trim(canonical_title))>0),
  matched_alias TEXT NOT NULL CHECK(length(trim(matched_alias))>0),
  match_basis TEXT NOT NULL CHECK(match_basis IN ('canonical_title','registered_alias')),
  snapshot_sha256 TEXT NOT NULL CHECK(length(snapshot_sha256)=64 AND snapshot_sha256 NOT GLOB '*[^0-9a-f]*')
);
CREATE TABLE IF NOT EXISTS resolve_evidence_journal_alias_assessments (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK(status IN ('exact','near_unconfirmed','ambiguous','unrecognized')),
  registry TEXT NOT NULL, registry_version TEXT NOT NULL, cited_venue TEXT NOT NULL,
  snapshot_sha256 TEXT NOT NULL CHECK(length(snapshot_sha256)=64)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_journal_alias_candidates (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_journal_alias_assessments(ref_id) ON DELETE CASCADE,
  candidate_order INTEGER NOT NULL CHECK(candidate_order>=0), record_id TEXT NOT NULL,
  canonical_title TEXT NOT NULL, matched_alias TEXT NOT NULL,
  distance INTEGER NOT NULL CHECK(distance IN (0,1)),
  PRIMARY KEY(ref_id,candidate_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_bibliographic_suspicions (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  suspicion_level TEXT NOT NULL CHECK(suspicion_level='elevated'),
  conclusion TEXT NOT NULL CHECK(conclusion IN (
    'complete_issue_absence_with_incomplete_identity_checks',
    'complete_year_inventory_absence_with_completed_identity_misses'
  ))
);
CREATE TABLE IF NOT EXISTS resolve_evidence_bibliographic_suspicion_providers (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_bibliographic_suspicions(ref_id) ON DELETE CASCADE,
  provider_order INTEGER NOT NULL CHECK(provider_order>=0), provider TEXT NOT NULL,
  PRIMARY KEY(ref_id,provider_order), UNIQUE(ref_id,provider)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_resolver_coverages (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  authority_record_id TEXT NOT NULL, authority_snapshot_sha256 TEXT NOT NULL CHECK(length(authority_snapshot_sha256)=64), canonical_title TEXT NOT NULL,
  authority_hash TEXT NOT NULL CHECK(length(authority_hash)=64),
  article_lookup_complete INTEGER NOT NULL CHECK(article_lookup_complete IN (0,1)),
  match_status TEXT NOT NULL CHECK(match_status IN ('no_compatible_article','incomplete'))
);
CREATE TABLE IF NOT EXISTS resolve_evidence_resolver_coverage_issns (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_resolver_coverages(ref_id) ON DELETE CASCADE,
  issn_order INTEGER NOT NULL CHECK(issn_order>=0), issn TEXT NOT NULL,
  PRIMARY KEY(ref_id,issn_order), UNIQUE(ref_id,issn)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_resolver_coverage_article_lookups (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_resolver_coverages(ref_id) ON DELETE CASCADE,
  lookup_order INTEGER NOT NULL CHECK(lookup_order>=0), resolver TEXT NOT NULL,
  query_contract TEXT NOT NULL, scope TEXT NOT NULL,
  completion TEXT NOT NULL CHECK(completion IN ('complete','partial','incomplete')),
  match_status TEXT NOT NULL CHECK(match_status IN ('no_compatible_article','compatible','ambiguous','incomplete')),
  source_url TEXT, http_status INTEGER, response_sha256 TEXT, reason TEXT NOT NULL,
  PRIMARY KEY(ref_id,lookup_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_resolver_coverage_payloads (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_resolver_coverages(ref_id) ON DELETE CASCADE,
  payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256)=64), media_type TEXT NOT NULL,
  payload_body BLOB NOT NULL, PRIMARY KEY(ref_id,payload_sha256)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_issue_attestations (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  attestation_order INTEGER NOT NULL CHECK(attestation_order >= 0),
  rule_version TEXT NOT NULL CHECK(length(trim(rule_version))>0),
  provider TEXT NOT NULL CHECK(length(trim(provider))>0),
  status TEXT NOT NULL CHECK(status IN ('complete','enumerated','incomplete','not_applicable')),
  reason TEXT NOT NULL CHECK(length(trim(reason))>0),
  scope TEXT CHECK(scope='issue'),
  target_status TEXT NOT NULL CHECK(target_status IN ('present','absent','inconclusive')),
  target_member_order INTEGER CHECK(target_member_order >= 0),
  cited_container TEXT, cited_volume TEXT, cited_issue TEXT,
  journal_title TEXT,
  completeness_basis TEXT,
  members_count INTEGER NOT NULL CHECK(members_count >= 0),
  sources_count INTEGER NOT NULL CHECK(sources_count >= 0),
  observations_count INTEGER NOT NULL CHECK(observations_count >= 0),
  CHECK((status IN ('complete','enumerated') AND scope IS NOT NULL
         AND completeness_basis IS NOT NULL AND members_count>0 AND sources_count>0)
        OR (status IN ('incomplete','not_applicable') AND target_status='inconclusive'
            AND target_member_order IS NULL AND members_count=0)),
  CHECK(status!='enumerated' OR target_status!='absent'),
  CHECK(target_status!='present' OR target_member_order IS NOT NULL),
  CHECK(target_status!='inconclusive' OR target_member_order IS NULL),
  CHECK(target_member_order IS NULL OR status IN ('complete','enumerated')),
  PRIMARY KEY(ref_id,attestation_order), UNIQUE(ref_id,provider)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_issue_attestation_members (
  ref_id TEXT NOT NULL, attestation_order INTEGER NOT NULL,
  member_order INTEGER NOT NULL CHECK(member_order >= 0),
  record_id TEXT NOT NULL CHECK(length(trim(record_id))>0),
  pmcid TEXT, pmid TEXT, doi TEXT,
  title TEXT NOT NULL CHECK(length(trim(title))>0),
  first_author TEXT, year INTEGER,
  journal TEXT, volume TEXT, issue TEXT, locator TEXT, url TEXT,
  PRIMARY KEY(ref_id,attestation_order,member_order),
  UNIQUE(ref_id,attestation_order,record_id),
  FOREIGN KEY(ref_id,attestation_order) REFERENCES resolve_evidence_issue_attestations(ref_id,attestation_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_evidence_issue_attestation_sources (
  ref_id TEXT NOT NULL, attestation_order INTEGER NOT NULL,
  source_order INTEGER NOT NULL CHECK(source_order >= 0),
  role TEXT NOT NULL CHECK(length(trim(role))>0), url TEXT,
  response_sha256 TEXT CHECK(length(response_sha256)=64 AND response_sha256 NOT GLOB '*[^0-9a-f]*'),
  PRIMARY KEY(ref_id,attestation_order,source_order),
  FOREIGN KEY(ref_id,attestation_order) REFERENCES resolve_evidence_issue_attestations(ref_id,attestation_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_evidence_issue_attestation_observations (
  ref_id TEXT NOT NULL, attestation_order INTEGER NOT NULL,
  observation_order INTEGER NOT NULL CHECK(observation_order >= 0),
  observation_key TEXT NOT NULL CHECK(length(trim(observation_key))>0),
  value_type TEXT NOT NULL CHECK(value_type IN ('text','integer')),
  text_value TEXT, integer_value INTEGER,
  PRIMARY KEY(ref_id,attestation_order,observation_order), UNIQUE(ref_id,attestation_order,observation_key),
  CHECK((value_type='text' AND text_value IS NOT NULL AND integer_value IS NULL)
        OR (value_type='integer' AND text_value IS NULL AND integer_value IS NOT NULL)),
  FOREIGN KEY(ref_id,attestation_order) REFERENCES resolve_evidence_issue_attestations(ref_id,attestation_order) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_evidence_bibliographic_adjudications (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  rule_version TEXT NOT NULL CHECK(length(trim(rule_version))>0),
  outcome TEXT NOT NULL CHECK(outcome IN ('identified','identified_with_errors','refuted','not_corroborated','checks_incomplete')),
  identity_status TEXT NOT NULL CHECK(identity_status IN ('identified','identified_with_errors','not_identified','ambiguous')),
  check_status TEXT NOT NULL CHECK(check_status IN ('complete','incomplete')),
  correction_status TEXT NOT NULL CHECK(correction_status IN ('not_needed','identified','ambiguous','not_found','not_attempted')),
  refutations_count INTEGER NOT NULL CHECK(refutations_count >= 0)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_bibliographic_refutations (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_bibliographic_adjudications(ref_id) ON DELETE CASCADE,
  refutation_order INTEGER NOT NULL CHECK(refutation_order >= 0),
  kind TEXT NOT NULL CHECK(kind IN ('identifier_not_found','identifier_targets_other_work','coordinate_mismatch','coordinate_occupied_by_other_work','year_mismatch','author_mismatch','absent_from_complete_issue')),
  field TEXT NOT NULL CHECK(length(trim(field))>0),
  cited_value TEXT NOT NULL CHECK(length(trim(cited_value))>0),
  observed_value TEXT,
  source TEXT NOT NULL CHECK(length(trim(source))>0),
  basis TEXT NOT NULL CHECK(length(trim(basis))>0),
  PRIMARY KEY(ref_id,refutation_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_checks (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  check_order INTEGER NOT NULL CHECK(check_order >= 0), check_name TEXT NOT NULL,
  PRIMARY KEY(ref_id, check_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_source_type_evidence (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  evidence_order INTEGER NOT NULL CHECK(evidence_order >= 0), evidence TEXT NOT NULL,
  PRIMARY KEY(ref_id, evidence_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_risk_signals (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  signal_order INTEGER NOT NULL CHECK(signal_order >= 0), signal TEXT NOT NULL,
  PRIMARY KEY(ref_id, signal_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_best_candidate_authors (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_best_candidates(ref_id) ON DELETE CASCADE,
  author_order INTEGER NOT NULL CHECK(author_order >= 0), author TEXT NOT NULL,
  PRIMARY KEY(ref_id, author_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_metadata_hard_conflicts (
  ref_id TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('top','best','fallback')),
  conflict_order INTEGER NOT NULL CHECK(conflict_order >= 0), conflict TEXT NOT NULL,
  PRIMARY KEY(ref_id, role, conflict_order),
  FOREIGN KEY(ref_id, role) REFERENCES resolve_evidence_metadata_conflicts(ref_id, role) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_evidence_metadata_matches (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK(role IN ('top','best','fallback')),
  score REAL, score_present INTEGER NOT NULL CHECK(score_present IN (0,1)), title_overlap REAL, title_overlap_present INTEGER NOT NULL CHECK(title_overlap_present IN (0,1)),
  author_match INTEGER, author_match_present INTEGER NOT NULL CHECK(author_match_present IN (0,1)), cited_first_author TEXT, cited_first_author_present INTEGER NOT NULL CHECK(cited_first_author_present IN (0,1)), matched_first_author TEXT, matched_first_author_present INTEGER NOT NULL CHECK(matched_first_author_present IN (0,1)),
  year_match INTEGER, year_match_present INTEGER NOT NULL CHECK(year_match_present IN (0,1)), matched_year INTEGER, matched_year_present INTEGER NOT NULL CHECK(matched_year_present IN (0,1)), venue_overlap REAL, venue_overlap_present INTEGER NOT NULL CHECK(venue_overlap_present IN (0,1)), matched_venue TEXT, matched_venue_present INTEGER NOT NULL CHECK(matched_venue_present IN (0,1)),
  coordinate_comparisons_present INTEGER NOT NULL CHECK(coordinate_comparisons_present IN (0,1)),
  coordinate_comparisons_count INTEGER NOT NULL CHECK(coordinate_comparisons_count>=0),
  PRIMARY KEY(ref_id,role),
  CHECK((coordinate_comparisons_present=0 AND coordinate_comparisons_count=0) OR
        (coordinate_comparisons_present=1 AND coordinate_comparisons_count>0))
);
CREATE TABLE IF NOT EXISTS resolve_evidence_metadata_coordinate_comparisons (
  ref_id TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('top','best','fallback')),
  comparison_order INTEGER NOT NULL CHECK(comparison_order >= 0),
  coordinate_kind TEXT NOT NULL CHECK(coordinate_kind IN ('container','volume','issue','article_page_range','chapter_page_range','elocator','article_number','article_locator')),
  cited_value TEXT NOT NULL CHECK(length(trim(cited_value))>0),
  matched_value TEXT,
  status TEXT NOT NULL CHECK(status IN ('match','mismatch','inconclusive')),
  PRIMARY KEY(ref_id,role,comparison_order),
  UNIQUE(ref_id,role,coordinate_kind),
  FOREIGN KEY(ref_id,role) REFERENCES resolve_evidence_metadata_matches(ref_id,role) ON DELETE CASCADE,
  CHECK((status='inconclusive' AND (matched_value IS NULL OR length(trim(matched_value))>0)) OR
        (status IN ('match','mismatch') AND matched_value IS NOT NULL AND length(trim(matched_value))>0))
);
CREATE TABLE IF NOT EXISTS resolve_evidence_metadata_conflicts (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK(role IN ('top','best','fallback')),
  author_conflict INTEGER, author_conflict_present INTEGER NOT NULL CHECK(author_conflict_present IN (0,1)), metadata_conflict INTEGER, metadata_conflict_present INTEGER NOT NULL CHECK(metadata_conflict_present IN (0,1)), venue_conflict INTEGER, venue_conflict_present INTEGER NOT NULL CHECK(venue_conflict_present IN (0,1)), year_conflict INTEGER, year_conflict_present INTEGER NOT NULL CHECK(year_conflict_present IN (0,1)), ordinal_conflict INTEGER, ordinal_conflict_present INTEGER NOT NULL CHECK(ordinal_conflict_present IN (0,1)), year_mismatch_plausible INTEGER, year_mismatch_plausible_present INTEGER NOT NULL CHECK(year_mismatch_plausible_present IN (0,1)), hard_conflicts_present INTEGER NOT NULL CHECK(hard_conflicts_present IN (0,1)), hard_conflicts_count INTEGER NOT NULL CHECK(hard_conflicts_count >= 0), cited_ordinals_count INTEGER NOT NULL CHECK(cited_ordinals_count >= 0), matched_ordinals_count INTEGER NOT NULL CHECK(matched_ordinals_count >= 0), PRIMARY KEY(ref_id,role)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_metadata_ordinals (
  ref_id TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('top','best','fallback')), ordinal_kind TEXT NOT NULL CHECK(ordinal_kind IN ('cited','matched')), ordinal_order INTEGER NOT NULL CHECK(ordinal_order >= 0), ordinal_value INTEGER NOT NULL, PRIMARY KEY(ref_id,role,ordinal_kind,ordinal_order), FOREIGN KEY(ref_id,role) REFERENCES resolve_evidence_metadata_conflicts(ref_id,role) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resolve_evidence_best_candidates (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  source TEXT, source_present INTEGER NOT NULL CHECK(source_present IN (0,1)), title TEXT, title_present INTEGER NOT NULL CHECK(title_present IN (0,1)), title_overlap REAL, title_overlap_present INTEGER NOT NULL CHECK(title_overlap_present IN (0,1)), status TEXT, status_present INTEGER NOT NULL CHECK(status_present IN (0,1)), reason TEXT, reason_present INTEGER NOT NULL CHECK(reason_present IN (0,1)), metadata_match_present INTEGER NOT NULL CHECK(metadata_match_present IN (0,1)), metadata_match_is_null INTEGER NOT NULL CHECK(metadata_match_is_null IN (0,1)), authors_present INTEGER NOT NULL CHECK(authors_present IN (0,1)), authors_is_null INTEGER NOT NULL CHECK(authors_is_null IN (0,1)), authors_count INTEGER NOT NULL CHECK(authors_count >= 0), CHECK(authors_present = 1 OR (authors_is_null = 0 AND authors_count = 0)), CHECK(authors_is_null = 0 OR authors_count = 0)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_identifier_fallbacks (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  status TEXT, status_present INTEGER NOT NULL CHECK(status_present IN (0,1)), via TEXT, via_present INTEGER NOT NULL CHECK(via_present IN (0,1)), reason TEXT, reason_present INTEGER NOT NULL CHECK(reason_present IN (0,1)), metadata_match_present INTEGER NOT NULL CHECK(metadata_match_present IN (0,1)),
  matched_title TEXT, matched_title_present INTEGER NOT NULL CHECK(matched_title_present IN (0,1)), abstract TEXT, abstract_present INTEGER NOT NULL CHECK(abstract_present IN (0,1)), retracted INTEGER, retracted_present INTEGER NOT NULL CHECK(retracted_present IN (0,1)), fulltext_exists TEXT, fulltext_exists_present INTEGER NOT NULL CHECK(fulltext_exists_present IN (0,1)), oa_status TEXT, oa_status_present INTEGER NOT NULL CHECK(oa_status_present IN (0,1)), work_type TEXT, work_type_present INTEGER NOT NULL CHECK(work_type_present IN (0,1)), resolution_basis TEXT, resolution_basis_present INTEGER NOT NULL CHECK(resolution_basis_present IN (0,1)), existence_confidence TEXT, existence_confidence_present INTEGER NOT NULL CHECK(existence_confidence_present IN (0,1)), oa_declared_status TEXT, oa_declared_status_present INTEGER NOT NULL CHECK(oa_declared_status_present IN (0,1)), book_availability TEXT, book_availability_present INTEGER NOT NULL CHECK(book_availability_present IN (0,1)), availability_note TEXT, availability_note_present INTEGER NOT NULL CHECK(availability_note_present IN (0,1)), existence_corroboration TEXT, existence_corroboration_present INTEGER NOT NULL CHECK(existence_corroboration_present IN (0,1)),
  matched_authors_kind TEXT NOT NULL CHECK(matched_authors_kind IN ('absent','null','list')), matched_authors_count INTEGER NOT NULL CHECK(matched_authors_count >= 0), oa_license_urls_kind TEXT NOT NULL CHECK(oa_license_urls_kind IN ('absent','null','list')), oa_license_urls_count INTEGER NOT NULL CHECK(oa_license_urls_count >= 0), fulltext_links_kind TEXT NOT NULL CHECK(fulltext_links_kind IN ('absent','null','list')), fulltext_links_count INTEGER NOT NULL CHECK(fulltext_links_count >= 0),
  CHECK(matched_title_present=1 OR matched_title IS NULL), CHECK(abstract_present=1 OR abstract IS NULL), CHECK((retracted_present=0 AND retracted IS NULL) OR (retracted_present=1 AND retracted IN (0,1))), CHECK(fulltext_exists_present=1 OR fulltext_exists IS NULL), CHECK(matched_authors_kind='list' OR matched_authors_count=0), CHECK(oa_license_urls_kind='list' OR oa_license_urls_count=0), CHECK(fulltext_links_kind='list' OR fulltext_links_count=0)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_identifier_fallback_authors (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_identifier_fallbacks(ref_id) ON DELETE CASCADE, author_order INTEGER NOT NULL CHECK(author_order >= 0), author TEXT NOT NULL, PRIMARY KEY(ref_id, author_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_identifier_fallback_licenses (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_identifier_fallbacks(ref_id) ON DELETE CASCADE, license_order INTEGER NOT NULL CHECK(license_order >= 0), license_url TEXT NOT NULL, PRIMARY KEY(ref_id, license_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_identifier_fallback_links (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_identifier_fallbacks(ref_id) ON DELETE CASCADE, link_order INTEGER NOT NULL CHECK(link_order >= 0), url TEXT NOT NULL, content_type TEXT, content_type_present INTEGER NOT NULL CHECK(content_type_present IN (0,1)), intended_application TEXT, intended_application_present INTEGER NOT NULL CHECK(intended_application_present IN (0,1)), CHECK(content_type_present=1 OR content_type IS NULL), CHECK(intended_application_present=1 OR intended_application IS NULL), PRIMARY KEY(ref_id, link_order)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_risks (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  score INTEGER, score_present INTEGER NOT NULL CHECK(score_present IN (0,1)), band TEXT, band_present INTEGER NOT NULL CHECK(band_present IN (0,1)), reason TEXT, reason_present INTEGER NOT NULL CHECK(reason_present IN (0,1)), signals_count INTEGER NOT NULL CHECK(signals_count >= 0)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_fulltext_availability (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE,
  status TEXT, status_present INTEGER NOT NULL CHECK(status_present IN (0,1)), scope TEXT, scope_present INTEGER NOT NULL CHECK(scope_present IN (0,1)), observed_by TEXT, observed_by_present INTEGER NOT NULL CHECK(observed_by_present IN (0,1)), reason TEXT, reason_present INTEGER NOT NULL CHECK(reason_present IN (0,1))
);
CREATE TABLE IF NOT EXISTS resolve_evidence_exceptions (
  ref_id TEXT NOT NULL REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE, role TEXT NOT NULL CHECK(role IN ('resolver','repair')),
  trigger TEXT, trigger_present INTEGER NOT NULL CHECK(trigger_present IN (0,1)), type TEXT, type_present INTEGER NOT NULL CHECK(type_present IN (0,1)), message TEXT, message_present INTEGER NOT NULL CHECK(message_present IN (0,1)), traceback TEXT, traceback_present INTEGER NOT NULL CHECK(traceback_present IN (0,1)), PRIMARY KEY(ref_id,role)
);
CREATE TABLE IF NOT EXISTS resolve_evidence_repair_failed (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE, trigger TEXT, trigger_present INTEGER NOT NULL CHECK(trigger_present IN (0,1)), fetch_status TEXT, fetch_status_present INTEGER NOT NULL CHECK(fetch_status_present IN (0,1)), fetch_method TEXT, fetch_method_present INTEGER NOT NULL CHECK(fetch_method_present IN (0,1)), fetch_reason TEXT, fetch_reason_present INTEGER NOT NULL CHECK(fetch_reason_present IN (0,1))
);
CREATE TABLE IF NOT EXISTS resolve_evidence_fetch_repairs (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_profiles(ref_id) ON DELETE CASCADE, trigger TEXT, trigger_present INTEGER NOT NULL CHECK(trigger_present IN (0,1)), original_status TEXT, original_status_present INTEGER NOT NULL CHECK(original_status_present IN (0,1)), original_via TEXT, original_via_present INTEGER NOT NULL CHECK(original_via_present IN (0,1)), stored_via TEXT, stored_via_present INTEGER NOT NULL CHECK(stored_via_present IN (0,1)), stored_source_ref TEXT, stored_source_ref_present INTEGER NOT NULL CHECK(stored_source_ref_present IN (0,1)), content_version TEXT, content_version_present INTEGER NOT NULL CHECK(content_version_present IN (0,1)), corroborate_signal TEXT, corroborate_signal_present INTEGER NOT NULL CHECK(corroborate_signal_present IN (0,1)), corroborate_score REAL, corroborate_score_present INTEGER NOT NULL CHECK(corroborate_score_present IN (0,1)), abstract_disposition_present INTEGER NOT NULL CHECK(abstract_disposition_present IN (0,1))
);
CREATE TABLE IF NOT EXISTS resolve_evidence_abstract_dispositions (
  ref_id TEXT PRIMARY KEY REFERENCES resolve_evidence_fetch_repairs(ref_id) ON DELETE CASCADE,
  action TEXT NOT NULL CHECK(action IN ('absent','kept','suppressed')),
  reason TEXT,
  corroborate_signal TEXT,
  corroborate_score REAL,
  source_ref TEXT,
  origin TEXT
);

"""
