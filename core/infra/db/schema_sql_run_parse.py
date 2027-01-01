#!/usr/bin/env python3
# core/infra/db/schema_sql_run_parse.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DDL for run sessions, settings, phase events and parse tables."""

from __future__ import annotations

from .execution_assurance_storage import EXECUTION_ASSURANCE_DDL
from .ingest_setting_storage import INGEST_SETTING_DDL
from .verify_setting_storage import VERIFY_SETTING_DDL


SCHEMA_SQL_RUN_PARSE = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run (
  run_id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active','paused','interrupted','completed','failed','abandoned')),
  phase TEXT NOT NULL CHECK (phase IN ('parse','resolve','resolve_repair','fetch','gaps','style','verify','web_research','report','done')),
  input_path TEXT NOT NULL,
  input_sha256 TEXT NOT NULL,
  accuracy TEXT NOT NULL,
  style TEXT,
  model_id TEXT,
  http_profile TEXT,
  challenge_mode TEXT,
  fixture_fingerprint TEXT NOT NULL,
  parent_run_id TEXT,
  run_origin TEXT NOT NULL DEFAULT 'fresh'
);

CREATE TABLE IF NOT EXISTS completed_remediation_provenance (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  parent_run_id TEXT NOT NULL CHECK(length(parent_run_id)>0 AND instr(parent_run_id,char(0))=0),
  parent_input_sha256 TEXT NOT NULL CHECK(length(parent_input_sha256)=64 AND parent_input_sha256 NOT GLOB '*[^0-9a-f]*'),
  parent_report_sha256 TEXT NOT NULL CHECK(length(parent_report_sha256)=64 AND parent_report_sha256 NOT GLOB '*[^0-9a-f]*'),
  parent_journal_sha256 TEXT NOT NULL CHECK(length(parent_journal_sha256)=64 AND parent_journal_sha256 NOT GLOB '*[^0-9a-f]*'),
  source_inventory_sha256 TEXT NOT NULL CHECK(length(source_inventory_sha256)=64 AND source_inventory_sha256 NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL CHECK(length(created_at)>0 AND instr(created_at,char(0))=0)
);
CREATE TRIGGER IF NOT EXISTS completed_remediation_provenance_no_update
BEFORE UPDATE ON completed_remediation_provenance
BEGIN SELECT RAISE(ABORT, 'completed remediation provenance is write-once'); END;
CREATE TRIGGER IF NOT EXISTS completed_remediation_provenance_no_delete
BEFORE DELETE ON completed_remediation_provenance
BEGIN SELECT RAISE(ABORT, 'completed remediation provenance is write-once'); END;

CREATE TABLE IF NOT EXISTS run_sessions (
  session_id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  heartbeat_at TEXT NOT NULL,
  ended_at TEXT,
  status TEXT NOT NULL CHECK (status IN ('active','completed','interrupted','failed')),
  pid INTEGER,
  host TEXT
);

""" + EXECUTION_ASSURANCE_DDL + VERIFY_SETTING_DDL + INGEST_SETTING_DDL + """
CREATE TABLE IF NOT EXISTS run_runtime_settings (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1),
 mailto_present INTEGER NOT NULL DEFAULT 0 CHECK(mailto_present IN(0,1)), mailto TEXT,
 max_retries_present INTEGER NOT NULL DEFAULT 0 CHECK(max_retries_present IN(0,1)), max_retries INTEGER CHECK(max_retries IS NULL OR (typeof(max_retries)='integer' AND max_retries>=0)),
 fetch_workers_present INTEGER NOT NULL DEFAULT 0 CHECK(fetch_workers_present IN(0,1)), fetch_workers INTEGER CHECK(fetch_workers IS NULL OR (typeof(fetch_workers)='integer' AND fetch_workers>=0)),
 no_fetch_present INTEGER NOT NULL DEFAULT 0 CHECK(no_fetch_present IN(0,1)), no_fetch INTEGER CHECK(no_fetch IN(0,1)),
 references_only_present INTEGER NOT NULL DEFAULT 0 CHECK(references_only_present IN(0,1)), references_only INTEGER CHECK(references_only IN(0,1)),
 verify_backends_present INTEGER NOT NULL DEFAULT 0 CHECK(verify_backends_present IN(0,1)), verify_backends TEXT,
 autonomous_present INTEGER NOT NULL DEFAULT 0 CHECK(autonomous_present IN(0,1)), autonomous INTEGER CHECK(autonomous IN(0,1)),
 ocr_lang_present INTEGER NOT NULL DEFAULT 0 CHECK(ocr_lang_present IN(0,1)), ocr_lang TEXT,
 fetch_paused_present INTEGER NOT NULL DEFAULT 0 CHECK(fetch_paused_present IN(0,1)), fetch_paused INTEGER CHECK(fetch_paused IN(0,1)),
 auto_fetch_attempted_present INTEGER NOT NULL DEFAULT 0 CHECK(auto_fetch_attempted_present IN(0,1)), auto_fetch_attempted INTEGER CHECK(auto_fetch_attempted IN(0,1)),
 style_confidence_present INTEGER NOT NULL DEFAULT 0 CHECK(style_confidence_present IN(0,1)), style_confidence TEXT,
 style_present INTEGER NOT NULL DEFAULT 0 CHECK(style_present IN(0,1)), style TEXT,
 debug_mode_present INTEGER NOT NULL DEFAULT 0 CHECK(debug_mode_present IN(0,1)), debug_mode INTEGER CHECK(debug_mode IN(0,1)),
 manual_review_present INTEGER NOT NULL DEFAULT 0 CHECK(manual_review_present IN(0,1)), manual_review INTEGER CHECK(manual_review IN(0,1)),
 parse_review_paused_present INTEGER NOT NULL DEFAULT 0 CHECK(parse_review_paused_present IN(0,1)), parse_review_paused INTEGER CHECK(parse_review_paused IN(0,1)),
 verify_table_citations_present INTEGER NOT NULL DEFAULT 0 CHECK(verify_table_citations_present IN(0,1)), verify_table_citations INTEGER CHECK(verify_table_citations IN(0,1)),
 verify_semantic_contract_present INTEGER NOT NULL DEFAULT 0 CHECK(verify_semantic_contract_present IN(0,1)), verify_semantic_contract TEXT CHECK(verify_semantic_contract IS NULL OR length(trim(verify_semantic_contract))>0),
 debug_labels_present INTEGER NOT NULL DEFAULT 0 CHECK(debug_labels_present IN(0,1)), debug_labels_count INTEGER NOT NULL DEFAULT 0 CHECK(typeof(debug_labels_count)='integer' AND debug_labels_count>=0),
 manual_review_ref_numbers_present INTEGER NOT NULL DEFAULT 0 CHECK(manual_review_ref_numbers_present IN(0,1)), manual_review_ref_numbers_count INTEGER NOT NULL DEFAULT 0 CHECK(typeof(manual_review_ref_numbers_count)='integer' AND manual_review_ref_numbers_count>=0),
 CHECK(mailto_present=1 OR mailto IS NULL),
 CHECK((max_retries_present=0 AND max_retries IS NULL) OR (max_retries_present=1 AND max_retries IS NOT NULL)),
 CHECK(fetch_workers_present=1 OR fetch_workers IS NULL),
 CHECK((no_fetch_present=0 AND no_fetch IS NULL) OR (no_fetch_present=1 AND no_fetch IS NOT NULL)),
 CHECK((references_only_present=0 AND references_only IS NULL) OR (references_only_present=1 AND references_only IS NOT NULL)),
 CHECK(verify_backends_present=1 OR verify_backends IS NULL),
 CHECK((autonomous_present=0 AND autonomous IS NULL) OR (autonomous_present=1 AND autonomous IS NOT NULL)),
 CHECK(ocr_lang_present=1 OR ocr_lang IS NULL),
 CHECK((fetch_paused_present=0 AND fetch_paused IS NULL) OR (fetch_paused_present=1 AND fetch_paused IS NOT NULL)),
 CHECK((auto_fetch_attempted_present=0 AND auto_fetch_attempted IS NULL) OR (auto_fetch_attempted_present=1 AND auto_fetch_attempted IS NOT NULL)),
 CHECK(style_confidence_present=1 OR style_confidence IS NULL),
 CHECK(style_present=1 OR style IS NULL),
 CHECK((debug_mode_present=0 AND debug_mode IS NULL) OR (debug_mode_present=1 AND debug_mode IS NOT NULL)),
 CHECK((manual_review_present=0 AND manual_review IS NULL) OR (manual_review_present=1 AND manual_review IS NOT NULL)),
 CHECK((parse_review_paused_present=0 AND parse_review_paused IS NULL) OR (parse_review_paused_present=1 AND parse_review_paused IS NOT NULL)),
 CHECK((verify_table_citations_present=0 AND verify_table_citations IS NULL) OR (verify_table_citations_present=1 AND verify_table_citations IS NOT NULL)),
 CHECK((verify_semantic_contract_present=0 AND verify_semantic_contract IS NULL) OR (verify_semantic_contract_present=1 AND verify_semantic_contract IS NOT NULL)),
 CHECK(debug_labels_present=1 OR debug_labels_count=0),
 CHECK(manual_review_ref_numbers_present=1 OR manual_review_ref_numbers_count=0)
);
INSERT OR IGNORE INTO run_runtime_settings(singleton) VALUES(1);
CREATE TABLE IF NOT EXISTS run_runtime_debug_labels (
 label_order INTEGER PRIMARY KEY CHECK(typeof(label_order)='integer' AND label_order>=0), value TEXT NOT NULL CHECK(length(value)>0 AND instr(value,char(0))=0)
);
CREATE TABLE IF NOT EXISTS run_runtime_manual_review_ref_numbers (
 ref_number INTEGER PRIMARY KEY CHECK(typeof(ref_number)='integer' AND ref_number>0)
);
CREATE TABLE IF NOT EXISTS run_config_snapshot (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), snapshot_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS phase_events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  phase TEXT NOT NULL,
  event_type TEXT NOT NULL CHECK (event_type IN ('enter','exit','pause','resume','fail','done')),
  created_at TEXT NOT NULL,
  session_id TEXT REFERENCES run_sessions(session_id),
  detail_kind TEXT NOT NULL CHECK (detail_kind IN ('none','session_created','session_resumed','pause','restart','gate_failure','frozen_fork')),
  CHECK (
    (detail_kind='none' AND event_type IN ('enter','exit','fail','done'))
    OR (detail_kind='session_created' AND event_type='enter' AND session_id IS NOT NULL)
    OR (detail_kind='session_resumed' AND event_type='resume' AND session_id IS NOT NULL)
    OR (detail_kind='pause' AND event_type='pause')
    OR (detail_kind='restart' AND phase IN ('parse','resolve') AND event_type='resume' AND session_id IS NULL)
    OR (detail_kind='gate_failure' AND event_type='fail')
    OR (detail_kind='frozen_fork' AND phase IN ('fetch','verify') AND event_type='enter' AND session_id IS NULL)
  )
);

CREATE TABLE IF NOT EXISTS phase_event_session_created (
  event_id INTEGER PRIMARY KEY REFERENCES phase_events(event_id),
  created_via TEXT NOT NULL CHECK (created_via='core.run')
);
CREATE TABLE IF NOT EXISTS phase_event_session_resumed (
  event_id INTEGER PRIMARY KEY REFERENCES phase_events(event_id),
  resumed_via TEXT NOT NULL CHECK (resumed_via='core.run')
);
CREATE TABLE IF NOT EXISTS phase_event_pause (
  event_id INTEGER PRIMARY KEY REFERENCES phase_events(event_id),
  slot TEXT NOT NULL CHECK (slot IN ('fetch','research','verify','parse_review')),
  pending_tasks INTEGER NOT NULL CHECK (typeof(pending_tasks)='integer' AND pending_tasks>=0)
);
CREATE TABLE IF NOT EXISTS phase_event_restart (
  event_id INTEGER PRIMARY KEY REFERENCES phase_events(event_id),
  restart_reason TEXT NOT NULL CHECK (length(trim(restart_reason))>0)
);
CREATE TABLE IF NOT EXISTS phase_event_gate_failure (
  event_id INTEGER PRIMARY KEY REFERENCES phase_events(event_id),
  reason TEXT NOT NULL CHECK (reason='gate_failed')
);
CREATE TABLE IF NOT EXISTS phase_event_frozen_fork (
  event_id INTEGER PRIMARY KEY REFERENCES phase_events(event_id),
  run_origin TEXT NOT NULL CHECK (run_origin IN (
    'forked_from_frozen_fetch','forked_from_completed_verify',
    'forked_from_reference_only'
  )),
  parent_run_id TEXT NOT NULL CHECK (length(trim(parent_run_id))>0),
  source_inventory_sha256 TEXT NOT NULL CHECK (length(source_inventory_sha256)=64 AND source_inventory_sha256 NOT GLOB '*[^0123456789abcdef]*')
);

CREATE TABLE IF NOT EXISTS claims (
  claim_id TEXT PRIMARY KEY,
  sentence TEXT NOT NULL,
  context_window TEXT,
  marker_raw TEXT,
  claim_scope TEXT CHECK (
    claim_scope IS NULL OR claim_scope IN ('sentence', 'sentence_fragment')
  ),
  parser_sentence_index INTEGER CHECK (
    parser_sentence_index IS NULL OR (
      typeof(parser_sentence_index) = 'integer' AND parser_sentence_index >= 0
    )
  ),
  marker_group_index INTEGER CHECK (
    marker_group_index IS NULL OR (
      typeof(marker_group_index) = 'integer' AND marker_group_index >= 0
    )
  ),
  marker_group_count INTEGER CHECK (
    marker_group_count IS NULL OR (
      typeof(marker_group_count) = 'integer' AND marker_group_count > 0
    )
  ),
  marker_start INTEGER CHECK (
    marker_start IS NULL OR (typeof(marker_start) = 'integer' AND marker_start >= 0)
  ),
  marker_end INTEGER CHECK (
    marker_end IS NULL OR (typeof(marker_end) = 'integer' AND marker_end > 0)
  ),
  marker_display TEXT CHECK (
    marker_display IS NULL OR (
      typeof(marker_display) = 'text' AND marker_display <> ''
      AND marker_start IS NOT NULL AND marker_end IS NOT NULL
    )
  ),
  structural_provenance_json TEXT,
  claim_order INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS manuscript_text (
  singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
  content TEXT NOT NULL CHECK (length(content) > 0 AND instr(content, char(0)) = 0),
  sha256 TEXT NOT NULL CHECK (
    length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'
  ),
  char_count INTEGER NOT NULL CHECK (
    typeof(char_count) = 'integer' AND char_count > 0 AND char_count = length(content)
  )
);

-- How the manuscript text was obtained and read: the report shows the parser,
-- the citation mode, a machine-OCR'd input and suspect PDF extraction flags.
CREATE TABLE IF NOT EXISTS manuscript_extraction (
  singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
  format TEXT NOT NULL CHECK (length(format) > 0),
  citation_mode TEXT NOT NULL CHECK (length(citation_mode) > 0),
  parser_version TEXT NOT NULL CHECK (length(parser_version) > 0),
  ocr INTEGER NOT NULL CHECK (typeof(ocr) = 'integer' AND ocr IN (0, 1)),
  ocr_method TEXT CHECK (
    (ocr = 1 AND ocr_method IS NOT NULL AND length(ocr_method) > 0)
    OR (ocr = 0 AND ocr_method IS NULL)
  ),
  pdf_structure_flags_json TEXT NOT NULL CHECK (
    json_valid(pdf_structure_flags_json) AND json_type(pdf_structure_flags_json) = 'array'
  )
);

CREATE TABLE IF NOT EXISTS manuscript_identity (
  singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
  input_sha256 TEXT NOT NULL CHECK (
    length(input_sha256) > 0 AND instr(input_sha256, char(0)) = 0
  ),
  local_title TEXT,
  local_status TEXT NOT NULL CHECK (
    local_status IN ('validated_local', 'inferred_local', 'unknown')
  ),
  local_method TEXT NOT NULL CHECK (
    length(local_method) > 0 AND instr(local_method, char(0)) = 0
  ),
  metadata_title TEXT,
  layout_title TEXT,
  selected_identifier_scheme TEXT,
  selected_identifier_value TEXT,
  resolution_status TEXT NOT NULL CHECK (
    resolution_status IN ('not_attempted', 'resolved', 'not_found', 'unresolved', 'error', 'conflict')
  ),
  resolved_identifier_scheme TEXT,
  resolved_identifier_value TEXT,
  resolved_title TEXT,
  resolved_via TEXT,
  resolution_attempt_state TEXT NOT NULL DEFAULT 'attempts_not_produced' CHECK (
    resolution_attempt_state IN ('produced','attempts_not_produced')
  ),
  resolution_attempts_json TEXT,
  final_title TEXT,
  final_status TEXT NOT NULL CHECK (
    final_status IN ('validated_identifier', 'validated_local', 'inferred_local', 'unknown')
  ),
  final_method TEXT NOT NULL CHECK (
    length(final_method) > 0 AND instr(final_method, char(0)) = 0
  ),
  reason TEXT,
  resolved_at TEXT,
  CHECK (local_title IS NULL OR (length(trim(local_title)) > 0 AND instr(local_title, char(0)) = 0)),
  CHECK (metadata_title IS NULL OR (length(trim(metadata_title)) > 0 AND instr(metadata_title, char(0)) = 0)),
  CHECK (layout_title IS NULL OR (length(trim(layout_title)) > 0 AND instr(layout_title, char(0)) = 0)),
  CHECK (resolved_title IS NULL OR (length(trim(resolved_title)) > 0 AND instr(resolved_title, char(0)) = 0)),
  CHECK (final_title IS NULL OR (length(trim(final_title)) > 0 AND instr(final_title, char(0)) = 0)),
  CHECK ((local_status = 'unknown' AND local_title IS NULL) OR (local_status != 'unknown' AND local_title IS NOT NULL)),
  CHECK ((final_status = 'unknown' AND final_title IS NULL) OR (final_status != 'unknown' AND final_title IS NOT NULL)),
  CHECK (
    (selected_identifier_scheme IS NULL AND selected_identifier_value IS NULL)
    OR (selected_identifier_scheme IS NOT NULL AND selected_identifier_value IS NOT NULL)
  ),
  CHECK (
    (resolved_identifier_scheme IS NULL AND resolved_identifier_value IS NULL)
    OR (resolved_identifier_scheme IS NOT NULL AND resolved_identifier_value IS NOT NULL)
  ),
  CHECK (
    (resolution_attempt_state = 'produced' AND resolution_attempts_json IS NOT NULL)
    OR (resolution_attempt_state = 'attempts_not_produced' AND resolution_attempts_json IS NULL)
  )
);

CREATE TABLE IF NOT EXISTS manuscript_identity_identifiers (
  manuscript_singleton INTEGER NOT NULL DEFAULT 1
    REFERENCES manuscript_identity(singleton) ON DELETE CASCADE
    CHECK (manuscript_singleton = 1),
  identifier_order INTEGER NOT NULL CHECK (
    typeof(identifier_order) = 'integer' AND identifier_order >= 0
  ),
  scheme TEXT NOT NULL CHECK (scheme IN ('doi', 'pmid', 'isbn', 'url', 'arxiv_id')),
  value TEXT NOT NULL CHECK (length(trim(value)) > 0 AND instr(value, char(0)) = 0),
  source TEXT NOT NULL CHECK (length(trim(source)) > 0 AND instr(source, char(0)) = 0),
  PRIMARY KEY (manuscript_singleton, identifier_order),
  UNIQUE (manuscript_singleton, scheme, value)
);

CREATE TABLE IF NOT EXISTS claim_marker_members (
  claim_id TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
  member_order INTEGER NOT NULL CHECK (
    typeof(member_order) = 'integer' AND member_order >= 0
  ),
  marker_number INTEGER NOT NULL CHECK (typeof(marker_number) = 'integer'),
  PRIMARY KEY (claim_id, member_order)
);

CREATE TABLE IF NOT EXISTS reference_entries (
  ref_id TEXT PRIMARY KEY,
  ref_number INTEGER NOT NULL,
  raw_entry TEXT NOT NULL,
  title TEXT,
  doi TEXT,
  pmid TEXT,
  isbn TEXT,
  url TEXT,
  year INTEGER,
  ay_surname TEXT,
  ay_year INTEGER,
  ay_suffix TEXT,
  source_type TEXT,
  source_kind TEXT,
  indexability TEXT,
  source_type_confidence TEXT,
  -- The classifier's ordered evidence for source_type; Resolve reads it.
  source_type_evidence_json TEXT CHECK(
    source_type_evidence_json IS NULL OR
    (json_valid(source_type_evidence_json) AND json_type(source_type_evidence_json)='array')
  ),
  bibliographic_parse_json TEXT CHECK(
    bibliographic_parse_json IS NULL OR
    (json_valid(bibliographic_parse_json) AND json_type(bibliographic_parse_json)='object')
  )
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_reference_entries_ref_number
ON reference_entries(ref_number);

-- Cited coordinates are immutable Parse facts.  They remain distinct from
-- metadata returned by providers and each value retains its exact raw spans.
CREATE TABLE IF NOT EXISTS cited_bibliographic_coordinates (
  coordinate_id INTEGER PRIMARY KEY AUTOINCREMENT,
  ref_id TEXT NOT NULL REFERENCES reference_entries(ref_id) ON DELETE CASCADE,
  coordinate_kind TEXT NOT NULL CHECK(coordinate_kind IN (
    'container','repository','volume','issue','article_page_range','chapter_page_range',
    'elocator','article_number','article_locator'
  )),
  raw_value TEXT NOT NULL CHECK(length(raw_value)>0 AND instr(raw_value,char(0))=0),
  normalized_value TEXT NOT NULL CHECK(length(normalized_value)>0 AND instr(normalized_value,char(0))=0),
  rule_id TEXT NOT NULL CHECK(length(rule_id)>0 AND instr(rule_id,char(0))=0),
  extractor_version TEXT NOT NULL CHECK(extractor_version='cited-coordinates/v2'),
  UNIQUE(ref_id, coordinate_kind)
);
CREATE TABLE IF NOT EXISTS cited_bibliographic_coordinate_spans (
  coordinate_id INTEGER NOT NULL REFERENCES cited_bibliographic_coordinates(coordinate_id) ON DELETE CASCADE,
  span_order INTEGER NOT NULL CHECK(typeof(span_order)='integer' AND span_order>=0),
  raw_start INTEGER NOT NULL CHECK(typeof(raw_start)='integer' AND raw_start>=0),
  raw_end INTEGER NOT NULL CHECK(typeof(raw_end)='integer' AND raw_end>raw_start),
  PRIMARY KEY(coordinate_id, span_order)
);

-- Operational consumers can process immutable raw Parse references and
-- post-Parse manual split children.  Parse-time relationships remain tied to
-- reference_entries; only Resolve/Fetch/task state uses this supertype.
CREATE TABLE IF NOT EXISTS operational_references (
  ref_id TEXT PRIMARY KEY,
  ref_number INTEGER NOT NULL UNIQUE,
  provenance_kind TEXT NOT NULL CHECK(provenance_kind IN ('raw_parse','manual_footnote_split','manual_source_correction')),
  parse_ref_id TEXT NOT NULL REFERENCES reference_entries(ref_id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  note_id TEXT REFERENCES footnote_notes(note_id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  answer_id TEXT REFERENCES task_answers(answer_id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  source_correction_id TEXT REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,
  created_at TEXT NOT NULL,
  CHECK(
    (provenance_kind='raw_parse' AND ref_id=parse_ref_id AND note_id IS NULL AND answer_id IS NULL AND source_correction_id IS NULL)
    OR (provenance_kind='manual_footnote_split' AND ref_id<>parse_ref_id AND note_id IS NOT NULL AND answer_id IS NOT NULL AND source_correction_id IS NULL)
    OR (provenance_kind='manual_source_correction' AND ref_id<>parse_ref_id AND note_id IS NULL AND answer_id IS NULL AND source_correction_id IS NOT NULL)
  )
);

CREATE TABLE IF NOT EXISTS footnote_notes (
  note_id TEXT PRIMARY KEY,
  manuscript_id TEXT NOT NULL CHECK(length(manuscript_id)>0 AND instr(manuscript_id,char(0))=0),
  note_number INTEGER NOT NULL CHECK(typeof(note_number)='integer' AND note_number > 0),
  raw_note TEXT NOT NULL CHECK(length(raw_note)>0 AND instr(raw_note,char(0))=0),
  extraction_status TEXT NOT NULL CHECK(extraction_status IN ('no_sources','sources_extracted','ambiguous')),
  UNIQUE(manuscript_id, note_number)
);
CREATE TABLE IF NOT EXISTS footnote_note_sources (
  note_id TEXT NOT NULL REFERENCES footnote_notes(note_id) ON DELETE CASCADE,
  ref_id TEXT NOT NULL REFERENCES reference_entries(ref_id) ON DELETE CASCADE,
  source_order INTEGER NOT NULL CHECK(typeof(source_order)='integer' AND source_order>=0),
  raw_start INTEGER NOT NULL CHECK(typeof(raw_start)='integer' AND raw_start>=0),
  raw_end INTEGER NOT NULL CHECK(typeof(raw_end)='integer' AND raw_end>raw_start),
  PRIMARY KEY(note_id, source_order),
  UNIQUE(note_id, ref_id)
);
CREATE TABLE IF NOT EXISTS footnote_note_parents (
  note_id TEXT PRIMARY KEY REFERENCES footnote_notes(note_id) ON DELETE CASCADE,
  ref_id TEXT NOT NULL UNIQUE REFERENCES reference_entries(ref_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS claim_footnotes (
  claim_id TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
  note_id TEXT NOT NULL REFERENCES footnote_notes(note_id) ON DELETE CASCADE,
  PRIMARY KEY(claim_id, note_id)
);

-- Parse-time table markers are provenance-bearing facts, not an opaque setting.
-- The singleton distinguishes an unrecorded parse from a recorded empty marker set.
CREATE TABLE IF NOT EXISTS parse_table_citation_state (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  present INTEGER NOT NULL DEFAULT 0 CHECK(present IN(0,1)),
  marker_count INTEGER NOT NULL DEFAULT 0 CHECK(typeof(marker_count)='integer' AND marker_count>=0),
  CHECK(present=1 OR marker_count=0)
);
INSERT OR IGNORE INTO parse_table_citation_state(singleton) VALUES(1);
CREATE TABLE IF NOT EXISTS parse_table_citation_markers (
  marker_order INTEGER PRIMARY KEY CHECK(typeof(marker_order)='integer' AND marker_order>=0),
  ref_id TEXT NOT NULL REFERENCES reference_entries(ref_id) ON DELETE CASCADE,
  marker_raw TEXT NOT NULL CHECK(length(marker_raw)>0 AND instr(marker_raw,char(0))=0)
);
CREATE TRIGGER IF NOT EXISTS parse_table_citation_state_no_delete
BEFORE DELETE ON parse_table_citation_state
BEGIN SELECT RAISE(ABORT, 'parse table citation state is required'); END;
CREATE TRIGGER IF NOT EXISTS parse_table_citation_marker_insert_guard
BEFORE INSERT ON parse_table_citation_markers
WHEN NOT EXISTS (SELECT 1 FROM parse_table_citation_state WHERE singleton=1 AND present=1 AND NEW.marker_order < marker_count)
BEGIN SELECT RAISE(ABORT, 'parse table citation storage is inconsistent'); END;
CREATE TRIGGER IF NOT EXISTS parse_table_citation_state_update_guard
BEFORE UPDATE OF present,marker_count ON parse_table_citation_state
WHEN (NEW.present=0 AND EXISTS(SELECT 1 FROM parse_table_citation_markers))
  OR (NEW.marker_count < (SELECT count(*) FROM parse_table_citation_markers))
BEGIN SELECT RAISE(ABORT, 'parse table citation storage is inconsistent'); END;
-- A PDF hyperlink can prove that a bibliography entry is cited even when text
-- extraction cannot recover a claim sentence for the marker.  These are
-- provenance-bearing coverage facts, not claim/reference edges to verify.
CREATE TABLE IF NOT EXISTS parse_link_silent_citation_state (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  present INTEGER NOT NULL DEFAULT 0 CHECK(present IN(0,1)),
  marker_count INTEGER NOT NULL DEFAULT 0 CHECK(typeof(marker_count)='integer' AND marker_count>=0),
  CHECK(present=1 OR marker_count=0)
);
INSERT OR IGNORE INTO parse_link_silent_citation_state(singleton) VALUES(1);
CREATE TABLE IF NOT EXISTS parse_link_silent_citation_markers (
  marker_order INTEGER PRIMARY KEY CHECK(typeof(marker_order)='integer' AND marker_order>=0),
  ref_id TEXT NOT NULL REFERENCES reference_entries(ref_id) ON DELETE CASCADE,
  marker_raw TEXT NOT NULL CHECK(length(marker_raw)>0 AND instr(marker_raw,char(0))=0),
  provenance TEXT NOT NULL CHECK(provenance='link_silent_resolved')
);
CREATE TRIGGER IF NOT EXISTS parse_link_silent_citation_state_no_delete
BEFORE DELETE ON parse_link_silent_citation_state
BEGIN SELECT RAISE(ABORT, 'parse link-silent citation state is required'); END;
CREATE TRIGGER IF NOT EXISTS parse_link_silent_citation_marker_insert_guard
BEFORE INSERT ON parse_link_silent_citation_markers
WHEN NOT EXISTS (
  SELECT 1 FROM parse_link_silent_citation_state
  WHERE singleton=1 AND present=1 AND NEW.marker_order < marker_count
)
BEGIN SELECT RAISE(ABORT, 'parse link-silent citation storage is inconsistent'); END;
CREATE TRIGGER IF NOT EXISTS parse_link_silent_citation_state_update_guard
BEFORE UPDATE OF present,marker_count ON parse_link_silent_citation_state
WHEN (NEW.present=0 AND EXISTS(SELECT 1 FROM parse_link_silent_citation_markers))
  OR (NEW.marker_count < (SELECT count(*) FROM parse_link_silent_citation_markers))
BEGIN SELECT RAISE(ABORT, 'parse link-silent citation storage is inconsistent'); END;
CREATE TABLE IF NOT EXISTS parse_coverage_state (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  superscript_source_kind TEXT NOT NULL DEFAULT 'absent' CHECK(superscript_source_kind IN ('absent','null','text')),
  superscript_source TEXT,
  further_reading_count INTEGER NOT NULL DEFAULT 0 CHECK(typeof(further_reading_count)='integer' AND further_reading_count>=0),
  missing_latex_inputs TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(missing_latex_inputs) AND json_type(missing_latex_inputs)='array'),
  CHECK((superscript_source_kind='text' AND superscript_source IS NOT NULL AND length(superscript_source)>0 AND instr(superscript_source,char(0))=0) OR (superscript_source_kind!='text' AND superscript_source IS NULL))
);
INSERT OR IGNORE INTO parse_coverage_state(singleton) VALUES(1);
CREATE TRIGGER IF NOT EXISTS parse_coverage_state_no_delete BEFORE DELETE ON parse_coverage_state BEGIN SELECT RAISE(ABORT, 'parse coverage state is required'); END;
CREATE TABLE IF NOT EXISTS parse_coverage_further_reading (
  ref_id TEXT PRIMARY KEY REFERENCES reference_entries(ref_id) ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS parse_coverage_further_reading_insert_guard
BEFORE INSERT ON parse_coverage_further_reading
WHEN NOT EXISTS (SELECT 1 FROM parse_coverage_state WHERE singleton=1 AND (SELECT count(*) FROM parse_coverage_further_reading) < further_reading_count)
BEGIN SELECT RAISE(ABORT, 'parse coverage storage is inconsistent'); END;
CREATE TRIGGER IF NOT EXISTS parse_coverage_state_count_lowering_guard
BEFORE UPDATE OF further_reading_count ON parse_coverage_state
WHEN NEW.further_reading_count < (SELECT count(*) FROM parse_coverage_further_reading)
BEGIN SELECT RAISE(ABORT, 'parse coverage storage is inconsistent'); END;

CREATE TABLE IF NOT EXISTS citations (
  citation_id INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
  ref_id TEXT NOT NULL REFERENCES reference_entries(ref_id) ON DELETE CASCADE,
  ref_number INTEGER NOT NULL,
  UNIQUE (claim_id, ref_id)
);

-- Unresolved Parse facts are deliberately separate from resolved citation edges:
-- citations.ref_id remains a non-null verified edge.
CREATE TABLE IF NOT EXISTS unresolved_citations (
  occurrence_id TEXT PRIMARY KEY,
  occurrence_order INTEGER NOT NULL CHECK(occurrence_order>=0),
  claim_id TEXT REFERENCES claims(claim_id) ON DELETE CASCADE,
  marker_raw TEXT NOT NULL,
  finding_kind TEXT NOT NULL CHECK(finding_kind IN ('ambiguity','orphan')),
  ref_number INTEGER,
  surname TEXT,
  citation_year INTEGER,
  canonical TEXT,
  provenance_json TEXT NOT NULL,
  raw_citation_present INTEGER NOT NULL CHECK(raw_citation_present IN(0,1)),
  raw_citation_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS unresolved_citation_candidates (
  occurrence_id TEXT NOT NULL REFERENCES unresolved_citations(occurrence_id) ON DELETE CASCADE,
  candidate_order INTEGER NOT NULL CHECK(candidate_order>=0),
  ref_id TEXT NOT NULL REFERENCES reference_entries(ref_id) ON DELETE RESTRICT,
  PRIMARY KEY(occurrence_id,candidate_order), UNIQUE(occurrence_id,ref_id)
);
CREATE TABLE IF NOT EXISTS manual_citation_attribution_overrides (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE RESTRICT,
  occurrence_id TEXT REFERENCES unresolved_citations(occurrence_id) ON DELETE RESTRICT,
  claim_id TEXT REFERENCES claims(claim_id) ON DELETE RESTRICT,
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id) ON DELETE RESTRICT,
  direction TEXT NOT NULL CHECK(direction IN ('citation_to_reference','reference_to_claim')),
  candidate_origin TEXT NOT NULL CHECK(candidate_origin IN ('parser','orphan_match','orphan_match_inverse','source_correction')),
  candidate_score REAL NOT NULL CHECK(candidate_score=candidate_score AND candidate_score>=0.0 AND candidate_score<=1.0),
  answer_id TEXT NOT NULL UNIQUE REFERENCES task_answers(answer_id) ON DELETE RESTRICT,
  applied_at TEXT NOT NULL,
  CHECK((direction='citation_to_reference' AND occurrence_id IS NOT NULL AND claim_id IS NULL)
     OR (direction='reference_to_claim' AND occurrence_id IS NULL AND claim_id IS NOT NULL)),
  CHECK((direction='citation_to_reference' AND candidate_origin IN ('parser','orphan_match','source_correction')) OR (direction='reference_to_claim' AND candidate_origin='orphan_match_inverse'))
);

CREATE TABLE IF NOT EXISTS reference_identity (
  ref_id TEXT PRIMARY KEY REFERENCES operational_references(ref_id) ON DELETE CASCADE,
  identity_key TEXT NOT NULL,
  identity_scheme TEXT NOT NULL CHECK (identity_scheme IN ('doi','pmid','isbn','url','title_author_year','raw_entry')),
  canonical_doi TEXT,
  canonical_pmid TEXT,
  canonical_isbn TEXT,
  canonical_url TEXT,
  normalized_title TEXT,
  normalized_author_year TEXT,
  identity_status TEXT NOT NULL CHECK (identity_status IN ('exact_identifier','cited_url_reachable','corroborated_bibliography','weak_match','unverified'))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_reference_identity_key
ON reference_identity(identity_key);

"""
