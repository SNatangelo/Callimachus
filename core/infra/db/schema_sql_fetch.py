#!/usr/bin/env python3
# core/infra/db/schema_sql_fetch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DDL for Fetch attempt, trace and source-text tables."""

from __future__ import annotations

from itertools import combinations

# The closed codes of core.fetch.admission.identity_warnings.CODES, in their
# canonical order; a stored value is a non-empty subset joined in that order.
ACCEPTED_IDENTITY_WARNING_CODES = (
    "foreign_identifier", "replaces_matched_text",
    "resolve_identity_conflict", "suspected_fabricated",
)
ACCEPTED_IDENTITY_WARNING_VALUES = frozenset(
    ",".join(subset)
    for size in range(1, len(ACCEPTED_IDENTITY_WARNING_CODES) + 1)
    for subset in combinations(ACCEPTED_IDENTITY_WARNING_CODES, size)
)
ACCEPTED_IDENTITY_WARNINGS_SQL = "(" + ",".join(
    f"'{value}'" for value in sorted(ACCEPTED_IDENTITY_WARNING_VALUES)
) + ")"


SCHEMA_SQL_FETCH = """CREATE TABLE IF NOT EXISTS fetch_attempts (
  fetch_attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id) ON DELETE CASCADE,
  method TEXT,
  url TEXT,
  kind TEXT,
  final_url TEXT,
  status_code INTEGER,
  content_type TEXT,
  outcome TEXT NOT NULL,
  reason TEXT,
  origin TEXT,
  challenge_blocked INTEGER NOT NULL DEFAULT 0,
  paywalled INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fetch_attempts_ref_id
ON fetch_attempts(ref_id);

CREATE TABLE IF NOT EXISTS fetch_attempt_trace_states (
  fetch_attempt_id INTEGER PRIMARY KEY REFERENCES fetch_attempts(fetch_attempt_id) ON DELETE CASCADE,
  is_null INTEGER NOT NULL CHECK (is_null IN (0,1)),
  family TEXT CHECK (family IN ('execution','direct_text','provider_diagnostic','summary')),
  CHECK ((is_null = 1 AND family IS NULL) OR (is_null = 0 AND family IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS fetch_execution_traces (
  fetch_attempt_id INTEGER PRIMARY KEY REFERENCES fetch_attempt_trace_states(fetch_attempt_id) ON DELETE CASCADE,
  frozen_candidate_id INTEGER REFERENCES fetch_frozen_candidates(frozen_candidate_id) ON DELETE RESTRICT,
  frozen_candidate_id_present INTEGER NOT NULL CHECK (frozen_candidate_id_present IN (0,1)),
  queue_index INTEGER NOT NULL CHECK (queue_index >= 0),
  batch_index INTEGER NOT NULL CHECK (batch_index >= 0),
  method TEXT NOT NULL CHECK (length(method) > 0),
  url TEXT NOT NULL CHECK (length(url) > 0),
  kind TEXT NOT NULL CHECK (length(kind) > 0),
  outcome TEXT NOT NULL CHECK (length(outcome) > 0),
  stage TEXT, stage_present INTEGER NOT NULL CHECK (stage_present IN (0,1)),
  request TEXT, request_present INTEGER NOT NULL CHECK (request_present IN (0,1)),
  status INTEGER, status_present INTEGER NOT NULL CHECK (status_present IN (0,1)),
  final_url TEXT, final_url_present INTEGER NOT NULL CHECK (final_url_present IN (0,1)),
  content_type TEXT, content_type_present INTEGER NOT NULL CHECK (content_type_present IN (0,1)),
  headers_present INTEGER NOT NULL CHECK (headers_present IN (0,1)),
  headers_count INTEGER NOT NULL CHECK (headers_count >= 0),
  body_head TEXT, body_head_present INTEGER NOT NULL CHECK (body_head_present IN (0,1)),
  challenge_markers_present INTEGER NOT NULL CHECK (challenge_markers_present IN (0,1)),
  challenge_markers_count INTEGER NOT NULL CHECK (challenge_markers_count >= 0),
  cached_challenge INTEGER, cached_challenge_present INTEGER NOT NULL CHECK (cached_challenge_present IN (0,1)),
  reason TEXT, reason_present INTEGER NOT NULL CHECK (reason_present IN (0,1)),
  reason_code TEXT, reason_code_present INTEGER NOT NULL CHECK (reason_code_present IN (0,1)),
  chars INTEGER, chars_present INTEGER NOT NULL CHECK (chars_present IN (0,1)),
  extract_method TEXT, extract_method_present INTEGER NOT NULL CHECK (extract_method_present IN (0,1)),
  identity_extract_method TEXT, identity_extract_method_present INTEGER NOT NULL CHECK (identity_extract_method_present IN (0,1)),
  corroborate_signal TEXT, corroborate_signal_present INTEGER NOT NULL CHECK (corroborate_signal_present IN (0,1)),
  corroborate_score REAL, corroborate_score_present INTEGER NOT NULL CHECK (corroborate_score_present IN (0,1)),
  html_content_kind TEXT, html_content_kind_present INTEGER NOT NULL CHECK (html_content_kind_present IN (0,1)),
  has_pdf_link INTEGER, has_pdf_link_present INTEGER NOT NULL CHECK (has_pdf_link_present IN (0,1)),
  shell_reason TEXT, shell_reason_present INTEGER NOT NULL CHECK (shell_reason_present IN (0,1)),
  page_chars INTEGER, page_chars_present INTEGER NOT NULL CHECK (page_chars_present IN (0,1)),
  abstract_chars INTEGER, abstract_chars_present INTEGER NOT NULL CHECK (abstract_chars_present IN (0,1)),
  shell_markers_present INTEGER NOT NULL CHECK (shell_markers_present IN (0,1)),
  shell_markers_count INTEGER NOT NULL CHECK (shell_markers_count >= 0),
  parser_variants_present INTEGER NOT NULL CHECK (parser_variants_present IN (0,1)),
  parser_variants_count INTEGER NOT NULL CHECK (parser_variants_count >= 0),
  CHECK (request_present = 1 OR request IS NULL),
  CHECK (stage_present = 1 OR stage IS NULL),
  CHECK (stage IS NULL OR stage = 'candidate_generation'),
  CHECK ((frozen_candidate_id_present = 0 AND frozen_candidate_id IS NULL) OR
         (frozen_candidate_id_present = 1 AND frozen_candidate_id > 0)),
  CHECK (status_present = 1 OR status IS NULL),
  CHECK (status IS NULL OR status BETWEEN 100 AND 599),
  CHECK (final_url_present = 1 OR final_url IS NULL),
  CHECK (content_type_present = 1 OR content_type IS NULL),
  CHECK (body_head_present = 1 OR body_head IS NULL),
  CHECK ((cached_challenge_present = 0 AND cached_challenge IS NULL) OR
         (cached_challenge_present = 1 AND cached_challenge = 1)),
  CHECK (reason_present = 1 OR reason IS NULL),
  CHECK (reason_code_present = 1 OR reason_code IS NULL),
  CHECK ((chars_present = 0 AND chars IS NULL) OR (chars_present = 1 AND chars >= 0)),
  CHECK (extract_method_present = 1 OR extract_method IS NULL),
  CHECK (identity_extract_method_present = 1 OR identity_extract_method IS NULL),
  CHECK (corroborate_signal_present = 1 OR corroborate_signal IS NULL),
  CHECK (corroborate_score_present = 1 OR corroborate_score IS NULL),
  CHECK (html_content_kind_present = 1 OR html_content_kind IS NULL),
  CHECK ((has_pdf_link_present = 0 AND has_pdf_link IS NULL) OR
         (has_pdf_link_present = 1 AND has_pdf_link IN (0,1))),
  CHECK (shell_reason_present = 1 OR shell_reason IS NULL),
  CHECK ((page_chars_present = 0 AND page_chars IS NULL) OR (page_chars_present = 1 AND page_chars >= 0)),
  CHECK ((abstract_chars_present = 0 AND abstract_chars IS NULL) OR (abstract_chars_present = 1 AND abstract_chars >= 0)),
  CHECK (headers_present = 1 OR headers_count = 0),
  CHECK (challenge_markers_present = 1 OR challenge_markers_count = 0),
  CHECK (shell_markers_present = 1 OR shell_markers_count = 0),
  CHECK (parser_variants_present = 1 OR parser_variants_count = 0)
);

CREATE TABLE IF NOT EXISTS fetch_execution_headers (
  fetch_attempt_id INTEGER NOT NULL REFERENCES fetch_execution_traces(fetch_attempt_id) ON DELETE CASCADE,
  header_order INTEGER NOT NULL CHECK (header_order >= 0),
  name TEXT NOT NULL CHECK (length(name) > 0),
  value TEXT NOT NULL,
  PRIMARY KEY (fetch_attempt_id, header_order),
  UNIQUE (fetch_attempt_id, name)
);

CREATE TABLE IF NOT EXISTS fetch_execution_markers (
  fetch_attempt_id INTEGER NOT NULL REFERENCES fetch_execution_traces(fetch_attempt_id) ON DELETE CASCADE,
  marker_kind TEXT NOT NULL CHECK (marker_kind IN ('challenge','shell')),
  marker_order INTEGER NOT NULL CHECK (marker_order >= 0),
  marker TEXT NOT NULL CHECK (length(marker) > 0),
  PRIMARY KEY (fetch_attempt_id, marker_kind, marker_order),
  UNIQUE (fetch_attempt_id, marker_kind, marker)
);

CREATE TABLE IF NOT EXISTS fetch_execution_parser_variants (
  fetch_attempt_id INTEGER NOT NULL REFERENCES fetch_execution_traces(fetch_attempt_id) ON DELETE CASCADE,
  variant_order INTEGER NOT NULL CHECK (variant_order >= 0),
  variant_kind TEXT NOT NULL CHECK (variant_kind IN ('error','result')),
  method TEXT NOT NULL CHECK (length(method) > 0),
  quality_ok INTEGER CHECK (quality_ok IN (0,1)),
  chars INTEGER, chars_present INTEGER NOT NULL CHECK (chars_present IN (0,1)),
  alpha_ratio REAL, alpha_ratio_present INTEGER NOT NULL CHECK (alpha_ratio_present IN (0,1)),
  word_tokens INTEGER, word_tokens_present INTEGER NOT NULL CHECK (word_tokens_present IN (0,1)),
  error TEXT,
  identity_decision TEXT, identity_decision_present INTEGER NOT NULL CHECK (identity_decision_present IN (0,1)),
  identity_status TEXT, identity_status_present INTEGER NOT NULL CHECK (identity_status_present IN (0,1)),
  structure_flags_count INTEGER NOT NULL CHECK (structure_flags_count >= 0),
  PRIMARY KEY (fetch_attempt_id, variant_order),
  CHECK ((variant_kind = 'error' AND quality_ok IS NULL AND error IS NOT NULL AND
          chars_present = 0 AND alpha_ratio_present = 0 AND word_tokens_present = 0 AND
          identity_decision_present = 0 AND identity_status_present = 0 AND structure_flags_count = 0) OR
         (variant_kind = 'result' AND quality_ok IN (0,1))),
  CHECK ((chars_present = 0 AND chars IS NULL) OR (chars_present = 1 AND chars >= 0)),
  CHECK ((alpha_ratio_present = 0 AND alpha_ratio IS NULL) OR
         (alpha_ratio_present = 1 AND alpha_ratio BETWEEN 0.0 AND 1.0)),
  CHECK ((word_tokens_present = 0 AND word_tokens IS NULL) OR
         (word_tokens_present = 1 AND word_tokens >= 0)),
  CHECK (identity_decision_present = 1 OR identity_decision IS NULL),
  CHECK (identity_status_present = 1 OR identity_status IS NULL)
);

CREATE TABLE IF NOT EXISTS fetch_execution_parser_flags (
  fetch_attempt_id INTEGER NOT NULL,
  variant_order INTEGER NOT NULL,
  flag_order INTEGER NOT NULL CHECK (flag_order >= 0),
  flag TEXT NOT NULL CHECK (flag IN ('low_alpha_ratio','whitespace_bloat','fragmented_lines','repeated_line')),
  PRIMARY KEY (fetch_attempt_id, variant_order, flag_order),
  UNIQUE (fetch_attempt_id, variant_order, flag),
  FOREIGN KEY (fetch_attempt_id, variant_order)
    REFERENCES fetch_execution_parser_variants(fetch_attempt_id, variant_order) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fetch_direct_text_traces (
  fetch_attempt_id INTEGER PRIMARY KEY REFERENCES fetch_attempt_trace_states(fetch_attempt_id) ON DELETE CASCADE,
  subtype TEXT NOT NULL CHECK (subtype IN ('quality','stored','failed')),
  method TEXT NOT NULL CHECK (length(method) > 0),
  source_ref TEXT,
  chars INTEGER NOT NULL CHECK (chars >= 0),
  outcome TEXT NOT NULL CHECK (length(outcome) > 0),
  extract_method TEXT,
  identity_extract_method TEXT,
  identity_extract_method_present INTEGER NOT NULL CHECK (identity_extract_method_present IN (0,1)),
  reason TEXT,
  corroborate_signal TEXT,
  corroborate_score REAL,
  CHECK ((subtype = 'quality' AND outcome = 'quality_below_threshold' AND
          extract_method IS NULL AND identity_extract_method_present = 0 AND identity_extract_method IS NULL AND reason IS NULL AND corroborate_signal IS NULL AND corroborate_score IS NULL) OR
         (subtype = 'stored' AND outcome = 'stored' AND extract_method IS NOT NULL AND
          reason IS NULL AND corroborate_signal IS NULL AND corroborate_score IS NULL) OR
         (subtype = 'failed' AND outcome NOT IN ('stored','quality_below_threshold') AND extract_method IS NULL)),
  CHECK (identity_extract_method_present = 1 OR identity_extract_method IS NULL)
);

CREATE TABLE IF NOT EXISTS fetch_provider_diagnostic_traces (
  fetch_attempt_id INTEGER PRIMARY KEY REFERENCES fetch_attempt_trace_states(fetch_attempt_id) ON DELETE CASCADE,
  subtype TEXT NOT NULL CHECK (subtype IN ('direct','candidate')),
  provider TEXT,
  status TEXT NOT NULL CHECK (status IN ('partial','error')),
  error TEXT,
  reason TEXT,
  error_type TEXT CHECK (error_type IN (
    'resource_exhausted','auth','rate_limit','transient_server','http_error',
    'timeout','network','provider_error','invalid_provider_result'
  )),
  error_reason TEXT,
  retryable INTEGER CHECK (retryable IN (0,1)),
  http_status INTEGER CHECK (http_status IS NULL OR http_status BETWEEN 100 AND 599),
  item_count INTEGER,
  items_count INTEGER NOT NULL CHECK (items_count >= 0),
  CHECK ((subtype = 'direct' AND item_count IS NOT NULL AND item_count = items_count) OR
         (subtype = 'candidate' AND item_count IS NULL))
);

CREATE TABLE IF NOT EXISTS fetch_provider_direct_items (
  fetch_attempt_id INTEGER NOT NULL REFERENCES fetch_provider_diagnostic_traces(fetch_attempt_id) ON DELETE CASCADE,
  item_order INTEGER NOT NULL CHECK (item_order >= 0),
  method TEXT,
  source_ref TEXT,
  extract_method TEXT,
  candidate_key TEXT,
  discovery_reason TEXT,
  chars INTEGER NOT NULL CHECK (chars >= 0),
  PRIMARY KEY (fetch_attempt_id, item_order)
);

CREATE TABLE IF NOT EXISTS fetch_provider_candidate_items (
  fetch_attempt_id INTEGER NOT NULL REFERENCES fetch_provider_diagnostic_traces(fetch_attempt_id) ON DELETE CASCADE,
  item_order INTEGER NOT NULL CHECK (item_order >= 0),
  method TEXT,
  url TEXT,
  kind TEXT,
  candidate_key TEXT,
  discovery_reason TEXT,
  fallback_stage TEXT,
  PRIMARY KEY (fetch_attempt_id, item_order)
);

CREATE TABLE IF NOT EXISTS source_texts (
  source_text_id TEXT PRIMARY KEY,
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id) ON DELETE CASCADE,
  identity_key TEXT NOT NULL,
  tier TEXT NOT NULL CHECK (tier IN ('fulltext','abstract','web')),
  origin TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  char_count INTEGER NOT NULL,
  source_ref TEXT,
  mapping TEXT,
  match_signal TEXT,
  match_score REAL,
  identity_status TEXT,
  identity_note TEXT,
    content_version TEXT,
    provenance_relation TEXT,
    supplied_by TEXT,
    supplied_via TEXT,
    file_format TEXT,
    extraction_method TEXT,
    arxiv_version_json TEXT,
  -- Text reused from the cross-run Library: the marker and the Library row's
  -- last_verified_at are stored together or not at all.
  library_reused INTEGER NOT NULL DEFAULT 0 CHECK(typeof(library_reused)='integer' AND library_reused IN (0,1)),
  library_checked_at TEXT,
  -- When the user supplied a Library-reused text (the Library row's creation
  -- instant); only meaningful, and only stored, for a reused row.
  library_user_supplied_at TEXT,
  -- Why the cross-run Library could not record this text: the reference has
  -- no stable identity, or its identity conflicts with a Library work. NULL
  -- means no refusal was recorded (the Library took the text, the text is a
  -- Library reuse, or the run stopped before the Library write); it does not
  -- by itself prove that the Library holds the text.
  library_skip_reason TEXT CHECK (library_skip_reason IS NULL OR library_skip_reason IN ('no_stable_identity','identity_conflict','identity_warning_accepted')),
  -- Identity warnings the user explicitly accepted when supplying this text
  -- (comma-separated closed codes, core.fetch.admission.identity_warnings);
  -- only a text the user supplied and attested carries them.
  accepted_identity_warnings TEXT,
  recorded_at TEXT NOT NULL,
  CHECK (accepted_identity_warnings IS NULL OR (
    identity_status = 'operator_attested'
    AND length(accepted_identity_warnings) > 0
    AND accepted_identity_warnings IN __ACCEPTED_IDENTITY_WARNINGS__
  )),
  CHECK (
    (library_reused = 0 AND library_checked_at IS NULL)
    OR (library_reused = 1 AND library_checked_at IS NOT NULL AND length(trim(library_checked_at)) > 0)
  ),
  CHECK (library_user_supplied_at IS NULL OR (library_reused = 1 AND length(trim(library_user_supplied_at)) > 0)),
  CHECK (library_skip_reason IS NULL OR library_reused = 0)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_source_texts_path
ON source_texts(stored_path);

CREATE INDEX IF NOT EXISTS idx_source_texts_ref_id
ON source_texts(ref_id);

CREATE TABLE IF NOT EXISTS source_text_extraction_flag_states (
  source_text_id TEXT PRIMARY KEY REFERENCES source_texts(source_text_id) ON DELETE CASCADE,
  is_null INTEGER NOT NULL CHECK (is_null IN (0,1)),
  flag_count INTEGER NOT NULL CHECK (flag_count >= 0),
  CHECK (is_null = 0 OR flag_count = 0)
);

CREATE TABLE IF NOT EXISTS source_text_extraction_flags (
  source_text_id TEXT NOT NULL REFERENCES source_text_extraction_flag_states(source_text_id) ON DELETE CASCADE,
  flag TEXT NOT NULL CHECK (flag IN ('low_alpha_ratio','whitespace_bloat','fragmented_lines','repeated_line')),
  PRIMARY KEY (source_text_id, flag)
);

CREATE TABLE IF NOT EXISTS source_text_materialization_intents (
  intent_id TEXT PRIMARY KEY,
  source_text_id TEXT NOT NULL,
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id) ON DELETE CASCADE,
  identity_key TEXT NOT NULL,
  tier TEXT NOT NULL CHECK (tier IN ('fulltext','abstract','web')),
  origin TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  sha256 TEXT NOT NULL CHECK(length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
  char_count INTEGER NOT NULL CHECK(char_count >= 0),
  source_ref TEXT, mapping TEXT, match_signal TEXT, match_score REAL,
  identity_status TEXT, identity_note TEXT, content_version TEXT,
  provenance_relation TEXT, supplied_by TEXT, supplied_via TEXT,
  file_format TEXT, extraction_method TEXT, arxiv_version_json TEXT,
  library_reused INTEGER NOT NULL DEFAULT 0 CHECK(typeof(library_reused)='integer' AND library_reused IN (0,1)),
  library_checked_at TEXT,
  library_user_supplied_at TEXT,
  library_skip_reason TEXT CHECK (library_skip_reason IS NULL OR library_skip_reason IN ('no_stable_identity','identity_conflict','identity_warning_accepted')),
  accepted_identity_warnings TEXT,
  prepared_at TEXT NOT NULL,
  CHECK (accepted_identity_warnings IS NULL OR (
    identity_status = 'operator_attested'
    AND length(accepted_identity_warnings) > 0
    AND accepted_identity_warnings IN __ACCEPTED_IDENTITY_WARNINGS__
  )),
  CHECK (
    (library_reused = 0 AND library_checked_at IS NULL)
    OR (library_reused = 1 AND library_checked_at IS NOT NULL AND length(trim(library_checked_at)) > 0)
  ),
  CHECK (library_user_supplied_at IS NULL OR (library_reused = 1 AND length(trim(library_user_supplied_at)) > 0)),
  CHECK (library_skip_reason IS NULL OR library_reused = 0)
);
CREATE TABLE IF NOT EXISTS source_text_materialization_intent_flag_states (
  intent_id TEXT PRIMARY KEY REFERENCES source_text_materialization_intents(intent_id) ON DELETE CASCADE,
  is_null INTEGER NOT NULL CHECK(is_null IN (0,1)),
  flag_count INTEGER NOT NULL CHECK(flag_count >= 0),
  CHECK(is_null = 0 OR flag_count = 0)
);
CREATE TABLE IF NOT EXISTS source_text_materialization_intent_flags (
  intent_id TEXT NOT NULL REFERENCES source_text_materialization_intent_flag_states(intent_id) ON DELETE CASCADE,
  flag TEXT NOT NULL CHECK(flag IN ('low_alpha_ratio','whitespace_bloat','fragmented_lines','repeated_line')),
  PRIMARY KEY(intent_id, flag)
);
CREATE TABLE IF NOT EXISTS source_text_materialization_outcomes (
  intent_id TEXT PRIMARY KEY REFERENCES source_text_materialization_intents(intent_id) ON DELETE CASCADE,
  outcome TEXT NOT NULL CHECK(outcome IN ('registered','file_missing','file_hash_mismatch','file_not_regular','file_not_utf8','char_count_mismatch','file_invalid_path')),
  recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_text_materialization_invalidations (
  invalidation_id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_text_id TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  tier TEXT NOT NULL,
  origin TEXT NOT NULL,
  stored_path TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  char_count INTEGER NOT NULL,
  reason TEXT NOT NULL CHECK(reason IN ('file_missing','file_hash_mismatch','file_not_regular','file_not_utf8','char_count_mismatch','file_invalid_path')),
  recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS unreadable_sources (
  unreadable_source_id INTEGER PRIMARY KEY AUTOINCREMENT,
  ref_id TEXT REFERENCES operational_references(ref_id) ON DELETE SET NULL,
  ref_number INTEGER,
  kept_path TEXT,
  source_ref TEXT,
  origin TEXT NOT NULL,
  supplied_by TEXT,
  reason TEXT NOT NULL,
  ocr_status TEXT NOT NULL DEFAULT 'pending' CHECK (ocr_status IN ('pending','done')),
  ocr_method TEXT,
  recorded_at TEXT NOT NULL,
  resolved_at TEXT
);

"""

SCHEMA_SQL_FETCH = SCHEMA_SQL_FETCH.replace("__ACCEPTED_IDENTITY_WARNINGS__", ACCEPTED_IDENTITY_WARNINGS_SQL)
