# core/infra/db/dispatch/constants.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed vocabularies and field lists of the dispatch ledger."""

from __future__ import annotations

import re


_CREDENTIAL_ALIAS_RE = re.compile(
    r"^[A-Za-z0-9_.-]+:(?:[1-9][0-9]*|credentialless)$"
)
_PROVIDER_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_FAILURE_TECHNICAL_RESULTS = frozenset(
    {
        "protocol_invalid",
        "rate_limited",
        "credential_invalid",
        "lane_unavailable",
        "timeout",
        "transport",
        "provider_failure",
        "context_window_exceeded",
    }
)
_RETRY_CAUSES = frozenset(
    {
        "rate_limited",
        "credential_invalid",
        "lane_unavailable",
        "timeout",
        "transport",
        "provider_failure",
        "context_window_exceeded",
        "lease_expired",
    }
)
_PROTOCOL_ERROR_CODES = frozenset(
    {
        "contract_invalid",
        "evidence_basis_missing",
        "evidence_cardinality_exceeded",
        "evidence_non_decidable_nonempty",
        "evidence_span_overlap",
        "invalid_utf8_payload",
        "json_duplicate_keys",
        "json_object_ambiguous",
        "json_object_missing",
        "json_wrapper_competing",
        "json_wrapper_extra_value",
        "non_decidable_reason_invalid",
        "response_boolean_invalid",
        "response_content_empty",
        "response_expected_null",
        "response_fields_invalid",
        "response_list_duplicate",
        "response_string_invalid",
        "response_string_list_invalid",
    }
)
_SOURCE_NON_DECIDABLE_REASONS = frozenset(
    {"material_limit", "no_consensus", "verification_unavailable", "retrieval_limit"}
)
_REQUEST_FIELDS = (
    "logical_request_id",
    "claim_id",
    "ref_id",
    "scope",
    "input_generation",
    "candidate_id",
    "candidate_cycle",
    "stage",
    "payload_hash",
    "source_hash",
    "context_hash",
    "retrieval_hash",
    "prompt_hash",
    "model_hash",
    "policy_hash",
)
_TERMINAL_RESULTS = frozenset({"completed", "failed", "abandoned"})
# The one boolean each Jury1 gate answers.
_GATE_FIELDS = {
    "support_gate": "source_supports_any",
    "overclaim_gate": "answer",
    "full_support_gate": "source_supports_fully",
    "contrary_gate": "paper_demonstrates_opposite",
    "topic_gate": "same_specific_subject",
}
_JURY1_FLOW_STAGES = frozenset(_GATE_FIELDS) | {"explanation_evidence"}
_REQUEST_STAGES = _JURY1_FLOW_STAGES | {"jury2"}

