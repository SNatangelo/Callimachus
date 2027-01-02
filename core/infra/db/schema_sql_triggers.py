#!/usr/bin/env python3
# core/infra/db/schema_sql_triggers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Append-only and immutability trigger SQL for the run database."""

from __future__ import annotations

from .credential_observation_storage import CREDENTIAL_OBSERVATION_TRIGGERS
from .fetch_transport_storage import FETCH_TRANSPORT_TRIGGERS
from .integrity_storage import INTEGRITY_TRIGGERS_SQL
from .network_permission_storage import NETWORK_PERMISSION_TRIGGERS
from .resolve_transport_storage import RESOLVE_TRANSPORT_TRIGGERS
from .unit_progress_storage import UNIT_PROGRESS_TRIGGERS_SQL


APPEND_ONLY_TRIGGERS_SQL = (
    INTEGRITY_TRIGGERS_SQL
    + UNIT_PROGRESS_TRIGGERS_SQL
    + CREDENTIAL_OBSERVATION_TRIGGERS
    + NETWORK_PERMISSION_TRIGGERS
    + """
CREATE TRIGGER IF NOT EXISTS run_config_snapshot_no_update BEFORE UPDATE ON run_config_snapshot BEGIN SELECT RAISE(ABORT, 'run config snapshot is immutable'); END;
CREATE TRIGGER IF NOT EXISTS run_config_snapshot_no_delete BEFORE DELETE ON run_config_snapshot BEGIN SELECT RAISE(ABORT, 'run config snapshot is immutable'); END;
CREATE TRIGGER IF NOT EXISTS run_runtime_settings_no_delete BEFORE DELETE ON run_runtime_settings BEGIN SELECT RAISE(ABORT, 'run runtime settings singleton is required'); END;
CREATE TRIGGER IF NOT EXISTS run_runtime_debug_labels_insert_guard
BEFORE INSERT ON run_runtime_debug_labels
WHEN NOT EXISTS (
  SELECT 1 FROM run_runtime_settings
  WHERE singleton=1 AND debug_labels_present=1
    AND NEW.label_order < debug_labels_count
)
BEGIN
  SELECT RAISE(ABORT, 'debug label storage is inconsistent');
END;
CREATE TRIGGER IF NOT EXISTS phase_events_no_update
BEFORE UPDATE ON phase_events BEGIN
  SELECT RAISE(ABORT, 'phase_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS source_text_materialization_intents_no_update
BEFORE UPDATE ON source_text_materialization_intents BEGIN SELECT RAISE(ABORT, 'source text materialization intents are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_text_materialization_intent_flag_states_no_update
BEFORE UPDATE ON source_text_materialization_intent_flag_states BEGIN SELECT RAISE(ABORT, 'source text materialization intent flags are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_text_materialization_intent_flags_no_update
BEFORE UPDATE ON source_text_materialization_intent_flags BEGIN SELECT RAISE(ABORT, 'source text materialization intent flags are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_text_materialization_outcomes_no_update
BEFORE UPDATE ON source_text_materialization_outcomes BEGIN SELECT RAISE(ABORT, 'source text materialization outcomes are append-only'); END;
CREATE TRIGGER IF NOT EXISTS source_text_materialization_invalidations_no_update
BEFORE UPDATE ON source_text_materialization_invalidations BEGIN SELECT RAISE(ABORT, 'source text materialization invalidations are append-only'); END;
CREATE TRIGGER IF NOT EXISTS source_text_materialization_invalidations_no_delete
BEFORE DELETE ON source_text_materialization_invalidations BEGIN SELECT RAISE(ABORT, 'source text materialization invalidations are append-only'); END;

CREATE TRIGGER IF NOT EXISTS phase_events_no_delete
BEFORE DELETE ON phase_events BEGIN
  SELECT RAISE(ABORT, 'phase_events is append-only');
END;

CREATE TRIGGER IF NOT EXISTS phase_event_session_created_no_update BEFORE UPDATE ON phase_event_session_created BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_session_created_no_delete BEFORE DELETE ON phase_event_session_created BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_session_created_kind_guard BEFORE INSERT ON phase_event_session_created WHEN NOT EXISTS (SELECT 1 FROM phase_events WHERE event_id=NEW.event_id AND detail_kind='session_created') BEGIN SELECT RAISE(ABORT, 'phase event detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_session_resumed_no_update BEFORE UPDATE ON phase_event_session_resumed BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_session_resumed_no_delete BEFORE DELETE ON phase_event_session_resumed BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_session_resumed_kind_guard BEFORE INSERT ON phase_event_session_resumed WHEN NOT EXISTS (SELECT 1 FROM phase_events WHERE event_id=NEW.event_id AND detail_kind='session_resumed') BEGIN SELECT RAISE(ABORT, 'phase event detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_pause_no_update BEFORE UPDATE ON phase_event_pause BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_pause_no_delete BEFORE DELETE ON phase_event_pause BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_pause_kind_guard BEFORE INSERT ON phase_event_pause WHEN NOT EXISTS (SELECT 1 FROM phase_events WHERE event_id=NEW.event_id AND detail_kind='pause') BEGIN SELECT RAISE(ABORT, 'phase event detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_restart_no_update BEFORE UPDATE ON phase_event_restart BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_restart_no_delete BEFORE DELETE ON phase_event_restart BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_restart_kind_guard BEFORE INSERT ON phase_event_restart WHEN NOT EXISTS (SELECT 1 FROM phase_events WHERE event_id=NEW.event_id AND detail_kind='restart') BEGIN SELECT RAISE(ABORT, 'phase event detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_gate_failure_no_update BEFORE UPDATE ON phase_event_gate_failure BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_gate_failure_no_delete BEFORE DELETE ON phase_event_gate_failure BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_gate_failure_kind_guard BEFORE INSERT ON phase_event_gate_failure WHEN NOT EXISTS (SELECT 1 FROM phase_events WHERE event_id=NEW.event_id AND detail_kind='gate_failure') BEGIN SELECT RAISE(ABORT, 'phase event detail kind mismatch'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_frozen_fork_no_update BEFORE UPDATE ON phase_event_frozen_fork BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_frozen_fork_no_delete BEFORE DELETE ON phase_event_frozen_fork BEGIN SELECT RAISE(ABORT, 'phase event details are append-only'); END;
CREATE TRIGGER IF NOT EXISTS phase_event_frozen_fork_kind_guard BEFORE INSERT ON phase_event_frozen_fork WHEN NOT EXISTS (SELECT 1 FROM phase_events WHERE event_id=NEW.event_id AND detail_kind='frozen_fork') BEGIN SELECT RAISE(ABORT, 'phase event detail kind mismatch'); END;

CREATE TRIGGER IF NOT EXISTS verification_pair_transitions_no_update
BEFORE UPDATE ON verification_pair_transitions BEGIN
  SELECT RAISE(ABORT, 'verification_pair_transitions is append-only');
END;

CREATE TRIGGER IF NOT EXISTS verification_pair_transitions_no_delete
BEFORE DELETE ON verification_pair_transitions BEGIN
  SELECT RAISE(ABORT, 'verification_pair_transitions is append-only');
END;

CREATE TRIGGER IF NOT EXISTS verification_candidates_no_update
BEFORE UPDATE ON verification_candidates BEGIN
  SELECT RAISE(ABORT, 'verification_candidates is append-only');
END;
CREATE TRIGGER IF NOT EXISTS verification_candidates_no_delete
BEFORE DELETE ON verification_candidates BEGIN
  SELECT RAISE(ABORT, 'verification_candidates is append-only');
END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_events_no_update
BEFORE UPDATE ON verification_candidate_events BEGIN
  SELECT RAISE(ABORT, 'verification_candidate_events is append-only');
END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_events_no_delete
BEFORE DELETE ON verification_candidate_events BEGIN
  SELECT RAISE(ABORT, 'verification_candidate_events is append-only');
END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_guard_rejections_no_update BEFORE UPDATE ON verification_candidate_guard_rejections BEGIN SELECT RAISE(ABORT, 'verification_candidate_guard_rejections is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_guard_rejections_no_delete BEFORE DELETE ON verification_candidate_guard_rejections BEGIN SELECT RAISE(ABORT, 'verification_candidate_guard_rejections is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_jury2_decisions_no_update BEFORE UPDATE ON verification_candidate_jury2_decisions BEGIN SELECT RAISE(ABORT, 'verification_candidate_jury2_decisions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_jury2_decisions_no_delete BEFORE DELETE ON verification_candidate_jury2_decisions BEGIN SELECT RAISE(ABORT, 'verification_candidate_jury2_decisions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_jury2_passage_decisions_no_update BEFORE UPDATE ON verification_candidate_jury2_passage_decisions BEGIN SELECT RAISE(ABORT, 'verification_candidate_jury2_passage_decisions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_jury2_passage_decisions_no_delete BEFORE DELETE ON verification_candidate_jury2_passage_decisions BEGIN SELECT RAISE(ABORT, 'verification_candidate_jury2_passage_decisions is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_jury2_technical_failures_no_update BEFORE UPDATE ON verification_candidate_jury2_technical_failures BEGIN SELECT RAISE(ABORT, 'verification_candidate_jury2_technical_failures is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_jury2_technical_failures_no_delete BEFORE DELETE ON verification_candidate_jury2_technical_failures BEGIN SELECT RAISE(ABORT, 'verification_candidate_jury2_technical_failures is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_requeues_no_update BEFORE UPDATE ON verification_candidate_requeues BEGIN SELECT RAISE(ABORT, 'verification_candidate_requeues is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_requeues_no_delete BEFORE DELETE ON verification_candidate_requeues BEGIN SELECT RAISE(ABORT, 'verification_candidate_requeues is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_terminals_no_update BEFORE UPDATE ON verification_candidate_terminals BEGIN SELECT RAISE(ABORT, 'verification_candidate_terminals is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_terminals_no_delete BEFORE DELETE ON verification_candidate_terminals BEGIN SELECT RAISE(ABORT, 'verification_candidate_terminals is append-only'); END;
CREATE TRIGGER IF NOT EXISTS jury1_rejection_events_no_update
BEFORE UPDATE ON jury1_rejection_events BEGIN
  SELECT RAISE(ABORT, 'jury1_rejection_events is append-only');
END;
CREATE TRIGGER IF NOT EXISTS jury1_rejection_events_no_delete
BEFORE DELETE ON jury1_rejection_events BEGIN
  SELECT RAISE(ABORT, 'jury1_rejection_events is append-only');
END;
CREATE TRIGGER IF NOT EXISTS llm_logical_requests_no_update
BEFORE UPDATE ON llm_logical_requests BEGIN
  SELECT RAISE(ABORT, 'llm_logical_requests is append-only');
END;
CREATE TRIGGER IF NOT EXISTS llm_logical_requests_no_delete
BEFORE DELETE ON llm_logical_requests BEGIN
  SELECT RAISE(ABORT, 'llm_logical_requests is append-only');
END;
CREATE TRIGGER IF NOT EXISTS llm_jury1_request_payloads_no_update BEFORE UPDATE ON llm_jury1_request_payloads BEGIN SELECT RAISE(ABORT, 'llm_jury1_request_payloads is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_jury1_request_payloads_no_delete BEFORE DELETE ON llm_jury1_request_payloads BEGIN SELECT RAISE(ABORT, 'llm_jury1_request_payloads is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_jury1_request_source_spans_no_update BEFORE UPDATE ON llm_jury1_request_source_spans BEGIN SELECT RAISE(ABORT, 'llm_jury1_request_source_spans is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_jury1_request_source_spans_no_delete BEFORE DELETE ON llm_jury1_request_source_spans BEGIN SELECT RAISE(ABORT, 'llm_jury1_request_source_spans is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_jury2_request_payloads_no_update BEFORE UPDATE ON llm_jury2_request_payloads BEGIN SELECT RAISE(ABORT, 'llm_jury2_request_payloads is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_jury2_request_payloads_no_delete BEFORE DELETE ON llm_jury2_request_payloads BEGIN SELECT RAISE(ABORT, 'llm_jury2_request_payloads is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_jury2_request_passages_no_update BEFORE UPDATE ON llm_jury2_request_passages BEGIN SELECT RAISE(ABORT, 'llm_jury2_request_passages is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_jury2_request_passages_no_delete BEFORE DELETE ON llm_jury2_request_passages BEGIN SELECT RAISE(ABORT, 'llm_jury2_request_passages is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_evidence_no_update BEFORE UPDATE ON verification_candidate_evidence BEGIN SELECT RAISE(ABORT, 'verification_candidate_evidence is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_evidence_no_delete BEFORE DELETE ON verification_candidate_evidence BEGIN SELECT RAISE(ABORT, 'verification_candidate_evidence is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_grounding_no_update BEFORE UPDATE ON verification_candidate_grounding BEGIN SELECT RAISE(ABORT, 'verification_candidate_grounding is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_candidate_grounding_no_delete BEFORE DELETE ON verification_candidate_grounding BEGIN SELECT RAISE(ABORT, 'verification_candidate_grounding is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_ledger_metadata_no_update BEFORE UPDATE ON verification_ledger_metadata BEGIN SELECT RAISE(ABORT, 'verification_ledger_metadata is append-only'); END;
CREATE TRIGGER IF NOT EXISTS verification_ledger_metadata_no_delete BEFORE DELETE ON verification_ledger_metadata BEGIN SELECT RAISE(ABORT, 'verification_ledger_metadata is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_attempts_no_update
BEFORE UPDATE ON llm_dispatch_attempts BEGIN
  SELECT RAISE(ABORT, 'llm_dispatch_attempts is append-only');
END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_attempts_no_delete
BEFORE DELETE ON llm_dispatch_attempts BEGIN
  SELECT RAISE(ABORT, 'llm_dispatch_attempts is append-only');
END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_events_no_update
BEFORE UPDATE ON llm_dispatch_events BEGIN
  SELECT RAISE(ABORT, 'llm_dispatch_events is append-only');
END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_events_no_delete
BEFORE DELETE ON llm_dispatch_events BEGIN
  SELECT RAISE(ABORT, 'llm_dispatch_events is append-only');
END;
CREATE TRIGGER IF NOT EXISTS llm_http_attempts_no_update BEFORE UPDATE ON llm_http_attempts BEGIN SELECT RAISE(ABORT, 'llm_http_attempts is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_http_attempts_no_delete BEFORE DELETE ON llm_http_attempts BEGIN SELECT RAISE(ABORT, 'llm_http_attempts is append-only'); END;
CREATE TRIGGER IF NOT EXISTS performance_spans_no_update BEFORE UPDATE ON performance_spans BEGIN SELECT RAISE(ABORT, 'performance_spans is immutable'); END;
CREATE TRIGGER IF NOT EXISTS performance_spans_no_delete BEFORE DELETE ON performance_spans BEGIN SELECT RAISE(ABORT, 'performance_spans is immutable'); END;
CREATE TRIGGER IF NOT EXISTS performance_snapshot_no_update BEFORE UPDATE ON performance_snapshot BEGIN SELECT RAISE(ABORT, 'performance_snapshot is immutable'); END;
CREATE TRIGGER IF NOT EXISTS performance_snapshot_no_delete BEFORE DELETE ON performance_snapshot BEGIN SELECT RAISE(ABORT, 'performance_snapshot is immutable'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_pacing_details_no_update BEFORE UPDATE ON llm_dispatch_pacing_details BEGIN SELECT RAISE(ABORT, 'llm_dispatch_pacing_details is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_pacing_details_no_delete BEFORE DELETE ON llm_dispatch_pacing_details BEGIN SELECT RAISE(ABORT, 'llm_dispatch_pacing_details is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_terminal_details_no_update BEFORE UPDATE ON llm_dispatch_terminal_details BEGIN SELECT RAISE(ABORT, 'llm_dispatch_terminal_details is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_terminal_details_no_delete BEFORE DELETE ON llm_dispatch_terminal_details BEGIN SELECT RAISE(ABORT, 'llm_dispatch_terminal_details is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_protocol_errors_no_update BEFORE UPDATE ON llm_dispatch_protocol_errors BEGIN SELECT RAISE(ABORT, 'llm_dispatch_protocol_errors is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_protocol_errors_no_delete BEFORE DELETE ON llm_dispatch_protocol_errors BEGIN SELECT RAISE(ABORT, 'llm_dispatch_protocol_errors is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_terminal_answers_no_update BEFORE UPDATE ON llm_dispatch_terminal_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_terminal_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_terminal_answers_no_delete BEFORE DELETE ON llm_dispatch_terminal_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_terminal_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_support_gate_answers_no_update BEFORE UPDATE ON llm_dispatch_support_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_support_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_support_gate_answers_no_delete BEFORE DELETE ON llm_dispatch_support_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_support_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_overclaim_gate_answers_no_update BEFORE UPDATE ON llm_dispatch_overclaim_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_overclaim_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_overclaim_gate_answers_no_delete BEFORE DELETE ON llm_dispatch_overclaim_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_overclaim_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_full_support_gate_answers_no_update BEFORE UPDATE ON llm_dispatch_full_support_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_full_support_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_full_support_gate_answers_no_delete BEFORE DELETE ON llm_dispatch_full_support_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_full_support_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_contrary_gate_answers_no_update BEFORE UPDATE ON llm_dispatch_contrary_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_contrary_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_contrary_gate_answers_no_delete BEFORE DELETE ON llm_dispatch_contrary_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_contrary_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_topic_gate_answers_no_update BEFORE UPDATE ON llm_dispatch_topic_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_topic_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_topic_gate_answers_no_delete BEFORE DELETE ON llm_dispatch_topic_gate_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_topic_gate_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_explanation_evidence_answers_no_update BEFORE UPDATE ON llm_dispatch_explanation_evidence_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_explanation_evidence_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_explanation_evidence_answers_no_delete BEFORE DELETE ON llm_dispatch_explanation_evidence_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_explanation_evidence_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_explanation_evidence_spans_no_update BEFORE UPDATE ON llm_dispatch_explanation_evidence_spans BEGIN SELECT RAISE(ABORT, 'llm_dispatch_explanation_evidence_spans is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_explanation_evidence_spans_no_delete BEFORE DELETE ON llm_dispatch_explanation_evidence_spans BEGIN SELECT RAISE(ABORT, 'llm_dispatch_explanation_evidence_spans is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_jury2_answers_no_update BEFORE UPDATE ON llm_dispatch_jury2_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_jury2_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_jury2_answers_no_delete BEFORE DELETE ON llm_dispatch_jury2_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_jury2_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_jury2_passage_answers_no_update BEFORE UPDATE ON llm_dispatch_jury2_passage_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_jury2_passage_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_jury2_passage_answers_no_delete BEFORE DELETE ON llm_dispatch_jury2_passage_answers BEGIN SELECT RAISE(ABORT, 'llm_dispatch_jury2_passage_answers is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_scheduler_controls_no_update BEFORE UPDATE ON llm_dispatch_scheduler_controls BEGIN SELECT RAISE(ABORT, 'llm_dispatch_scheduler_controls is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_scheduler_controls_no_delete BEFORE DELETE ON llm_dispatch_scheduler_controls BEGIN SELECT RAISE(ABORT, 'llm_dispatch_scheduler_controls is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_scheduler_cooldowns_no_update BEFORE UPDATE ON llm_dispatch_scheduler_cooldowns BEGIN SELECT RAISE(ABORT, 'llm_dispatch_scheduler_cooldowns is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_scheduler_cooldowns_no_delete BEFORE DELETE ON llm_dispatch_scheduler_cooldowns BEGIN SELECT RAISE(ABORT, 'llm_dispatch_scheduler_cooldowns is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_scheduler_lanes_no_update BEFORE UPDATE ON llm_dispatch_scheduler_lanes BEGIN SELECT RAISE(ABORT, 'llm_dispatch_scheduler_lanes is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_scheduler_lanes_no_delete BEFORE DELETE ON llm_dispatch_scheduler_lanes BEGIN SELECT RAISE(ABORT, 'llm_dispatch_scheduler_lanes is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_scheduler_profiles_no_update BEFORE UPDATE ON llm_dispatch_scheduler_profiles BEGIN SELECT RAISE(ABORT, 'llm_dispatch_scheduler_profiles is append-only'); END;
CREATE TRIGGER IF NOT EXISTS llm_dispatch_scheduler_profiles_no_delete BEFORE DELETE ON llm_dispatch_scheduler_profiles BEGIN SELECT RAISE(ABORT, 'llm_dispatch_scheduler_profiles is append-only'); END;
"""
    + RESOLVE_TRANSPORT_TRIGGERS + FETCH_TRANSPORT_TRIGGERS
)
