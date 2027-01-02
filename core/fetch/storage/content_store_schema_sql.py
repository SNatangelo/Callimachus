#!/usr/bin/env python3
# core/fetch/storage/content_store_schema_sql.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""SQLite DDL for the persistent content store."""

from __future__ import annotations

from .coordinate_identity_cache import CACHE_COORDINATE_IDENTITY_PROOF_DDL


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS works (
  work_id TEXT PRIMARY KEY,
  canonical_identity_key TEXT NOT NULL UNIQUE,
  canonical_identity_scheme TEXT NOT NULL,
  doi TEXT,
  pmid TEXT,
  arxiv_id TEXT,
  pmcid TEXT,
  isbn TEXT,
  issn TEXT,
  url TEXT,
  normalized_title TEXT,
  normalized_author_year TEXT,
  normalized_raw_entry TEXT,
  title TEXT,
  subtitle TEXT,
  year INTEGER,
  first_author_surname TEXT,
  first_author_name TEXT,
  first_author_given TEXT,
  first_author_family TEXT,
  entry_type TEXT,
  source_kind TEXT,
  journal TEXT,
  journal_abbrev TEXT,
  volume TEXT,
  issue TEXT,
  pages TEXT,
  page_start TEXT,
  page_end TEXT,
  article_number TEXT,
  publication_date TEXT,
  booktitle TEXT,
  publisher TEXT,
  publisher_place TEXT,
  edition TEXT,
  series TEXT,
  chapter TEXT,
  website TEXT,
  site_name TEXT,
  access_date TEXT,
  abstract TEXT,
  language TEXT,
  note TEXT,
  raw_entry TEXT,
  metadata_source TEXT,
  metadata_rank INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_authors (
  work_id TEXT NOT NULL REFERENCES works(work_id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK(role IN ('author','editor')),
  ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
  name TEXT NOT NULL,
  given TEXT,
  family TEXT,
  particle TEXT,
  suffix TEXT,
  literal TEXT,
  orcid TEXT,
  PRIMARY KEY(work_id, role, ordinal)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_provenance (
  provenance_id INTEGER PRIMARY KEY,
  work_id TEXT NOT NULL REFERENCES works(work_id) ON DELETE CASCADE,
  kind TEXT,
  provider TEXT,
  method TEXT,
  source_url TEXT,
  retrieved_at TEXT,
  origin TEXT,
  import_filename TEXT,
  identity_state TEXT,
  resolution_basis TEXT,
  status TEXT,
  identity_scheme TEXT,
  identity_value TEXT,
  checked_at TEXT,
  via TEXT,
  response_sha256 TEXT,
  content_sha256 TEXT,
  existence_confidence TEXT,
  identity_status TEXT,
  match_signal TEXT,
  match_score REAL,
  identity_note TEXT,
  supplied_by TEXT,
  supplied_via TEXT,
  extraction_method TEXT,
  content_version TEXT,
  provenance_relation TEXT,
  source_text_id TEXT,
  library_item_id TEXT,
  recorded_at TEXT NOT NULL,
  CHECK(response_sha256 IS NULL OR (length(response_sha256)=64 AND response_sha256 NOT GLOB '*[^0-9a-f]*')),
  CHECK(content_sha256 IS NULL OR (length(content_sha256)=64 AND content_sha256 NOT GLOB '*[^0-9a-f]*'))
);

CREATE INDEX IF NOT EXISTS idx_work_provenance_work_id
ON work_provenance(work_id, provenance_id);

CREATE TABLE IF NOT EXISTS work_resolution_cache (
  work_id TEXT PRIMARY KEY REFERENCES works(work_id) ON DELETE CASCADE,
  identity_state TEXT NOT NULL CHECK(identity_state IN ('resolved_strong_declared','resolved_strong_discovered')),
  identity_scheme TEXT NOT NULL,
  identity_value TEXT NOT NULL,
  identity_class TEXT NOT NULL CHECK(identity_class IN ('global','authority_local')),
  resolution_basis TEXT,
  resolved_identifier_type TEXT,
  resolved_identifier_value TEXT,
  resolved_identifier_via TEXT,
  checked_at TEXT,
  matched_title TEXT,
  matched_year INTEGER,
  matched_venue TEXT,
  matched_volume TEXT,
  matched_issue TEXT,
  matched_page TEXT,
  matched_publisher TEXT,
  matched_url TEXT,
  via TEXT,
  retracted INTEGER NOT NULL DEFAULT 0 CHECK(retracted IN (0,1)),
  retraction_status TEXT,
  retraction_checked_via TEXT,
  oa_status TEXT,
  fulltext_exists TEXT,
  evidence_via TEXT,
  evidence_abstract TEXT,
  evidence_work_type TEXT,
  availability_status TEXT,
  availability_scope TEXT,
  availability_observed_by TEXT,
  evidence_sha256 TEXT NOT NULL CHECK(
    length(evidence_sha256) = 64 AND evidence_sha256 NOT GLOB '*[^0-9a-f]*'
  ),
  coordinate_identity_proof_present INTEGER NOT NULL CHECK(coordinate_identity_proof_present IN (0,1)),
  title_discrepancy_present INTEGER NOT NULL CHECK(typeof(title_discrepancy_present)='integer' AND title_discrepancy_present IN (0,1)),
  selected_metadata_receipt_qualified INTEGER NOT NULL CHECK(typeof(selected_metadata_receipt_qualified)='integer' AND selected_metadata_receipt_qualified IN (0,1)),
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS work_resolution_authors (
  work_id TEXT NOT NULL REFERENCES work_resolution_cache(work_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
  name TEXT NOT NULL,
  given TEXT,
  family TEXT,
  particle TEXT,
  suffix TEXT,
  literal TEXT,
  orcid TEXT,
  PRIMARY KEY(work_id, ordinal)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_selected_metadata_receipts (
  work_id TEXT PRIMARY KEY REFERENCES work_resolution_cache(work_id) ON DELETE CASCADE,
  version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version=1),
  provider TEXT NOT NULL CHECK(length(provider)>0 AND instr(provider,char(0))=0),
  record_scheme TEXT NOT NULL CHECK(length(record_scheme)>0 AND instr(record_scheme,char(0))=0),
  record_value TEXT NOT NULL CHECK(length(record_value)>0 AND instr(record_value,char(0))=0),
  selected_title TEXT CHECK(selected_title IS NULL OR instr(selected_title,char(0))=0),
  author_source_field TEXT NOT NULL CHECK(length(author_source_field)>0 AND instr(author_source_field,char(0))=0),
  author_array_present INTEGER NOT NULL CHECK(typeof(author_array_present)='integer' AND author_array_present IN (0,1)),
  author_item_count INTEGER CHECK(
    (author_array_present=0 AND author_item_count IS NULL)
    OR (author_array_present=1 AND typeof(author_item_count)='integer' AND author_item_count>=0)
  ),
  projection_lossless INTEGER NOT NULL CHECK(typeof(projection_lossless)='integer' AND projection_lossless IN (0,1)),
  order_preserved INTEGER NOT NULL CHECK(typeof(order_preserved)='integer' AND order_preserved IN (0,1))
);

CREATE TABLE IF NOT EXISTS work_resolution_selected_metadata_identifiers (
  work_id TEXT NOT NULL REFERENCES work_resolution_selected_metadata_receipts(work_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  scheme TEXT NOT NULL CHECK(length(scheme)>0 AND instr(scheme,char(0))=0),
  value TEXT NOT NULL CHECK(length(value)>0 AND instr(value,char(0))=0),
  PRIMARY KEY(work_id,ordinal)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_selected_metadata_authors (
  work_id TEXT NOT NULL REFERENCES work_resolution_selected_metadata_receipts(work_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  source_index INTEGER NOT NULL CHECK(typeof(source_index)='integer' AND source_index>=0),
  name TEXT NOT NULL CHECK(length(trim(name))>0 AND instr(name,char(0))=0),
  given TEXT CHECK(given IS NULL OR (length(given)>0 AND instr(given,char(0))=0)),
  family TEXT CHECK(family IS NULL OR (length(family)>0 AND instr(family,char(0))=0)),
  particle TEXT CHECK(particle IS NULL OR (length(particle)>0 AND instr(particle,char(0))=0)),
  suffix TEXT CHECK(suffix IS NULL OR (length(suffix)>0 AND instr(suffix,char(0))=0)),
  literal TEXT CHECK(literal IS NULL OR (length(literal)>0 AND instr(literal,char(0))=0)),
  orcid TEXT CHECK(orcid IS NULL OR (length(orcid)>0 AND instr(orcid,char(0))=0)),
  PRIMARY KEY(work_id,ordinal), UNIQUE(work_id,source_index)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_selected_metadata_venue_variants (
  work_id TEXT NOT NULL REFERENCES work_resolution_selected_metadata_receipts(work_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  metadata_field TEXT NOT NULL CHECK(length(metadata_field)>0 AND instr(metadata_field,char(0))=0),
  source_field TEXT NOT NULL CHECK(length(source_field)>0 AND instr(source_field,char(0))=0),
  value TEXT NOT NULL CHECK(length(trim(value))>0 AND instr(value,char(0))=0),
  PRIMARY KEY(work_id,ordinal)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_identifiers (
  work_id TEXT NOT NULL REFERENCES work_resolution_cache(work_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
  scheme TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY(work_id, ordinal),
  UNIQUE(work_id, scheme, value)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_title_aliases (
  work_id TEXT NOT NULL REFERENCES work_resolution_cache(work_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  title TEXT NOT NULL CHECK(typeof(title)='text' AND length(trim(title))>0 AND instr(title,char(0))=0),
  provider TEXT NOT NULL CHECK(provider IN ('crossref','pubmed','europepmc','openalex')),
  provider_record_id TEXT NOT NULL CHECK(typeof(provider_record_id)='text' AND length(trim(provider_record_id))>0 AND instr(provider_record_id,char(0))=0),
  identifier_scheme TEXT NOT NULL CHECK(typeof(identifier_scheme)='text' AND length(trim(identifier_scheme))>0 AND identifier_scheme=lower(identifier_scheme) AND instr(identifier_scheme,char(0))=0),
  identifier_value TEXT NOT NULL CHECK(typeof(identifier_value)='text' AND length(trim(identifier_value))>0 AND instr(identifier_value,char(0))=0),
  source_field TEXT NOT NULL CHECK(typeof(source_field)='text' AND length(trim(source_field))>0 AND instr(source_field,char(0))=0),
  PRIMARY KEY(work_id,ordinal)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_title_discrepancy (
  work_id TEXT PRIMARY KEY REFERENCES work_resolution_cache(work_id) ON DELETE CASCADE,
  version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version=1),
  kind TEXT NOT NULL CHECK(kind IN ('probable_translation','same_language_discrepancy','language_undetermined')),
  reason TEXT NOT NULL CHECK(reason IN ('different_title_languages','record_title_in_cited_language','language_uncertain')),
  input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64 AND input_sha256 NOT GLOB '*[^0-9a-f]*'),
  method_engine TEXT NOT NULL CHECK(method_engine='lingua-language-detector'),
  method_version TEXT NOT NULL CHECK(method_version='2.2.0'),
  method_policy TEXT NOT NULL CHECK(method_policy='title-language/v1'),
  method_accuracy TEXT NOT NULL CHECK(method_accuracy='high'),
  method_languages TEXT NOT NULL CHECK(method_languages='en,de,fr,es,it,pt,nl'),
  method_min_relative_distance REAL NOT NULL CHECK(method_min_relative_distance=0.2),
  method_min_confidence REAL NOT NULL CHECK(method_min_confidence=0.65),
  method_min_margin REAL NOT NULL CHECK(method_min_margin=0.2),
  method_min_letters INTEGER NOT NULL CHECK(typeof(method_min_letters)='integer' AND method_min_letters=8),
  cited_title TEXT NOT NULL CHECK(typeof(cited_title)='text' AND instr(cited_title,char(0))=0),
  cited_language TEXT CHECK(cited_language IS NULL OR cited_language IN ('en','de','fr','es','it','pt','nl')),
  cited_candidate_language TEXT CHECK(cited_candidate_language IS NULL OR cited_candidate_language IN ('en','de','fr','es','it','pt','nl')),
  cited_confidence REAL CHECK(cited_confidence IS NULL OR (typeof(cited_confidence)='real' AND cited_confidence BETWEEN 0.0 AND 1.0)),
  cited_runner_up_confidence REAL CHECK(cited_runner_up_confidence IS NULL OR (typeof(cited_runner_up_confidence)='real' AND cited_runner_up_confidence BETWEEN 0.0 AND 1.0)),
  cited_reason TEXT NOT NULL CHECK(cited_reason IN ('detected','too_short','ambiguous','no_signal')),
  record_count INTEGER NOT NULL CHECK(typeof(record_count)='integer' AND record_count>=1),
  dto_sha256 TEXT NOT NULL CHECK(length(dto_sha256)=64 AND dto_sha256 NOT GLOB '*[^0-9a-f]*'),
  CHECK((cited_confidence IS NULL AND cited_runner_up_confidence IS NULL)
     OR (cited_confidence IS NOT NULL AND cited_runner_up_confidence IS NOT NULL))
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_title_discrepancy_records (
  work_id TEXT NOT NULL REFERENCES work_resolution_title_discrepancy(work_id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  origin TEXT NOT NULL CHECK(origin IN ('canonical','alias')),
  title TEXT NOT NULL CHECK(typeof(title)='text' AND length(trim(title))>0 AND instr(title,char(0))=0),
  language TEXT CHECK(language IS NULL OR language IN ('en','de','fr','es','it','pt','nl')),
  candidate_language TEXT CHECK(candidate_language IS NULL OR candidate_language IN ('en','de','fr','es','it','pt','nl')),
  confidence REAL CHECK(confidence IS NULL OR (typeof(confidence)='real' AND confidence BETWEEN 0.0 AND 1.0)),
  runner_up_confidence REAL CHECK(runner_up_confidence IS NULL OR (typeof(runner_up_confidence)='real' AND runner_up_confidence BETWEEN 0.0 AND 1.0)),
  reason TEXT NOT NULL CHECK(reason IN ('detected','too_short','ambiguous','no_signal')),
  provider TEXT,
  provider_record_id TEXT,
  source_field TEXT,
  PRIMARY KEY(work_id,ordinal),
  CHECK((ordinal=0 AND origin='canonical') OR (ordinal>0 AND origin='alias')),
  CHECK((confidence IS NULL AND runner_up_confidence IS NULL)
     OR (confidence IS NOT NULL AND runner_up_confidence IS NOT NULL)),
  CHECK((origin='canonical' AND provider IS NULL AND provider_record_id IS NULL AND source_field IS NULL)
     OR (origin='alias' AND provider IS NOT NULL AND provider IN ('crossref','pubmed','europepmc','openalex')
         AND typeof(provider_record_id)='text' AND length(trim(provider_record_id))>0
         AND instr(provider_record_id,char(0))=0
         AND typeof(source_field)='text' AND length(trim(source_field))>0
         AND instr(source_field,char(0))=0))
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_links (
  work_id TEXT NOT NULL REFERENCES work_resolution_cache(work_id) ON DELETE CASCADE,
  link_kind TEXT NOT NULL CHECK(link_kind IN ('primary','auxiliary')),
  ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
  url TEXT NOT NULL,
  content_type TEXT,
  intended_application TEXT,
  availability TEXT,
  site TEXT,
  relation TEXT,
  version TEXT,
  content_version TEXT,
  license TEXT,
  title TEXT,
  source TEXT,
  discovered_via TEXT,
  identity_title TEXT,
  identity_year INTEGER,
  identity_provider TEXT,
  identity_provider_record_id TEXT,
  identity_source_confidence REAL,
  identity_canonical_host INTEGER,
  identity_document_relation TEXT,
  PRIMARY KEY(work_id, link_kind, ordinal)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_link_authors (
  work_id TEXT NOT NULL,
  link_kind TEXT NOT NULL,
  link_ordinal INTEGER NOT NULL,
  ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
  name TEXT NOT NULL,
  given TEXT,
  family TEXT,
  particle TEXT,
  suffix TEXT,
  literal TEXT,
  orcid TEXT,
  PRIMARY KEY(work_id, link_kind, link_ordinal, ordinal),
  FOREIGN KEY(work_id, link_kind, link_ordinal) REFERENCES work_resolution_links(work_id, link_kind, ordinal) ON DELETE CASCADE
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_resolution_link_identifiers (
  work_id TEXT NOT NULL,
  link_kind TEXT NOT NULL,
  link_ordinal INTEGER NOT NULL,
  scheme TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY(work_id, link_kind, link_ordinal, scheme),
  FOREIGN KEY(work_id, link_kind, link_ordinal) REFERENCES work_resolution_links(work_id, link_kind, ordinal) ON DELETE CASCADE
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS work_aliases (
  alias_key TEXT PRIMARY KEY,
  work_id TEXT NOT NULL REFERENCES works(work_id) ON DELETE CASCADE,
  alias_scheme TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_work_aliases_work_id
ON work_aliases(work_id);

CREATE TABLE IF NOT EXISTS library_items (
  library_item_id TEXT PRIMARY KEY,
  work_id TEXT NOT NULL REFERENCES works(work_id) ON DELETE CASCADE,
  stored_relpath TEXT NOT NULL UNIQUE,
  original_filename TEXT NOT NULL,
  file_format TEXT,
  supplied_by TEXT NOT NULL,
  supplied_via TEXT NOT NULL,
  moved_from_path TEXT,
  sha256 TEXT NOT NULL CHECK(
    length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'
  ),
  bytes_present INTEGER NOT NULL DEFAULT 1 CHECK(bytes_present IN (0,1)),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  CHECK (active IN (0,1))
);

CREATE INDEX IF NOT EXISTS idx_library_items_work_id
ON library_items(work_id);

CREATE TABLE IF NOT EXISTS parsed_texts (
  parsed_text_id TEXT PRIMARY KEY,
  work_id TEXT NOT NULL REFERENCES works(work_id) ON DELETE CASCADE,
  tier TEXT NOT NULL,
  origin TEXT NOT NULL,
  acquisition_mode TEXT NOT NULL,
  supplied_by TEXT NOT NULL,
  supplied_via TEXT NOT NULL,
  file_format TEXT,
  source_ref TEXT,
  stored_relpath TEXT NOT NULL UNIQUE,
  sha256 TEXT NOT NULL,
  char_count INTEGER NOT NULL,
  content_version TEXT,
  provenance_relation TEXT,
  extraction_method TEXT,
  preparation_version TEXT,
  preparation_before_chars INTEGER,
  preparation_after_chars INTEGER,
  mapping TEXT,
  match_signal TEXT,
  match_score REAL,
  identity_status TEXT,
  identity_note TEXT,
  library_item_id TEXT REFERENCES library_items(library_item_id),
  active INTEGER NOT NULL DEFAULT 1,
  missing INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  last_verified_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK (tier IN ('fulltext','abstract','web')),
  CHECK (active IN (0,1)),
  CHECK (missing IN (0,1))
);

CREATE INDEX IF NOT EXISTS idx_parsed_texts_work_id
ON parsed_texts(work_id);

CREATE INDEX IF NOT EXISTS idx_parsed_texts_lookup
ON parsed_texts(work_id, tier, active, missing);

CREATE TABLE IF NOT EXISTS parsed_text_extraction_flags (
  parsed_text_id TEXT NOT NULL REFERENCES parsed_texts(parsed_text_id) ON DELETE CASCADE,
  flag TEXT NOT NULL CHECK (flag = trim(flag) AND length(flag) > 0),
  PRIMARY KEY (parsed_text_id, flag)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS parsed_text_preparation_flags (
  parsed_text_id TEXT NOT NULL REFERENCES parsed_texts(parsed_text_id) ON DELETE CASCADE,
  flag TEXT NOT NULL CHECK (flag = trim(flag) AND length(flag) > 0),
  PRIMARY KEY (parsed_text_id, flag)
) WITHOUT ROWID;
"""

SCHEMA_SQL += "\n" + CACHE_COORDINATE_IDENTITY_PROOF_DDL
