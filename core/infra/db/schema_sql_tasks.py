#!/usr/bin/env python3
# core/infra/db/schema_sql_tasks.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DDL for task, answer and frozen-candidate tables."""

from __future__ import annotations

from .schema_sql_fetch import ACCEPTED_IDENTITY_WARNINGS_SQL
from core.shared.claim_evidence_contract import CONTRACT_ID

SCHEMA_SQL_TASKS = """CREATE TABLE IF NOT EXISTS tasks (
  task_id TEXT PRIMARY KEY,
  slot TEXT NOT NULL CHECK (slot IN ('fetch','research','verify','parse_review')),
  ref_id TEXT REFERENCES operational_references(ref_id),
  note_id TEXT REFERENCES footnote_notes(note_id),
  claim_id TEXT REFERENCES claims(claim_id),
  scope TEXT,
  status TEXT NOT NULL CHECK (status IN ('pending','answered','applied','cancelled')),
  created_at TEXT NOT NULL,
  answered_at TEXT,
  applied_at TEXT,
  task_kind TEXT NOT NULL DEFAULT 'fetch' CHECK (task_kind IN (
    'fetch','browser_challenge','web_research','claim_evidence','manual_parse_review','source_identity_attestation'
  )),
  generation INTEGER NOT NULL DEFAULT 0 CHECK (
    typeof(generation) = 'integer' AND generation >= 0
  ),
  last_error_stage TEXT,
  last_error_type TEXT,
  last_error_message TEXT,
  last_error_traceback TEXT,
  CHECK (
    (last_error_stage IS NULL AND last_error_type IS NULL AND
     last_error_message IS NULL AND last_error_traceback IS NULL)
    OR
    (last_error_stage IS NOT NULL AND last_error_type IS NOT NULL AND
     last_error_message IS NOT NULL AND last_error_traceback IS NOT NULL)
  )
);

CREATE INDEX IF NOT EXISTS idx_tasks_status_slot
ON tasks(status, slot);

CREATE TABLE IF NOT EXISTS task_answers (
  answer_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
  actor_type TEXT NOT NULL CHECK (actor_type IN ('llm','user','script','agent')),
  submitted_at TEXT NOT NULL,
  accepted_for_processing INTEGER NOT NULL DEFAULT 0 CHECK (
    accepted_for_processing IN (0,1)
  ),
  generation INTEGER NOT NULL DEFAULT 0 CHECK (
    typeof(generation) = 'integer' AND generation >= 0
  ),
  answer_kind TEXT NOT NULL DEFAULT 'fetch' CHECK (answer_kind IN (
    'fetch','browser_challenge','web_research','manual_parse_review','source_identity_attestation'
  ))
);

CREATE INDEX IF NOT EXISTS idx_task_answers_task_id
ON task_answers(task_id);

CREATE INDEX IF NOT EXISTS idx_task_answers_current
ON task_answers(task_id, generation, accepted_for_processing, submitted_at, answer_id);

CREATE TABLE IF NOT EXISTS task_manual_parse_review_details (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  review_kind TEXT NOT NULL CHECK (review_kind IN ('footnote_source_review','reference_identity_review','citation_reference_review','reference_claim_review')),
  target_sha256 TEXT NOT NULL CHECK (length(target_sha256)=64 AND target_sha256 NOT GLOB '*[^0-9a-f]*'),
  instructions TEXT NOT NULL CHECK(length(trim(instructions))>0)
);
CREATE TABLE IF NOT EXISTS task_source_identity_attestation_details (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  source_text_id TEXT NOT NULL REFERENCES source_texts(source_text_id) ON DELETE RESTRICT,
  source_text_sha256 TEXT NOT NULL CHECK(length(source_text_sha256)=64 AND source_text_sha256 NOT GLOB '*[^0-9a-f]*'),
  target_sha256 TEXT NOT NULL CHECK(length(target_sha256)=64 AND target_sha256 NOT GLOB '*[^0-9a-f]*'),
  instructions TEXT NOT NULL CHECK(length(trim(instructions))>0)
);
CREATE TABLE IF NOT EXISTS task_source_identity_attestation_answers (
  answer_id TEXT PRIMARY KEY REFERENCES task_answers(answer_id) ON DELETE CASCADE,
  action TEXT NOT NULL CHECK(action IN ('attest_identity','keep_unverified')),
  target_sha256 TEXT NOT NULL CHECK(length(target_sha256)=64 AND target_sha256 NOT GLOB '*[^0-9a-f]*'),
  reason TEXT NOT NULL CHECK(length(trim(reason))>0)
);
CREATE TABLE IF NOT EXISTS source_identity_attestation_decisions (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE RESTRICT,
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id) ON DELETE RESTRICT,
  source_text_id TEXT NOT NULL UNIQUE REFERENCES source_texts(source_text_id) ON DELETE RESTRICT,
  action TEXT NOT NULL CHECK(action IN ('attest_identity','keep_unverified')),
  target_sha256 TEXT NOT NULL CHECK(length(target_sha256)=64 AND target_sha256 NOT GLOB '*[^0-9a-f]*'),
  answer_id TEXT NOT NULL UNIQUE REFERENCES task_answers(answer_id) ON DELETE RESTRICT,
  applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_manual_parse_review_candidates (
  task_id TEXT NOT NULL REFERENCES task_manual_parse_review_details(task_id) ON DELETE CASCADE,
  candidate_order INTEGER NOT NULL CHECK(candidate_order>=0),
  candidate_ref_id TEXT REFERENCES operational_references(ref_id) ON DELETE RESTRICT,
  candidate_claim_id TEXT REFERENCES claims(claim_id) ON DELETE RESTRICT,
  candidate_origin TEXT NOT NULL CHECK(candidate_origin IN ('parser','orphan_match','orphan_match_inverse','source_correction')),
  candidate_score REAL NOT NULL CHECK(candidate_score>=0.0 AND candidate_score<=1.0),
  CHECK((candidate_ref_id IS NOT NULL AND candidate_claim_id IS NULL) OR (candidate_ref_id IS NULL AND candidate_claim_id IS NOT NULL)),
  PRIMARY KEY(task_id,candidate_order), UNIQUE(task_id,candidate_ref_id), UNIQUE(task_id,candidate_claim_id)
);
CREATE TABLE IF NOT EXISTS task_manual_parse_review_answers (
  answer_id TEXT PRIMARY KEY REFERENCES task_answers(answer_id) ON DELETE CASCADE,
  action TEXT NOT NULL CHECK (action IN ('no_sources','split_sources','correct_identity','select_reference','select_claim','keep_ambiguous','keep_unresolved','skip_review')),
  target_sha256 TEXT NOT NULL CHECK (length(target_sha256)=64 AND target_sha256 NOT GLOB '*[^0-9a-f]*'),
  reason TEXT NOT NULL,
  title_present INTEGER NOT NULL CHECK(title_present IN(0,1)),
  title TEXT,
  doi_present INTEGER NOT NULL CHECK(doi_present IN(0,1)),
  doi TEXT,
  selected_ref_id TEXT REFERENCES operational_references(ref_id) ON DELETE RESTRICT,
  selected_claim_id TEXT REFERENCES claims(claim_id) ON DELETE RESTRICT,
  CHECK((selected_ref_id IS NOT NULL AND selected_claim_id IS NULL) OR (selected_ref_id IS NULL AND selected_claim_id IS NOT NULL) OR (selected_ref_id IS NULL AND selected_claim_id IS NULL)),
  CHECK((action='select_reference' AND selected_ref_id IS NOT NULL AND selected_claim_id IS NULL)
     OR (action='select_claim' AND selected_ref_id IS NULL AND selected_claim_id IS NOT NULL)
     OR (action NOT IN ('select_reference','select_claim') AND selected_ref_id IS NULL AND selected_claim_id IS NULL)),
  CHECK((title_present=0 AND title IS NULL) OR (title_present=1 AND length(trim(title))>0)),
  CHECK((doi_present=0 AND doi IS NULL) OR (doi_present=1 AND length(trim(doi))>0))
);
CREATE TABLE IF NOT EXISTS task_manual_parse_review_split_sources (
  answer_id TEXT NOT NULL REFERENCES task_manual_parse_review_answers(answer_id) ON DELETE CASCADE,
  source_order INTEGER NOT NULL CHECK(source_order>=0),
  source_text TEXT NOT NULL CHECK(length(trim(source_text))>0),
  PRIMARY KEY(answer_id,source_order), UNIQUE(answer_id,source_text)
);
CREATE TABLE IF NOT EXISTS manual_reference_identity_overrides (
  ref_id TEXT PRIMARY KEY REFERENCES reference_entries(ref_id) ON DELETE CASCADE,
  original_raw_entry_sha256 TEXT NOT NULL CHECK(length(original_raw_entry_sha256)=64 AND original_raw_entry_sha256 NOT GLOB '*[^0-9a-f]*'),
  title_present INTEGER NOT NULL CHECK(title_present IN(0,1)), title TEXT,
  doi_present INTEGER NOT NULL CHECK(doi_present IN(0,1)), doi TEXT,
  answer_id TEXT NOT NULL UNIQUE REFERENCES task_answers(answer_id), applied_at TEXT NOT NULL,
  CHECK((title_present=0 AND title IS NULL) OR (title_present=1 AND length(trim(title))>0)),
  CHECK((doi_present=0 AND doi IS NULL) OR (doi_present=1 AND length(trim(doi))>0))
);

-- Manual footnote adjudication is an operational overlay.  It must never
-- rewrite the immutable Parse-time note, source, citation, or reference rows.
CREATE TABLE IF NOT EXISTS manual_footnote_source_overrides (
  note_id TEXT PRIMARY KEY REFERENCES footnote_notes(note_id) ON DELETE CASCADE,
  action TEXT NOT NULL CHECK(action IN ('no_sources','split_sources','keep_ambiguous')),
  original_raw_note_sha256 TEXT NOT NULL CHECK(length(original_raw_note_sha256)=64 AND original_raw_note_sha256 NOT GLOB '*[^0-9a-f]*'),
  answer_id TEXT NOT NULL UNIQUE REFERENCES task_manual_parse_review_answers(answer_id) ON DELETE RESTRICT,
  applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS manual_footnote_source_override_sources (
  note_id TEXT NOT NULL REFERENCES manual_footnote_source_overrides(note_id) ON DELETE CASCADE,
  source_ref_id TEXT NOT NULL UNIQUE REFERENCES operational_references(ref_id) ON DELETE CASCADE,
  source_order INTEGER NOT NULL CHECK(source_order>=0),
  source_text TEXT NOT NULL CHECK(length(trim(source_text))>0),
  raw_start INTEGER NOT NULL CHECK(raw_start>=0),
  raw_end INTEGER NOT NULL CHECK(raw_end>raw_start),
  PRIMARY KEY(note_id,source_order),
  UNIQUE(note_id,source_text)
);
CREATE TABLE IF NOT EXISTS manual_parse_review_applications (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  answer_id TEXT NOT NULL UNIQUE REFERENCES task_answers(answer_id),
  generation INTEGER NOT NULL CHECK(generation>=0), applied_at TEXT NOT NULL
);

-- Frozen Fetch candidates are a closed, typed replay plan.  They deliberately
-- contain no payload column: every fact used by a resume is independently
-- constrained and auditable.
CREATE TABLE IF NOT EXISTS fetch_candidate_plans (
  plan_id INTEGER PRIMARY KEY AUTOINCREMENT,
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id) ON DELETE CASCADE,
  context_fingerprint TEXT NOT NULL CHECK(length(context_fingerprint)=64 AND context_fingerprint NOT GLOB '*[^0-9a-f]*'),
  plan_fingerprint TEXT NOT NULL CHECK(length(plan_fingerprint)=64 AND plan_fingerprint NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL,
  UNIQUE(ref_id)
);
CREATE TABLE IF NOT EXISTS fetch_candidate_stage_freezes (
  stage_freeze_id INTEGER PRIMARY KEY AUTOINCREMENT,
  plan_id INTEGER NOT NULL REFERENCES fetch_candidate_plans(plan_id) ON DELETE RESTRICT,
  stage TEXT NOT NULL CHECK(stage IN('published','oa_alternate','preprint','perma','internet_archive_item','wayback','web_locate')),
  generation INTEGER NOT NULL CHECK(generation>=0), candidate_count INTEGER NOT NULL CHECK(candidate_count>=0),
  stage_fingerprint TEXT NOT NULL CHECK(length(stage_fingerprint)=64 AND stage_fingerprint NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL,
  UNIQUE(plan_id,stage,generation), UNIQUE(plan_id,stage,stage_fingerprint)
);
CREATE TABLE IF NOT EXISTS fetch_frozen_candidates (
  frozen_candidate_id INTEGER PRIMARY KEY AUTOINCREMENT,
  stage_freeze_id INTEGER NOT NULL REFERENCES fetch_candidate_stage_freezes(stage_freeze_id) ON DELETE RESTRICT,
  candidate_order INTEGER NOT NULL CHECK(candidate_order>=0),
  queue_index INTEGER NOT NULL CHECK(queue_index>=0), batch_index INTEGER NOT NULL CHECK(batch_index>=0),
  method TEXT NOT NULL CHECK(length(method)>0), url TEXT NOT NULL CHECK(length(url)>0), kind TEXT NOT NULL CHECK(length(kind)>0),
  content_version TEXT, content_version_present INTEGER NOT NULL CHECK(content_version_present IN(0,1)),
  fallback_stage TEXT, fallback_stage_present INTEGER NOT NULL CHECK(fallback_stage_present IN(0,1)),
  candidate_key TEXT, candidate_key_present INTEGER NOT NULL CHECK(candidate_key_present IN(0,1)),
  discovery_reason TEXT, discovery_reason_present INTEGER NOT NULL CHECK(discovery_reason_present IN(0,1)),
  discovered_via TEXT, discovered_via_present INTEGER NOT NULL CHECK(discovered_via_present IN(0,1)),
  referer TEXT, referer_present INTEGER NOT NULL CHECK(referer_present IN(0,1)),
  profile TEXT, profile_present INTEGER NOT NULL CHECK(profile_present IN(0,1)),
  fetch_profile TEXT, fetch_profile_present INTEGER NOT NULL CHECK(fetch_profile_present IN(0,1)),
  strategy TEXT, strategy_present INTEGER NOT NULL CHECK(strategy_present IN(0,1)),
  fetch_strategy TEXT, fetch_strategy_present INTEGER NOT NULL CHECK(fetch_strategy_present IN(0,1)),
  official_arxiv_html INTEGER, official_arxiv_html_present INTEGER NOT NULL CHECK(official_arxiv_html_present IN(0,1)),
  cited_landing_pdf INTEGER, cited_landing_pdf_present INTEGER NOT NULL CHECK(cited_landing_pdf_present IN(0,1)),
  cited_landing_url TEXT, cited_landing_url_present INTEGER NOT NULL CHECK(cited_landing_url_present IN(0,1)),
  identity_context_conflict INTEGER, identity_context_conflict_present INTEGER NOT NULL CHECK(identity_context_conflict_present IN(0,1)),
  url_aliases_present INTEGER NOT NULL CHECK(url_aliases_present IN(0,1)), candidate_keys_present INTEGER NOT NULL CHECK(candidate_keys_present IN(0,1)),
  provenance_present INTEGER NOT NULL CHECK(provenance_present IN(0,1)), discovery_reasons_present INTEGER NOT NULL CHECK(discovery_reasons_present IN(0,1)),
  primary_context_present INTEGER NOT NULL CHECK(primary_context_present IN(0,1)), alternate_contexts_present INTEGER NOT NULL CHECK(alternate_contexts_present IN(0,1)),
  candidate_fingerprint TEXT NOT NULL CHECK(length(candidate_fingerprint)=64 AND candidate_fingerprint NOT GLOB '*[^0-9a-f]*'),
  CHECK((identity_context_conflict_present=0 AND identity_context_conflict IS NULL) OR (identity_context_conflict_present=1 AND identity_context_conflict IN(0,1))),
  CHECK((official_arxiv_html_present=0 AND official_arxiv_html IS NULL) OR (official_arxiv_html_present=1 AND official_arxiv_html IN(0,1))),
  CHECK((cited_landing_pdf_present=0 AND cited_landing_pdf IS NULL AND cited_landing_url_present=0 AND cited_landing_url IS NULL) OR (cited_landing_pdf_present=1 AND cited_landing_pdf IS 1 AND cited_landing_url_present=1 AND typeof(cited_landing_url)='text' AND length(trim(cited_landing_url))>0)),
  UNIQUE(stage_freeze_id,candidate_order), UNIQUE(stage_freeze_id,queue_index), UNIQUE(stage_freeze_id,candidate_fingerprint)
);
CREATE TABLE IF NOT EXISTS fetch_frozen_candidate_strings (
  frozen_candidate_id INTEGER NOT NULL REFERENCES fetch_frozen_candidates(frozen_candidate_id) ON DELETE RESTRICT,
  family TEXT NOT NULL CHECK(family IN('url_aliases','candidate_keys','provenance','discovery_reasons')),
  item_order INTEGER NOT NULL CHECK(item_order>=0), value TEXT NOT NULL CHECK(length(value)>0),
  PRIMARY KEY(frozen_candidate_id,family,item_order)
);
CREATE TABLE IF NOT EXISTS fetch_frozen_candidate_contexts (
  frozen_candidate_id INTEGER NOT NULL REFERENCES fetch_frozen_candidates(frozen_candidate_id) ON DELETE RESTRICT,
  context_kind TEXT NOT NULL CHECK(context_kind IN('primary','alternate')), context_order INTEGER NOT NULL CHECK(context_order>=0),
  title TEXT, title_present INTEGER NOT NULL CHECK(title_present IN(0,1)),
  year_kind TEXT NOT NULL CHECK(year_kind IN('absent','null','integer','text')), year_integer INTEGER, year_text TEXT,
  provider TEXT, provider_present INTEGER NOT NULL CHECK(provider_present IN(0,1)), provider_record_id TEXT, provider_record_id_present INTEGER NOT NULL CHECK(provider_record_id_present IN(0,1)),
  first_author TEXT, first_author_present INTEGER NOT NULL CHECK(first_author_present IN(0,1)), source_confidence REAL, source_confidence_present INTEGER NOT NULL CHECK(source_confidence_present IN(0,1)),
  canonical_host INTEGER, canonical_host_present INTEGER NOT NULL CHECK(canonical_host_present IN(0,1)), canonical_url TEXT, canonical_url_present INTEGER NOT NULL CHECK(canonical_url_present IN(0,1)),
  landing_page_url TEXT, landing_page_url_present INTEGER NOT NULL CHECK(landing_page_url_present IN(0,1)), expected_document_title TEXT, expected_document_title_present INTEGER NOT NULL CHECK(expected_document_title_present IN(0,1)),
  official INTEGER, official_present INTEGER NOT NULL CHECK(official_present IN(0,1)), official_document_relation TEXT, official_document_relation_present INTEGER NOT NULL CHECK(official_document_relation_present IN(0,1)),
  authors_present INTEGER NOT NULL CHECK(authors_present IN(0,1)), identifiers_present INTEGER NOT NULL CHECK(identifiers_present IN(0,1)),
  PRIMARY KEY(frozen_candidate_id,context_kind,context_order),
  CHECK((year_kind IN('absent','null') AND year_integer IS NULL AND year_text IS NULL) OR (year_kind='integer' AND typeof(year_integer)='integer' AND year_text IS NULL) OR (year_kind='text' AND year_integer IS NULL AND typeof(year_text)='text')),
  CHECK(title_present=1 OR title IS NULL), CHECK(provider_present=1 OR provider IS NULL), CHECK(provider_record_id_present=1 OR provider_record_id IS NULL), CHECK(first_author_present=1 OR first_author IS NULL), CHECK(source_confidence_present=1 OR source_confidence IS NULL), CHECK((canonical_host_present=0 AND canonical_host IS NULL) OR (canonical_host_present=1 AND canonical_host IN(0,1))), CHECK(canonical_url_present=1 OR canonical_url IS NULL), CHECK(landing_page_url_present=1 OR landing_page_url IS NULL), CHECK(expected_document_title_present=1 OR expected_document_title IS NULL), CHECK((official_present=0 AND official IS NULL) OR (official_present=1 AND official IN(0,1))), CHECK(official_document_relation_present=1 OR official_document_relation IS NULL)
);
CREATE TABLE IF NOT EXISTS fetch_frozen_candidate_context_authors (
  frozen_candidate_id INTEGER NOT NULL, context_kind TEXT NOT NULL, context_order INTEGER NOT NULL, author_order INTEGER NOT NULL CHECK(author_order>=0), author TEXT NOT NULL CHECK(length(author)>0),
  PRIMARY KEY(frozen_candidate_id,context_kind,context_order,author_order), FOREIGN KEY(frozen_candidate_id,context_kind,context_order) REFERENCES fetch_frozen_candidate_contexts(frozen_candidate_id,context_kind,context_order) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS fetch_frozen_candidate_context_identifiers (
  frozen_candidate_id INTEGER NOT NULL, context_kind TEXT NOT NULL, context_order INTEGER NOT NULL, identifier_order INTEGER NOT NULL CHECK(identifier_order>=0), identifier_type TEXT NOT NULL CHECK(length(identifier_type)>0), identifier_value TEXT NOT NULL CHECK(length(identifier_value)>0),
  PRIMARY KEY(frozen_candidate_id,context_kind,context_order,identifier_order), UNIQUE(frozen_candidate_id,context_kind,context_order,identifier_type), FOREIGN KEY(frozen_candidate_id,context_kind,context_order) REFERENCES fetch_frozen_candidate_contexts(frozen_candidate_id,context_kind,context_order) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS fetch_frozen_candidate_events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT, frozen_candidate_id INTEGER NOT NULL REFERENCES fetch_frozen_candidates(frozen_candidate_id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL CHECK(event_type IN('admitted','deadline_skipped','retry_claimed','retry_deferred','retry_completed','retry_invalidated')),
  fetch_attempt_id INTEGER REFERENCES fetch_attempts(fetch_attempt_id) ON DELETE RESTRICT,
  reason_code TEXT, reason_detail TEXT, created_at TEXT NOT NULL,
CHECK((event_type IN('admitted','retry_claimed') AND fetch_attempt_id IS NULL AND reason_code IS NULL AND reason_detail IS NULL) OR (event_type='deadline_skipped' AND fetch_attempt_id IS NOT NULL AND reason_code='deadline_exceeded' AND reason_detail IS NOT NULL) OR (event_type='retry_deferred' AND fetch_attempt_id IS NOT NULL AND reason_code IN('host_cooldown','rate_limit_response') AND reason_detail IS NOT NULL) OR (event_type='retry_completed' AND fetch_attempt_id IS NOT NULL AND reason_code IS NULL AND reason_detail IS NULL) OR (event_type='retry_invalidated' AND reason_code IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_fetch_frozen_candidate_eligibility ON fetch_frozen_candidate_events(frozen_candidate_id,event_type);

CREATE TRIGGER IF NOT EXISTS fetch_candidate_plans_no_update BEFORE UPDATE ON fetch_candidate_plans BEGIN SELECT RAISE(ABORT,'fetch_candidate_plans immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_candidate_plans_no_delete BEFORE DELETE ON fetch_candidate_plans BEGIN SELECT RAISE(ABORT,'fetch_candidate_plans immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_candidate_stage_freezes_no_update BEFORE UPDATE ON fetch_candidate_stage_freezes BEGIN SELECT RAISE(ABORT,'fetch_candidate_stage_freezes immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_candidate_stage_freezes_no_delete BEFORE DELETE ON fetch_candidate_stage_freezes BEGIN SELECT RAISE(ABORT,'fetch_candidate_stage_freezes immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidates_no_update BEFORE UPDATE ON fetch_frozen_candidates BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidates immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidates_no_delete BEFORE DELETE ON fetch_frozen_candidates BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidates immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_strings_no_update BEFORE UPDATE ON fetch_frozen_candidate_strings BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_strings immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_strings_no_delete BEFORE DELETE ON fetch_frozen_candidate_strings BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_strings immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_contexts_no_update BEFORE UPDATE ON fetch_frozen_candidate_contexts BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_contexts immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_contexts_no_delete BEFORE DELETE ON fetch_frozen_candidate_contexts BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_contexts immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_context_authors_no_update BEFORE UPDATE ON fetch_frozen_candidate_context_authors BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_context_authors immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_context_authors_no_delete BEFORE DELETE ON fetch_frozen_candidate_context_authors BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_context_authors immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_context_identifiers_no_update BEFORE UPDATE ON fetch_frozen_candidate_context_identifiers BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_context_identifiers immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_context_identifiers_no_delete BEFORE DELETE ON fetch_frozen_candidate_context_identifiers BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_context_identifiers immutable'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_events_no_update BEFORE UPDATE ON fetch_frozen_candidate_events BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_events append-only'); END;
CREATE TRIGGER IF NOT EXISTS fetch_frozen_candidate_events_no_delete BEFORE DELETE ON fetch_frozen_candidate_events BEGIN SELECT RAISE(ABORT,'fetch_frozen_candidate_events append-only'); END;

CREATE TABLE IF NOT EXISTS task_fetch_details (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  instructions TEXT NOT NULL CHECK (length(trim(instructions)) > 0)
);

CREATE TABLE IF NOT EXISTS task_browser_challenge_details (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  domain TEXT NOT NULL CHECK (length(trim(domain)) > 0),
  instructions TEXT NOT NULL CHECK (length(trim(instructions)) > 0),
  reference_count INTEGER NOT NULL CHECK (reference_count > 0),
  candidate_url_count INTEGER NOT NULL CHECK (candidate_url_count >= 0)
);

CREATE TABLE IF NOT EXISTS task_browser_challenge_references (
  task_id TEXT NOT NULL REFERENCES task_browser_challenge_details(task_id) ON DELETE CASCADE,
  reference_order INTEGER NOT NULL CHECK (reference_order >= 0),
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id),
  candidate_url_count INTEGER NOT NULL CHECK (candidate_url_count >= 0),
  PRIMARY KEY (task_id, reference_order),
  UNIQUE (task_id, ref_id)
);

CREATE TABLE IF NOT EXISTS task_browser_challenge_reference_urls (
  task_id TEXT NOT NULL,
  reference_order INTEGER NOT NULL,
  url_order INTEGER NOT NULL CHECK (url_order >= 0),
  url TEXT NOT NULL CHECK (length(trim(url)) > 0),
  PRIMARY KEY (task_id, reference_order, url_order),
  UNIQUE (task_id, reference_order, url),
  FOREIGN KEY (task_id, reference_order)
    REFERENCES task_browser_challenge_references(task_id, reference_order)
    ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS task_browser_challenge_candidate_urls (
  task_id TEXT NOT NULL REFERENCES task_browser_challenge_details(task_id) ON DELETE CASCADE,
  url_order INTEGER NOT NULL CHECK (url_order >= 0),
  url TEXT NOT NULL CHECK (length(trim(url)) > 0),
  PRIMARY KEY (task_id, url_order),
  UNIQUE (task_id, url)
);

CREATE TABLE IF NOT EXISTS task_web_research_details (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  attempts INTEGER NOT NULL CHECK (typeof(attempts) = 'integer' AND attempts >= 0),
  instructions TEXT NOT NULL CHECK (length(trim(instructions)) > 0),
  claim_sentence_count INTEGER NOT NULL CHECK (claim_sentence_count > 0)
);

CREATE TABLE IF NOT EXISTS task_web_research_claim_sentences (
  task_id TEXT NOT NULL REFERENCES task_web_research_details(task_id) ON DELETE CASCADE,
  sentence_order INTEGER NOT NULL CHECK (sentence_order >= 0),
  sentence TEXT NOT NULL CHECK (length(trim(sentence)) > 0),
  claim_id TEXT NOT NULL REFERENCES claims(claim_id),
  PRIMARY KEY (task_id, sentence_order),
  UNIQUE (task_id, claim_id)
);

CREATE TABLE IF NOT EXISTS task_claim_evidence_details (
  task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
  semantic_contract TEXT NOT NULL CHECK (semantic_contract = '""" + CONTRACT_ID + """'),
  input_generation TEXT NOT NULL DEFAULT '' CHECK (
    input_generation = '' OR (length(input_generation) = 64 AND input_generation NOT GLOB '*[^0-9a-f]*')
  ),
  source_text_id TEXT NOT NULL REFERENCES source_texts(source_text_id),
  source_text_sha256 TEXT NOT NULL CHECK (
    length(source_text_sha256) = 64 AND source_text_sha256 NOT GLOB '*[^0-9a-f]*'
  ),
  context_mode TEXT NOT NULL CHECK (context_mode IN ('full_text','extractive_rag')),
  context_budget INTEGER NOT NULL CHECK (
    typeof(context_budget) = 'integer' AND context_budget > 0
  ),
  source_hash TEXT NOT NULL CHECK (
    length(source_hash) = 64 AND source_hash NOT GLOB '*[^0-9a-f]*'
  ),
  context_hash TEXT NOT NULL CHECK (
    length(context_hash) = 64 AND context_hash NOT GLOB '*[^0-9a-f]*'
  ),
  retrieval_algorithm TEXT,
  retrieval_config TEXT NOT NULL,
  range_count INTEGER NOT NULL CHECK (range_count >= 0),
  CHECK (
    (context_mode = 'full_text' AND retrieval_algorithm IS NULL AND range_count = 0)
    OR
    (context_mode = 'extractive_rag' AND
     length(trim(retrieval_algorithm)) > 0 AND range_count > 0)
  )
);

CREATE TABLE IF NOT EXISTS task_claim_evidence_ranges (
  task_id TEXT NOT NULL REFERENCES task_claim_evidence_details(task_id) ON DELETE CASCADE,
  range_order INTEGER NOT NULL CHECK (range_order >= 0),
  span_id TEXT NOT NULL CHECK (length(trim(span_id)) > 0),
  raw_start INTEGER NOT NULL CHECK (raw_start >= 0),
  raw_end INTEGER NOT NULL CHECK (raw_end > raw_start),
  PRIMARY KEY (task_id, range_order),
  UNIQUE (task_id, span_id)
);

CREATE TABLE IF NOT EXISTS task_fetch_answers (
  answer_id TEXT PRIMARY KEY REFERENCES task_answers(answer_id) ON DELETE CASCADE,
  found INTEGER NOT NULL CHECK (found IN (0,1)),
  source_kind TEXT NOT NULL CHECK (source_kind IN ('none','file_path','text')),
  source_value TEXT,
  source_tier TEXT NOT NULL CHECK (source_tier IN ('fulltext','abstract')),
  disposition TEXT NOT NULL CHECK (disposition IN ('provided','not_found','user_waived')),
  guided_fetch INTEGER NOT NULL DEFAULT 0 CHECK (guided_fetch IN (0,1)),
  identity_attested INTEGER NOT NULL DEFAULT 0 CHECK (identity_attested IN (0,1)),
  url_present INTEGER NOT NULL CHECK (url_present IN (0,1)),
  url TEXT,
  -- Identity warnings the user explicitly accepted with an attested source
  -- (comma-separated closed codes, core.fetch.admission.identity_warnings).
  accepted_identity_warnings TEXT CHECK (accepted_identity_warnings IS NULL OR (
    identity_attested = 1 AND length(accepted_identity_warnings) > 0
    AND accepted_identity_warnings IN __ACCEPTED_IDENTITY_WARNINGS__
  )),
  CHECK (
    (found = 0 AND source_kind = 'none' AND source_value IS NULL
      AND source_tier = 'fulltext' AND disposition IN ('not_found','user_waived'))
    OR
    (found = 1 AND source_kind IN ('file_path','text') AND length(trim(source_value)) > 0
      AND disposition = 'provided')
  ),
  CHECK (
    (url_present = 0 AND url IS NULL)
    OR (url_present = 1 AND length(trim(url)) > 0)
  ),
  CHECK (source_tier != 'abstract' OR source_kind = 'file_path'),
  CHECK (disposition != 'user_waived' OR guided_fetch = 1),
  CHECK (guided_fetch = 0 OR found = 1 OR disposition = 'user_waived'),
  CHECK (
    identity_attested = CASE WHEN guided_fetch = 1 AND found = 1 THEN 1 ELSE 0 END
    OR (identity_attested = 0 AND guided_fetch = 1 AND found = 1
      AND source_kind = 'file_path' AND url_present = 1
      AND url LIKE 'urn:callimachus:ocr-scan:sha256:%#callimachus-scan-attachment=%')
  )
);

CREATE TABLE IF NOT EXISTS task_fetch_answer_source_metadata (
  answer_id TEXT NOT NULL REFERENCES task_answers(answer_id) ON DELETE CASCADE,
  item_order INTEGER NOT NULL CHECK (item_order >= -1),
  "type" TEXT,
  entry_type TEXT,
  source_kind TEXT,
  title TEXT,
  subtitle TEXT,
  journal TEXT,
  journal_abbrev TEXT,
  volume TEXT,
  issue TEXT,
  pages TEXT,
  page_start TEXT,
  page_end TEXT,
  article_number TEXT,
  year INTEGER CHECK (year IS NULL OR year BETWEEN 1 AND 9999),
  publication_date TEXT,
  booktitle TEXT,
  publisher TEXT,
  publisher_place TEXT,
  edition TEXT,
  series TEXT,
  chapter TEXT,
  url TEXT,
  website TEXT,
  site_name TEXT,
  access_date TEXT,
  abstract TEXT,
  language TEXT,
  note TEXT,
  raw_entry TEXT,
  doi TEXT,
  pmid TEXT,
  pmcid TEXT,
  arxiv_id TEXT,
  isbn TEXT,
  issn TEXT,
  PRIMARY KEY (answer_id, item_order)
);

CREATE TABLE IF NOT EXISTS task_fetch_answer_source_metadata_people (
  answer_id TEXT NOT NULL,
  item_order INTEGER NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('author','editor')),
  ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
  name TEXT NOT NULL CHECK (length(trim(name)) > 0),
  given TEXT,
  family TEXT,
  particle TEXT,
  suffix TEXT,
  literal TEXT,
  orcid TEXT,
  PRIMARY KEY (answer_id, item_order, role, ordinal),
  FOREIGN KEY (answer_id, item_order)
    REFERENCES task_fetch_answer_source_metadata(answer_id, item_order)
    ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS task_browser_answer_states (
  answer_id TEXT PRIMARY KEY REFERENCES task_answers(answer_id) ON DELETE CASCADE,
  item_count INTEGER NOT NULL CHECK (item_count > 0)
);

CREATE TABLE IF NOT EXISTS task_browser_answer_items (
  answer_id TEXT NOT NULL REFERENCES task_browser_answer_states(answer_id) ON DELETE CASCADE,
  item_order INTEGER NOT NULL CHECK (item_order >= 0),
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id),
  found INTEGER NOT NULL CHECK (found IN (0,1)),
  source_kind TEXT NOT NULL CHECK (source_kind IN ('none','file_path','text')),
  source_value TEXT,
  source_tier TEXT NOT NULL CHECK (source_tier IN ('fulltext','abstract')),
  disposition TEXT NOT NULL CHECK (disposition IN ('provided','not_found','user_waived')),
  guided_fetch INTEGER NOT NULL DEFAULT 0 CHECK (guided_fetch IN (0,1)),
  identity_attested INTEGER NOT NULL DEFAULT 0 CHECK (identity_attested IN (0,1)),
  url_present INTEGER NOT NULL CHECK (url_present IN (0,1)),
  url TEXT,
  -- Identity warnings the user explicitly accepted with an attested source
  -- (comma-separated closed codes, core.fetch.admission.identity_warnings).
  accepted_identity_warnings TEXT CHECK (accepted_identity_warnings IS NULL OR (
    identity_attested = 1 AND length(accepted_identity_warnings) > 0
    AND accepted_identity_warnings IN __ACCEPTED_IDENTITY_WARNINGS__
  )),
  PRIMARY KEY (answer_id, item_order),
  UNIQUE (answer_id, ref_id),
  CHECK (
    (found = 0 AND source_kind = 'none' AND source_value IS NULL
      AND source_tier = 'fulltext' AND disposition IN ('not_found','user_waived'))
    OR
    (found = 1 AND source_kind IN ('file_path','text') AND length(trim(source_value)) > 0
      AND disposition = 'provided')
  ),
  CHECK (
    (url_present = 0 AND url IS NULL)
    OR (url_present = 1 AND length(trim(url)) > 0)
  ),
  CHECK (source_tier != 'abstract' OR source_kind = 'file_path'),
  CHECK (disposition != 'user_waived' OR guided_fetch = 1),
  CHECK (guided_fetch = 0 OR found = 1 OR disposition = 'user_waived'),
  CHECK (
    identity_attested = CASE WHEN guided_fetch = 1 AND found = 1 THEN 1 ELSE 0 END
    OR (identity_attested = 0 AND guided_fetch = 1 AND found = 1
      AND source_kind = 'file_path' AND url_present = 1
      AND url LIKE 'urn:callimachus:ocr-scan:sha256:%#callimachus-scan-attachment=%')
  )
);

CREATE TABLE IF NOT EXISTS task_research_answer_states (
  answer_id TEXT PRIMARY KEY REFERENCES task_answers(answer_id) ON DELETE CASCADE,
  found INTEGER NOT NULL CHECK (found IN (0,1)),
  finding_count INTEGER NOT NULL CHECK (finding_count >= 0),
  CHECK (found = (finding_count > 0))
);

CREATE TABLE IF NOT EXISTS task_research_answer_findings (
  answer_id TEXT NOT NULL REFERENCES task_research_answer_states(answer_id) ON DELETE CASCADE,
  finding_order INTEGER NOT NULL CHECK (finding_order >= 0),
  url TEXT NOT NULL CHECK (length(trim(url)) > 0),
  stance TEXT NOT NULL CHECK (stance IN ('supports','contradicts')),
  quote TEXT NOT NULL CHECK (length(trim(quote)) > 0),
  PRIMARY KEY (answer_id, finding_order)
);

CREATE TABLE IF NOT EXISTS task_research_answer_finding_claims (
  answer_id TEXT NOT NULL,
  finding_order INTEGER NOT NULL,
  claim_order INTEGER NOT NULL CHECK (claim_order >= 0),
  claim_id TEXT NOT NULL REFERENCES claims(claim_id),
  PRIMARY KEY (answer_id, finding_order, claim_order),
  UNIQUE (answer_id, finding_order, claim_id),
  FOREIGN KEY (answer_id, finding_order)
    REFERENCES task_research_answer_findings(answer_id, finding_order) ON DELETE CASCADE
);

"""

SCHEMA_SQL_TASKS = SCHEMA_SQL_TASKS.replace("__ACCEPTED_IDENTITY_WARNINGS__", ACCEPTED_IDENTITY_WARNINGS_SQL)
