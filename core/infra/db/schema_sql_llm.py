#!/usr/bin/env python3
# core/infra/db/schema_sql_llm.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DDL for LLM dispatch, scheduler and performance tables."""

from __future__ import annotations


SCHEMA_SQL_LLM = """CREATE TABLE IF NOT EXISTS llm_dispatch_attempts (
  dispatch_attempt_id TEXT PRIMARY KEY,
  logical_request_id TEXT NOT NULL REFERENCES llm_logical_requests(logical_request_id),
  provider_id TEXT NOT NULL,
  model_id TEXT NOT NULL,
  credential_id TEXT NOT NULL,
  credential_fingerprint TEXT,
  lane_id TEXT NOT NULL,
  credential_cursor INTEGER NOT NULL CHECK (typeof(credential_cursor) = 'integer' AND credential_cursor >= 0),
  model_draw_index INTEGER NOT NULL CHECK (typeof(model_draw_index) = 'integer' AND model_draw_index >= 0),
  selection_hash TEXT NOT NULL,
  pacing_hash TEXT NOT NULL,
  prior_global_start_at TEXT,
  prior_model_start_at TEXT,
  next_eligible_at TEXT,
  global_interval_ms INTEGER NOT NULL CHECK (typeof(global_interval_ms) = 'integer' AND global_interval_ms >= 0),
  model_interval_ms INTEGER NOT NULL CHECK (typeof(model_interval_ms) = 'integer' AND model_interval_ms >= 0),
  queued_at TEXT NOT NULL,
  leased_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_dispatch_events (
  event_id TEXT PRIMARY KEY,
  logical_request_id TEXT NOT NULL REFERENCES llm_logical_requests(logical_request_id),
  dispatch_attempt_id TEXT REFERENCES llm_dispatch_attempts(dispatch_attempt_id),
  event_type TEXT NOT NULL CHECK (event_type IN (
    'leased','started','completed','failed','abandoned','pacing_wait'
  )),
  created_at TEXT NOT NULL,
  CHECK (
    (event_type = 'pacing_wait' AND dispatch_attempt_id IS NULL)
    OR (event_type <> 'pacing_wait' AND dispatch_attempt_id IS NOT NULL)
  )
);

CREATE TABLE IF NOT EXISTS llm_http_attempts (
  event_order INTEGER PRIMARY KEY AUTOINCREMENT,
  network_attempt_id TEXT NOT NULL UNIQUE CHECK(length(trim(network_attempt_id)) > 0),
  logical_request_id TEXT,
  dispatch_attempt_id TEXT,
  jury_stage TEXT CHECK(jury_stage IS NULL OR jury_stage IN (
    'support_gate','overclaim_gate','full_support_gate','contrary_gate','topic_gate',
    'explanation_evidence','jury2'
  )),
  provider_id TEXT,
  model_id TEXT,
  credential_alias TEXT,
  credential_fingerprint TEXT,
  lane_id TEXT,
  started_at_ms REAL CHECK(started_at_ms IS NULL OR (typeof(started_at_ms) IN ('integer','real') AND started_at_ms >= 0)),
  endpoint_url TEXT NOT NULL CHECK(length(trim(endpoint_url)) > 0),
  attempt_number INTEGER NOT NULL CHECK(typeof(attempt_number)='integer' AND attempt_number >= 1),
  outcome TEXT NOT NULL CHECK(outcome IN ('response','http_error','invalid_response','network_error')),
  http_status INTEGER CHECK(http_status IS NULL OR (typeof(http_status)='integer' AND http_status BETWEEN 100 AND 599)),
  retryable INTEGER CHECK(retryable IS NULL OR retryable IN (0,1)),
  error_type TEXT CHECK(error_type IS NULL OR length(trim(error_type)) > 0),
  duration_ms REAL NOT NULL CHECK(typeof(duration_ms) IN ('integer','real') AND duration_ms >= 0),
  prompt_cache_hit_tokens INTEGER CHECK(
    prompt_cache_hit_tokens IS NULL OR (
      typeof(prompt_cache_hit_tokens)='integer' AND prompt_cache_hit_tokens >= 0
    )
  ),
  prompt_cache_miss_tokens INTEGER CHECK(
    prompt_cache_miss_tokens IS NULL OR (
      typeof(prompt_cache_miss_tokens)='integer' AND prompt_cache_miss_tokens >= 0
    )
  ),
  created_at TEXT NOT NULL,
  CHECK(
    (outcome='response' AND http_status IS NOT NULL AND retryable IS NULL AND error_type IS NULL)
    OR (outcome='http_error' AND http_status IS NOT NULL AND retryable IS NOT NULL AND error_type IS NULL)
    OR (outcome IN ('invalid_response','network_error') AND http_status IS NULL AND retryable IS NOT NULL AND error_type IS NOT NULL)
  ),
  CHECK(
    (prompt_cache_hit_tokens IS NULL AND prompt_cache_miss_tokens IS NULL)
    OR (
      outcome='response' AND prompt_cache_hit_tokens IS NOT NULL
      AND prompt_cache_miss_tokens IS NOT NULL
    )
  )
);

CREATE TABLE IF NOT EXISTS llm_dispatch_pacing_details (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_events(event_id),
  pacing_hash TEXT NOT NULL CHECK (length(pacing_hash) = 64 AND pacing_hash NOT GLOB '*[^0-9a-f]*'),
  prior_global_start_at TEXT CHECK (prior_global_start_at IS NULL OR length(trim(prior_global_start_at)) > 0),
  prior_model_start_at TEXT CHECK (prior_model_start_at IS NULL OR length(trim(prior_model_start_at)) > 0),
  next_eligible_at TEXT NOT NULL CHECK (length(trim(next_eligible_at)) > 0),
  global_interval_ms INTEGER NOT NULL CHECK (typeof(global_interval_ms) = 'integer' AND global_interval_ms >= 0),
  model_interval_ms INTEGER NOT NULL CHECK (typeof(model_interval_ms) = 'integer' AND model_interval_ms >= 0)
);
CREATE TABLE IF NOT EXISTS llm_dispatch_terminal_details (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_events(event_id),
  technical_result TEXT NOT NULL CHECK (technical_result IN (
    'answer_received','not_started','protocol_invalid','rate_limited',
    'credential_invalid','lane_unavailable','timeout','transport',
    'provider_failure','context_window_exceeded'
  )),
  http_status INTEGER CHECK (http_status IS NULL OR (typeof(http_status) = 'integer' AND http_status BETWEEN 100 AND 599)),
  latency_ms REAL CHECK (latency_ms IS NULL OR (typeof(latency_ms) IN ('integer','real') AND latency_ms >= 0)),
  retry_cause TEXT CHECK (retry_cause IS NULL OR retry_cause IN (
    'rate_limited','credential_invalid','lane_unavailable','timeout',
    'transport','provider_failure','context_window_exceeded','lease_expired'
  )),
  answer_hash TEXT CHECK (answer_hash IS NULL OR (length(answer_hash) = 64 AND answer_hash NOT GLOB '*[^0-9a-f]*')),
  retry_after_seconds INTEGER CHECK (retry_after_seconds IS NULL OR (typeof(retry_after_seconds) = 'integer' AND retry_after_seconds >= 0))
);
CREATE TABLE IF NOT EXISTS llm_dispatch_protocol_errors (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_details(event_id),
  error_code TEXT NOT NULL CHECK(error_code IN (
    'contract_invalid','evidence_basis_missing',
    'evidence_cardinality_exceeded','evidence_non_decidable_nonempty',
    'evidence_span_overlap','invalid_utf8_payload','json_duplicate_keys',
    'json_object_ambiguous','json_object_missing','json_wrapper_competing',
    'json_wrapper_extra_value','non_decidable_reason_invalid',
    'response_boolean_invalid','response_content_empty','response_expected_null',
    'response_fields_invalid','response_list_duplicate',
    'response_string_invalid','response_string_list_invalid'
  )),
  response_hash TEXT CHECK(
    response_hash IS NULL OR (
      length(response_hash) = 64
      AND response_hash NOT GLOB '*[^0-9a-f]*'
    )
  )
);
CREATE TABLE IF NOT EXISTS llm_dispatch_terminal_answers (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_details(event_id),
  logical_request_id TEXT NOT NULL REFERENCES llm_logical_requests(logical_request_id),
  payload_fingerprint TEXT NOT NULL CHECK (length(payload_fingerprint) = 64 AND payload_fingerprint NOT GLOB '*[^0-9a-f]*'),
  answer_hash TEXT NOT NULL CHECK (length(answer_hash) = 64 AND answer_hash NOT GLOB '*[^0-9a-f]*')
);
CREATE TABLE IF NOT EXISTS llm_dispatch_support_gate_answers (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_answers(event_id),
  source_supports_any INTEGER NOT NULL CHECK(source_supports_any IN (0,1))
);
CREATE TABLE IF NOT EXISTS llm_dispatch_overclaim_gate_answers (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_answers(event_id),
  answer INTEGER NOT NULL CHECK(answer IN (0,1))
);
CREATE TABLE IF NOT EXISTS llm_dispatch_full_support_gate_answers (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_answers(event_id),
  source_supports_fully INTEGER NOT NULL CHECK(source_supports_fully IN (0,1))
);
CREATE TABLE IF NOT EXISTS llm_dispatch_contrary_gate_answers (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_answers(event_id),
  paper_demonstrates_opposite INTEGER NOT NULL CHECK(paper_demonstrates_opposite IN (0,1))
);
CREATE TABLE IF NOT EXISTS llm_dispatch_topic_gate_answers (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_answers(event_id),
  same_specific_subject INTEGER NOT NULL CHECK(same_specific_subject IN (0,1))
);
CREATE TABLE IF NOT EXISTS llm_dispatch_explanation_evidence_answers (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_answers(event_id),
  reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
  supported_content TEXT CHECK(
    supported_content IS NULL OR length(trim(supported_content)) > 0
  ),
  unsupported_content TEXT CHECK(
    unsupported_content IS NULL OR length(trim(unsupported_content)) > 0
  ),
  incompatible_proposition TEXT CHECK(
    incompatible_proposition IS NULL OR length(trim(incompatible_proposition)) > 0
  ),
  non_decidable_reason TEXT CHECK(non_decidable_reason IS NULL OR non_decidable_reason IN (
    'material_limit','no_consensus','verification_unavailable','retrieval_limit'
  )),
  evidence_span_count INTEGER NOT NULL CHECK(
    typeof(evidence_span_count) = 'integer'
    AND evidence_span_count >= 0
    AND evidence_span_count <= 6
  ),
  citation_role TEXT CHECK(citation_role IS NULL OR citation_role IN (
    'finding','position','premise','method_or_object','example'
  )),
  discrepancies_json TEXT CHECK(discrepancies_json IS NULL OR (
    json_valid(discrepancies_json) AND json_type(discrepancies_json) = 'array'
    AND json_array_length(discrepancies_json) BETWEEN 1 AND 3
  )),
  diagnostics_status TEXT CHECK(
    diagnostics_status IS NULL
    OR (diagnostics_status = 'invalid' AND citation_role IS NULL AND discrepancies_json IS NULL)
  ),
  CHECK (
    non_decidable_reason IS NULL
    OR (
      supported_content IS NULL
      AND unsupported_content IS NULL
      AND incompatible_proposition IS NULL
      AND evidence_span_count = 0
      AND citation_role IS NULL
      AND discrepancies_json IS NULL
      AND diagnostics_status IS NULL
    )
  )
);
CREATE TABLE IF NOT EXISTS llm_dispatch_explanation_evidence_spans (
  event_id TEXT NOT NULL REFERENCES llm_dispatch_explanation_evidence_answers(event_id),
  span_order INTEGER NOT NULL CHECK(typeof(span_order) = 'integer' AND span_order >= 0),
  span_id TEXT NOT NULL CHECK(length(trim(span_id)) > 0),
  PRIMARY KEY(event_id, span_order),
  UNIQUE(event_id, span_id)
);
CREATE TABLE IF NOT EXISTS llm_dispatch_jury2_answers (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_answers(event_id),
  passages_fit_claim INTEGER NOT NULL CHECK (passages_fit_claim IN (0,1)),
  provider_uncertain INTEGER NOT NULL CHECK(provider_uncertain IN (0,1))
);
CREATE TABLE IF NOT EXISTS llm_dispatch_jury2_passage_answers (
  event_id TEXT NOT NULL REFERENCES llm_dispatch_jury2_answers(event_id),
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
CREATE TABLE IF NOT EXISTS llm_dispatch_scheduler_controls (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_terminal_details(event_id),
  source_event_id TEXT NOT NULL CHECK (source_event_id = event_id)
);
CREATE TABLE IF NOT EXISTS llm_dispatch_scheduler_cooldowns (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_scheduler_controls(event_id),
  credential_id TEXT NOT NULL CHECK (length(trim(credential_id)) > 0),
  model_id TEXT NOT NULL CHECK (length(trim(model_id)) > 0),
  next_eligible_at INTEGER CHECK (next_eligible_at IS NULL OR (typeof(next_eligible_at) = 'integer' AND next_eligible_at >= 0)),
  status TEXT NOT NULL CHECK (status IN ('cooldown','quarantined','cleared')),
  disabled INTEGER NOT NULL CHECK (disabled IN (0,1)), reason TEXT,
  state_next_eligible_at INTEGER CHECK (state_next_eligible_at IS NULL OR (typeof(state_next_eligible_at) = 'integer' AND state_next_eligible_at >= 0)),
  policy_version TEXT, last_applied_seconds INTEGER CHECK (last_applied_seconds IS NULL OR (typeof(last_applied_seconds) = 'integer' AND last_applied_seconds >= 0)),
  learned_seconds INTEGER CHECK (learned_seconds IS NULL OR (typeof(learned_seconds) = 'integer' AND learned_seconds >= 0)),
  post_cooldown_successes INTEGER CHECK (post_cooldown_successes IS NULL OR (typeof(post_cooldown_successes) = 'integer' AND post_cooldown_successes >= 0)),
  CHECK (
    (status = 'quarantined' AND disabled = 1 AND reason = 'credential_invalid' AND next_eligible_at IS NULL AND state_next_eligible_at IS NULL AND policy_version IS NULL AND last_applied_seconds IS NULL AND learned_seconds IS NULL AND post_cooldown_successes IS NULL)
    OR (status = 'cooldown' AND disabled = 0 AND reason = 'rate_limited' AND next_eligible_at = state_next_eligible_at * 1000 AND state_next_eligible_at IS NOT NULL AND length(trim(policy_version)) > 0 AND post_cooldown_successes IS NOT NULL)
    OR (status = 'cleared' AND disabled = 0 AND reason IS NULL AND next_eligible_at IS NULL AND state_next_eligible_at IS NOT NULL AND length(trim(policy_version)) > 0 AND post_cooldown_successes IS NOT NULL)
  )
);
CREATE TABLE IF NOT EXISTS llm_dispatch_scheduler_lanes (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_scheduler_controls(event_id), credential_id TEXT NOT NULL,
  model_id TEXT NOT NULL, lane_id TEXT NOT NULL,
  available INTEGER NOT NULL CHECK (available = 0),
  CHECK (length(trim(credential_id)) > 0 AND length(trim(model_id)) > 0 AND length(trim(lane_id)) > 0)
);
CREATE TABLE IF NOT EXISTS llm_dispatch_scheduler_profiles (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_scheduler_controls(event_id), provider_id TEXT NOT NULL,
  credential_fingerprint TEXT NOT NULL CHECK (length(credential_fingerprint) = 64 AND credential_fingerprint NOT GLOB '*[^0-9a-f]*'),
  model_id TEXT NOT NULL, profile_version TEXT NOT NULL,
  baseline_seconds INTEGER NOT NULL CHECK (typeof(baseline_seconds) = 'integer' AND baseline_seconds >= 0),
  multiplier INTEGER NOT NULL CHECK (typeof(multiplier) = 'integer' AND multiplier >= 1),
  local_max_seconds INTEGER NOT NULL CHECK (typeof(local_max_seconds) = 'integer' AND local_max_seconds >= baseline_seconds),
  stable_successes INTEGER NOT NULL CHECK (typeof(stable_successes) = 'integer' AND stable_successes >= 0),
  CHECK (length(trim(provider_id)) > 0 AND length(trim(model_id)) > 0 AND length(trim(profile_version)) > 0)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_llm_dispatch_event_once
ON llm_dispatch_events(dispatch_attempt_id, event_type)
WHERE dispatch_attempt_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_llm_dispatch_terminal_once
ON llm_dispatch_events(dispatch_attempt_id)
WHERE event_type IN ('completed','failed','abandoned');

-- The only mutable technical projection.  It is deliberately separate from
-- immutable attempts so a retry can be admitted only after release/terminal.
CREATE TABLE IF NOT EXISTS llm_dispatch_leases (
  logical_request_id TEXT PRIMARY KEY REFERENCES llm_logical_requests(logical_request_id),
  dispatch_attempt_id TEXT NOT NULL REFERENCES llm_dispatch_attempts(dispatch_attempt_id),
  status TEXT NOT NULL CHECK (status IN ('live','released','terminal')),
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_llm_dispatch_attempts_request
ON llm_dispatch_attempts(logical_request_id, created_at);

CREATE TABLE IF NOT EXISTS performance_snapshot (
  session_id TEXT PRIMARY KEY REFERENCES run_sessions(session_id),
  recorded_at TEXT NOT NULL,
  span_count INTEGER NOT NULL CHECK(typeof(span_count)='integer' AND span_count >= 0)
);
CREATE TABLE IF NOT EXISTS performance_spans (
  session_id TEXT NOT NULL REFERENCES performance_snapshot(session_id),
  phase TEXT NOT NULL CHECK(length(trim(phase)) > 0),
  span_key_present INTEGER NOT NULL CHECK(span_key_present IN (0,1)),
  span_key TEXT NOT NULL,
  sample_count INTEGER NOT NULL CHECK(typeof(sample_count)='integer' AND sample_count >= 1),
  total_seconds REAL NOT NULL CHECK(typeof(total_seconds) IN ('integer','real') AND total_seconds >= 0),
  max_seconds REAL NOT NULL CHECK(typeof(max_seconds) IN ('integer','real') AND max_seconds >= 0 AND max_seconds <= total_seconds),
  recorded_at TEXT NOT NULL,
  PRIMARY KEY(session_id, phase, span_key_present, span_key),
  CHECK((span_key_present=0 AND span_key='') OR (span_key_present=1 AND length(trim(span_key)) > 0))
);
"""
