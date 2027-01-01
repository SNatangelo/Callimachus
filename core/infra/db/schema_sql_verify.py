#!/usr/bin/env python3
# core/infra/db/schema_sql_verify.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DDL for verification pair, jury request and candidate tables."""

from __future__ import annotations


SCHEMA_SQL_VERIFY = """-- Mutable, authoritative projection of one verification pair.  The event
-- ledger remains append-only; this row is the compare-and-set guard that
-- prevents two concurrent workers from publishing incompatible terminals.
CREATE TABLE IF NOT EXISTS verification_pair_state (
  -- Kept independent from the materialized claim/reference projections so
  -- early failure paths remain auditable before those rows are persisted.
  claim_id TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  scope TEXT NOT NULL,
  input_generation TEXT NOT NULL DEFAULT '' CHECK (
    input_generation = '' OR (length(input_generation) = 64 AND input_generation NOT GLOB '*[^0-9a-f]*')
  ),
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN (
    'open','accepted','uncertain','exhausted','deadline_exceeded','cancelled','infrastructure_error'
  )),
  terminal_outcome TEXT,
  terminal_cause TEXT,
  winner_call_id TEXT,
  opened_at TEXT NOT NULL,
  terminal_at TEXT,
  active_elapsed_ms REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (claim_id, ref_id, scope),
  CHECK ((status = 'open' AND terminal_at IS NULL) OR (status <> 'open' AND terminal_at IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS verification_pair_transitions (
  transition_id INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  scope TEXT NOT NULL,
  input_generation TEXT NOT NULL DEFAULT '' CHECK (
    input_generation = '' OR (length(input_generation) = 64 AND input_generation NOT GLOB '*[^0-9a-f]*')
  ),
  from_status TEXT NOT NULL,
  to_status TEXT NOT NULL,
  call_id TEXT,
  cause TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_verification_pair_state_status
ON verification_pair_state(status);

-- Forward-only structured audit for the verifier.
CREATE TABLE IF NOT EXISTS llm_logical_requests (
  logical_request_id TEXT PRIMARY KEY,
  claim_id TEXT NOT NULL,
  ref_id TEXT,
  scope TEXT NOT NULL,
  input_generation TEXT NOT NULL DEFAULT '' CHECK (
    input_generation = '' OR (length(input_generation) = 64 AND input_generation NOT GLOB '*[^0-9a-f]*')
  ),
  candidate_id TEXT REFERENCES verification_candidates(candidate_id),
  candidate_cycle INTEGER NOT NULL CHECK (
    typeof(candidate_cycle) = 'integer' AND candidate_cycle >= 1
  ),
  stage TEXT NOT NULL CHECK (stage IN (
    'support_gate','overclaim_gate','full_support_gate','contrary_gate','topic_gate',
    'explanation_evidence','jury2'
  )),
  payload_hash TEXT NOT NULL,
  source_hash TEXT,
  context_hash TEXT,
  retrieval_hash TEXT,
  prompt_hash TEXT NOT NULL,
  model_hash TEXT NOT NULL,
  policy_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  CHECK (
    (stage IN (
      'support_gate','overclaim_gate','full_support_gate','contrary_gate','topic_gate',
      'explanation_evidence'
    ) AND candidate_id IS NULL)
    OR (stage = 'jury2' AND candidate_id IS NOT NULL)
  ),
  CHECK (ref_id IS NOT NULL AND length(trim(ref_id)) > 0
    AND source_hash IS NOT NULL AND context_hash IS NOT NULL
    AND retrieval_hash IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS verification_ledger_metadata (
  singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
  fingerprint_version TEXT NOT NULL CHECK (
    fingerprint_version = 'claim-evidence-fingerprint-v2'
  )
);

CREATE TABLE IF NOT EXISTS llm_jury1_request_payloads (
  logical_request_id TEXT PRIMARY KEY REFERENCES llm_logical_requests(logical_request_id),
  claim_text TEXT NOT NULL CHECK(length(trim(claim_text)) > 0),
  claim_context TEXT NOT NULL CHECK(length(trim(claim_context)) > 0),
  citation_marker TEXT NOT NULL CHECK(length(trim(citation_marker)) > 0),
  source_hash TEXT NOT NULL CHECK(length(source_hash) = 64 AND source_hash NOT GLOB '*[^0-9a-f]*'),
  cited_source_mode TEXT NOT NULL CHECK(cited_source_mode IN ('full_text','extractive_rag')),
  determined_outcome TEXT CHECK(
    determined_outcome IS NULL OR determined_outcome IN (
      'supports','overclaim','partial','contradicts','related','off_topic'
    )
  ),
  task_id TEXT NOT NULL CHECK(task_id IN (
    'support_gate','overclaim_gate','full_support_gate','contrary_gate','topic_gate',
    'explanation_evidence'
  )),
  task_instructions TEXT NOT NULL CHECK(length(trim(task_instructions)) > 0),
  source_span_count INTEGER NOT NULL CHECK(typeof(source_span_count) = 'integer' AND source_span_count > 0),
  CHECK (
    (task_id = 'explanation_evidence' AND determined_outcome IS NOT NULL)
    OR
    (task_id <> 'explanation_evidence' AND determined_outcome IS NULL)
  )
);
CREATE TABLE IF NOT EXISTS llm_jury1_request_source_spans (
  logical_request_id TEXT NOT NULL REFERENCES llm_jury1_request_payloads(logical_request_id),
  span_order INTEGER NOT NULL CHECK(typeof(span_order) = 'integer' AND span_order >= 0),
  span_id TEXT NOT NULL CHECK(length(trim(span_id)) > 0),
  text TEXT NOT NULL CHECK(length(trim(text)) > 0),
  PRIMARY KEY(logical_request_id, span_order),
  UNIQUE(logical_request_id, span_id)
);

CREATE TABLE IF NOT EXISTS llm_jury2_request_payloads (
  logical_request_id TEXT PRIMARY KEY REFERENCES llm_logical_requests(logical_request_id),
  claim_text TEXT NOT NULL CHECK(length(trim(claim_text)) > 0),
  citation_marker TEXT NOT NULL CHECK(length(trim(citation_marker)) > 0),
  passage_count INTEGER NOT NULL CHECK(typeof(passage_count) = 'integer' AND passage_count > 0)
);

CREATE TABLE IF NOT EXISTS llm_jury2_request_passages (
  logical_request_id TEXT NOT NULL REFERENCES llm_jury2_request_payloads(logical_request_id),
  passage_order INTEGER NOT NULL CHECK(typeof(passage_order) = 'integer' AND passage_order >= 0),
  passage_id TEXT NOT NULL CHECK(passage_id GLOB 'p[1-9]*' AND passage_id NOT GLOB 'p*[^0-9]*'),
  text TEXT NOT NULL CHECK(length(trim(text)) > 0),
  CHECK(passage_id = 'p' || (passage_order + 1)),
  PRIMARY KEY(logical_request_id, passage_order),
  UNIQUE(logical_request_id, passage_id)
);

CREATE TABLE IF NOT EXISTS verification_candidates (
  candidate_id TEXT PRIMARY KEY,
  claim_id TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  scope TEXT NOT NULL,
  input_generation TEXT NOT NULL DEFAULT '' CHECK (
    input_generation = '' OR (length(input_generation) = 64 AND input_generation NOT GLOB '*[^0-9a-f]*')
  ),
  candidate_cycle INTEGER NOT NULL CHECK (
    typeof(candidate_cycle) = 'integer' AND candidate_cycle >= 1
  ),
  origin_logical_request_id TEXT NOT NULL
    REFERENCES llm_logical_requests(logical_request_id),
  fingerprint TEXT NOT NULL,
  outcome TEXT NOT NULL CHECK (outcome IN ('supports','partial','contradicts','related','off_topic','non_decidable')),
    explanation TEXT,
    explanation_fields_json TEXT,
  claim_hash TEXT NOT NULL,
  supported_part TEXT,
  incompatible_proposition TEXT,
  non_decidable_reason TEXT,
  source_hash TEXT NOT NULL,
  context_hash TEXT NOT NULL,
  retrieval_hash TEXT NOT NULL,
  prompt_hash TEXT NOT NULL,
  model_hash TEXT NOT NULL,
  policy_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
    UNIQUE(claim_id, ref_id, scope, input_generation, candidate_cycle),
    CHECK(explanation IS NOT NULL AND length(trim(explanation)) > 0)
);

CREATE TABLE IF NOT EXISTS verification_candidate_evidence (
  candidate_id TEXT NOT NULL REFERENCES verification_candidates(candidate_id),
  evidence_order INTEGER NOT NULL CHECK (typeof(evidence_order) = 'integer' AND evidence_order >= 0),
  quotation TEXT NOT NULL,
  PRIMARY KEY (candidate_id, evidence_order),
  UNIQUE (candidate_id, quotation)
);

CREATE TABLE IF NOT EXISTS verification_candidate_grounding (
  candidate_id TEXT NOT NULL,
  evidence_order INTEGER NOT NULL,
  text TEXT NOT NULL,
  raw_start INTEGER NOT NULL CHECK (typeof(raw_start) = 'integer' AND raw_start >= 0),
  raw_end INTEGER NOT NULL CHECK (typeof(raw_end) = 'integer' AND raw_end > raw_start),
  span_id TEXT NOT NULL,
  match_mode TEXT NOT NULL CHECK (match_mode IN ('exact_raw','normalized','fuzzy')),
  score REAL NOT NULL CHECK (
    (match_mode IN ('exact_raw','normalized') AND score = 1.0)
    OR (match_mode = 'fuzzy' AND score >= 0.92 AND score <= 1.0)
  ),
  PRIMARY KEY (candidate_id, evidence_order),
  FOREIGN KEY (candidate_id, evidence_order)
    REFERENCES verification_candidate_evidence(candidate_id, evidence_order)
);

CREATE TABLE IF NOT EXISTS verification_candidate_events (
  event_id TEXT PRIMARY KEY,
  candidate_id TEXT NOT NULL REFERENCES verification_candidates(candidate_id),
  event_type TEXT NOT NULL CHECK (event_type IN (
    'guard_accepted','guard_rejected',
    'jury2_yes','jury2_no','jury2_technical_exhausted',
    'requeued','terminal'
  )),
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verification_candidate_guard_rejections (
  event_id TEXT PRIMARY KEY REFERENCES verification_candidate_events(event_id),
  cause TEXT NOT NULL CHECK (cause IN (
    'schema_invalid','evidence_cardinality_invalid','grounding_invalid','provenance_invalid',
    'grounding/empty_quotation','grounding/ambiguous_exact_raw_match','grounding/ambiguous_normalized_match','grounding/ungrounded_omission_marker','grounding/no_guarded_fuzzy_match','grounding/ambiguous_guarded_fuzzy_match','grounding/malformed_locator_result','grounding/invalid_locator_range','grounding/exact_locator_mismatch','grounding/normalized_locator_mismatch','grounding/fuzzy_locator_policy_violation','grounding/decision_or_context_invalid','grounding/duplicate_evidence_range','grounding/duplicate_evidence_text','grounding/evidence_outside_context'
  ))
);
CREATE TABLE IF NOT EXISTS verification_candidate_jury2_decisions (
  event_id TEXT PRIMARY KEY REFERENCES verification_candidate_events(event_id),
  logical_request_id TEXT NOT NULL REFERENCES llm_logical_requests(logical_request_id),
  jury2_payload_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verification_candidate_jury2_passage_decisions (
  event_id TEXT NOT NULL REFERENCES verification_candidate_jury2_decisions(event_id),
  passage_order INTEGER NOT NULL CHECK(typeof(passage_order) = 'integer' AND passage_order >= 0),
  passage_id TEXT NOT NULL CHECK(passage_id GLOB 'p[1-9]*' AND passage_id NOT GLOB 'p*[^0-9]*'),
  fits_claim INTEGER NOT NULL CHECK(fits_claim IN (0,1)),
  reason TEXT,
  provider_confidence REAL CHECK(provider_confidence IS NULL OR (typeof(provider_confidence)='real' AND provider_confidence >= 0.0 AND provider_confidence <= 1.0)),
  CHECK(
    (reason IS NOT NULL AND length(trim(reason)) > 0 AND provider_confidence IS NULL)
    OR (reason IS NULL AND provider_confidence IS NOT NULL)
  ),
  CHECK(passage_id = 'p' || (passage_order + 1)),
  PRIMARY KEY(event_id, passage_order),
  UNIQUE(event_id, passage_id)
);
CREATE TABLE IF NOT EXISTS verification_candidate_jury2_technical_failures (
  event_id TEXT PRIMARY KEY REFERENCES verification_candidate_events(event_id),
  logical_request_id TEXT NOT NULL REFERENCES llm_logical_requests(logical_request_id),
  jury2_payload_hash TEXT NOT NULL,
  failure_cause TEXT NOT NULL CHECK (failure_cause IN ('rate_limited','credential_invalid','lane_unavailable','timeout','transport','provider_failure','context_window_exceeded'))
);
CREATE TABLE IF NOT EXISTS verification_candidate_requeues (
  event_id TEXT PRIMARY KEY REFERENCES verification_candidate_events(event_id),
  cause TEXT NOT NULL CHECK (cause = 'jury2_rejected')
);
CREATE TABLE IF NOT EXISTS verification_candidate_terminals (
  event_id TEXT PRIMARY KEY REFERENCES verification_candidate_events(event_id),
  resolution TEXT NOT NULL,
  assurance TEXT NOT NULL CHECK (assurance IN ('passed','not_evaluated','contested','pertinence_unchecked','pertinence_uncertain','non_crediting')),
  CHECK ((resolution = 'jury2_not_eligible' AND assurance = 'not_evaluated') OR (resolution = 'jury2_off' AND assurance = 'not_evaluated') OR (resolution = 'jury2_accepted' AND assurance = 'passed') OR (resolution = 'jury2_rejected_nonbinding' AND assurance = 'contested') OR (resolution = 'majority_fallback' AND assurance = 'contested') OR (resolution = 'jury2_technical' AND assurance = 'pertinence_unchecked') OR (resolution = 'jury2_provider_uncertain' AND assurance = 'pertinence_uncertain') OR (resolution IN ('jury1_technical','jury1_guard','no_consensus','jury2_rejected','cancelled') AND assurance = 'non_crediting'))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_verification_candidate_event_once
ON verification_candidate_events(candidate_id, event_type);

CREATE TABLE IF NOT EXISTS jury1_rejection_events (
  event_id TEXT PRIMARY KEY,
  logical_request_id TEXT NOT NULL UNIQUE REFERENCES llm_logical_requests(logical_request_id),
  state_cause TEXT NOT NULL CHECK (state_cause IN ('schema_invalid','evidence_cardinality_invalid','grounding_invalid','provenance_invalid')),
  cause TEXT NOT NULL CHECK (cause IN (
    'schema_invalid','evidence_cardinality_invalid','grounding_invalid','provenance_invalid',
    'grounding/empty_quotation','grounding/ambiguous_exact_raw_match','grounding/ambiguous_normalized_match','grounding/ungrounded_omission_marker','grounding/no_guarded_fuzzy_match','grounding/ambiguous_guarded_fuzzy_match','grounding/malformed_locator_result','grounding/invalid_locator_range','grounding/exact_locator_mismatch','grounding/normalized_locator_mismatch','grounding/fuzzy_locator_policy_violation','grounding/decision_or_context_invalid','grounding/duplicate_evidence_range','grounding/duplicate_evidence_text','grounding/evidence_outside_context'
  )),
  created_at TEXT NOT NULL
);

"""
