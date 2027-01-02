# core/verify/claim_evidence/contracts/jury1_flow.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Frozen contracts for independent holistic Jury1 calls."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..domain.types import (
    CITATION_ROLES,
    DIAGNOSTICS_INVALID,
    DISCREPANCIES,
    MAX_DISCREPANCIES,
)
from ..domain.jury1_flow import (
    ContraryGateDecision,
    ExplanationEvidenceDecision,
    FullSupportGateDecision,
    OverclaimGateDecision,
    SOURCE_NON_DECIDABLE_REASONS,
    SupportGateDecision,
    TopicGateDecision,
)
from .prompt_loader import load_jury1_flow_prompt_spec
from .schema import (
    ContractError,
    _decode_single_object,
    exact_object,
    model_text,
    nonempty_string,
    require_storable,
    unique_nonempty_strings,
)


JURY1_FLOW_PROMPT_SPEC = load_jury1_flow_prompt_spec(
    Path(__file__).with_name("prompts") / "jury1.json",
    "jury1_flow_prompt",
)
JURY1_FLOW_SYSTEM_PROMPT = JURY1_FLOW_PROMPT_SPEC.system_prompt
JURY1_FLOW_TASKS = frozenset(
    task_id for task_id, _ in JURY1_FLOW_PROMPT_SPEC.tasks
)

# Public aliases retained within the current API surface.
JURY1_PROMPT_SPEC = JURY1_FLOW_PROMPT_SPEC
JURY1_SYSTEM_PROMPT = JURY1_FLOW_SYSTEM_PROMPT

_OUTCOMES = frozenset(
    {"supports", "overclaim", "partial", "contradicts", "related", "off_topic"}
)
_DIAGNOSTIC_FIELDS = frozenset({"citation_role", "discrepancies"})
_MAX_EVIDENCE_SPANS = 6
# The payload opens with these fields, in this order.
_SOURCE_FIELDS = ("source_spans", "source_hash", "cited_source_mode")
_CLAIM_FIELDS = ("claim", "claim_context", "citation_marker")


def build_jury1_flow_payload(
    *,
    task_id: str,
    cited_source_mode: str,
    source_hash: str,
    source_spans: Sequence[Mapping[str, Any]],
    claim: str,
    claim_context: str,
    citation_marker: str,
    determined_outcome: str | None = None,
) -> dict[str, Any]:
    """Build one independently replayable source-first exact-claim payload."""
    if task_id not in JURY1_FLOW_TASKS:
        raise ContractError("Jury1 flow task is invalid")
    if cited_source_mode not in {"full_text", "extractive_rag"}:
        raise ContractError("cited_source_mode is invalid")
    if (
        not isinstance(source_hash, str)
        or len(source_hash) != 64
        or any(character not in "0123456789abcdef" for character in source_hash)
    ):
        raise ContractError("source_hash is invalid")

    if task_id == "explanation_evidence":
        if determined_outcome not in _OUTCOMES:
            raise ContractError("determined_outcome is invalid")
    elif determined_outcome is not None:
        raise ContractError("determined_outcome is only valid after classification")
    return {
        "source_spans": _source_spans(source_spans),
        "source_hash": source_hash,
        "cited_source_mode": cited_source_mode,
        "claim": nonempty_string(claim, "claim"),
        "claim_context": nonempty_string(claim_context, "claim_context"),
        "citation_marker": nonempty_string(citation_marker, "citation_marker"),
        **_task_part(task_id, determined_outcome),
    }


def _task_part(task_id: str, determined_outcome: str | None) -> dict[str, Any]:
    part: dict[str, Any] = {"task": {
        "task_id": task_id,
        "instructions": JURY1_FLOW_PROMPT_SPEC.task_prompt(task_id),
    }}
    if determined_outcome is not None:
        part["determined_outcome"] = determined_outcome
    return part


def build_jury1_flow_prompt(**values: Any) -> tuple[str, str]:
    payload = build_jury1_flow_payload(**values)
    return JURY1_FLOW_SYSTEM_PROMPT, _wire_text(payload)


def jury1_cache_breaks(payload: Mapping[str, Any]) -> tuple[int, int]:
    """Offsets in the encoded payload where the source and the claim part end.

    The source part is the same for every claim citing the source, the claim
    part for every call of the pair; only the task part changes.  An object
    cut to its first fields encodes to the same length as that prefix of the
    whole: its closing brace stands for the comma that follows.
    """
    source = {name: payload[name] for name in _SOURCE_FIELDS}
    claim = {name: payload[name] for name in _CLAIM_FIELDS}
    return len(_wire_text(source)), len(_wire_text({**source, **claim}))


def jury1_largest_payload_bytes(payload: Mapping[str, Any]) -> int:
    """UTF-8 size of the longest payload any call of the same cycle can send."""
    shared = {name: payload[name] for name in (*_SOURCE_FIELDS, *_CLAIM_FIELDS)}
    outcome = max(_OUTCOMES, key=len)
    task = max(
        len(_wire_text(_task_part(
            task_id, outcome if task_id == "explanation_evidence" else None,
        )).encode("utf-8"))
        for task_id in JURY1_FLOW_TASKS
    )
    # Two objects joined into one: "}{" becomes a comma.
    return len(_wire_text(shared).encode("utf-8")) + task - 1


def _wire_text(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _boolean_gate_schema(field: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {field: {"type": "boolean"}},
        "required": [field],
        "additionalProperties": False,
    }


# Output shapes of the boolean gates, offered to providers that can enforce a
# JSON Schema at the transport level.  The parsers below remain the authority.
JURY1_GATE_OUTPUT_SCHEMAS: Mapping[str, Mapping[str, Any]] = {
    "support_gate": _boolean_gate_schema("source_supports_any"),
    "overclaim_gate": _boolean_gate_schema("answer"),
    "full_support_gate": _boolean_gate_schema("source_supports_fully"),
    "contrary_gate": _boolean_gate_schema("paper_demonstrates_opposite"),
    "topic_gate": _boolean_gate_schema("same_specific_subject"),
}
_TEXT = {"type": "string"}
_OPTIONAL_TEXT = {"type": ["string", "null"]}
# Same purpose for the explanation, in the field order the task prompt shows.
# One shape for every outcome: which text fields an outcome needs is checked
# only after parsing.  The two descriptive labels stay loose, because the parser
# keeps the verdict when they are missing or unknown.
JURY1_EXPLANATION_OUTPUT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "reason": _TEXT,
        "supported_content": _OPTIONAL_TEXT,
        "unsupported_content": _OPTIONAL_TEXT,
        "incompatible_proposition": _OPTIONAL_TEXT,
        "citation_role": _OPTIONAL_TEXT,
        "discrepancies": {"type": "array", "items": _TEXT},
        "evidence_span_ids": {
            "type": "array", "maxItems": _MAX_EVIDENCE_SPANS, "items": _TEXT,
        },
        "non_decidable_reason": {
            "type": ["string", "null"],
            "enum": [*sorted(SOURCE_NON_DECIDABLE_REASONS), None],
        },
    },
    "required": [
        "reason", "supported_content", "unsupported_content",
        "incompatible_proposition", "evidence_span_ids", "non_decidable_reason",
    ],
    "additionalProperties": False,
}


def parse_support_gate_response(value: Any) -> SupportGateDecision:
    answer = exact_object(value, frozenset({"source_supports_any"}))
    return SupportGateDecision(_boolean(answer["source_supports_any"], "source_supports_any"))


def parse_overclaim_gate_response(value: Any) -> OverclaimGateDecision:
    answer = exact_object(value, frozenset({"answer"}))
    return OverclaimGateDecision(_boolean(answer["answer"], "answer"))


def parse_full_support_gate_response(value: Any) -> FullSupportGateDecision:
    answer = exact_object(value, frozenset({"source_supports_fully"}))
    return FullSupportGateDecision(
        _boolean(answer["source_supports_fully"], "source_supports_fully")
    )


def parse_contrary_gate_response(value: Any) -> ContraryGateDecision:
    answer = exact_object(value, frozenset({"paper_demonstrates_opposite"}))
    return ContraryGateDecision(
        _boolean(answer["paper_demonstrates_opposite"], "paper_demonstrates_opposite")
    )


def parse_topic_gate_response(value: Any) -> TopicGateDecision:
    answer = exact_object(value, frozenset({"same_specific_subject"}))
    return TopicGateDecision(
        _boolean(answer["same_specific_subject"], "same_specific_subject")
    )


def parse_explanation_evidence_response(value: Any) -> ExplanationEvidenceDecision:
    value, diagnostics = _split_diagnostics(value)
    answer = exact_object(
        value,
        frozenset(
            {
                "reason",
                "supported_content",
                "unsupported_content",
                "incompatible_proposition",
                "evidence_span_ids",
                "non_decidable_reason",
            }
        ),
    )
    reason = model_text(answer["reason"], "reason")
    supported = _optional_text(answer["supported_content"], "supported_content")
    unsupported = _optional_text(
        answer["unsupported_content"], "unsupported_content"
    )
    incompatible = _optional_text(
        answer["incompatible_proposition"], "incompatible_proposition"
    )
    evidence = unique_nonempty_strings(
        answer["evidence_span_ids"], "evidence_span_ids"
    )
    for span_id in evidence:
        require_storable(span_id, "evidence_span_ids")
    if len(evidence) > _MAX_EVIDENCE_SPANS:
        raise ContractError(
            "explanation evidence exceeds six spans",
            code="evidence_cardinality_exceeded",
        )
    non_decidable = _non_decidable_reason(answer["non_decidable_reason"])
    if non_decidable is not None and (
        supported is not None
        or unsupported is not None
        or incompatible is not None
        or evidence
    ):
        raise ContractError(
            "non-decidable explanation must not contain semantic fields or evidence",
            code="evidence_non_decidable_nonempty",
        )
    citation_role, discrepancies, status = (
        (None, (), None)
        if non_decidable is not None
        else _diagnostics(diagnostics)
    )
    return ExplanationEvidenceDecision(
        reason,
        supported,
        unsupported,
        incompatible,
        evidence,
        non_decidable,
        citation_role=citation_role,
        discrepancies=discrepancies,
        diagnostics_status=status,
    )


def _split_diagnostics(value: Any) -> tuple[Any, Mapping[str, Any]]:
    """Separate optional descriptive diagnostics from the strict decision keys."""
    if isinstance(value, str):
        value = _decode_single_object(value)
        if not isinstance(value, dict):
            raise ContractError(
                "response fields must be exact",
                code="response_fields_invalid",
            )
    if not isinstance(value, dict):
        return value, {}
    return (
        {key: item for key, item in value.items() if key not in _DIAGNOSTIC_FIELDS},
        {key: value[key] for key in _DIAGNOSTIC_FIELDS if key in value},
    )


def _diagnostics(
    values: Mapping[str, Any],
) -> tuple[str | None, tuple[str, ...], str | None]:
    """Parse descriptive diagnostics, degrading visibly instead of rejecting."""
    invalid = (None, (), DIAGNOSTICS_INVALID)
    if set(values) != _DIAGNOSTIC_FIELDS:
        return invalid
    role = values["citation_role"]
    labels = values["discrepancies"]
    if role is not None and (type(role) is not str or role not in CITATION_ROLES):
        return invalid
    if (
        type(labels) is not list
        or len(labels) > MAX_DISCREPANCIES
        or any(type(item) is not str or item not in DISCREPANCIES for item in labels)
        or len(set(labels)) != len(labels)
    ):
        return invalid
    return role, tuple(labels), None


def _boolean(value: Any, field: str) -> bool:
    if type(value) is not bool:
        raise ContractError(
            f"{field} must be boolean",
            code="response_boolean_invalid",
        )
    return value


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    return model_text(value, field)


def _source_spans(
    value: Sequence[Mapping[str, Any]],
) -> list[dict[str, str]]:
    if not isinstance(value, (list, tuple)) or not value:
        raise ContractError("source_spans must be non-empty")
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, Mapping) or set(item) != {"span_id", "text"}:
            raise ContractError("source span fields must be exact")
        span_id = nonempty_string(item["span_id"], "span_id")
        text = nonempty_string(item["text"], "source span text")
        if "\x00" in text:
            raise ContractError("source span text must not contain NUL")
        if span_id in seen:
            raise ContractError("source span IDs must be unique")
        seen.add(span_id)
        result.append({"span_id": span_id, "text": text})
    return result


def _non_decidable_reason(value: Any) -> str | None:
    if value is None:
        return None
    if value not in SOURCE_NON_DECIDABLE_REASONS:
        raise ContractError(
            "non_decidable_reason is invalid",
            code="non_decidable_reason_invalid",
        )
    return value
