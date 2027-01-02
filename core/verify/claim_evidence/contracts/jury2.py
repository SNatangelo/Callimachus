# core/verify/claim_evidence/contracts/jury2.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Frozen Jury2 passage-fit contract; it never assigns a public outcome.

Jury2 receives only the original manuscript claim with its citation marker,
and the original source passages validated by deterministic grounding, each
with a positional id. Nothing produced by Jury1 (outcome, relation, rationale,
confidence, level, annotations, labels) enters the payload.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..domain.types import (
    CandidateRecord, Jury2Decision, Jury2PassageVerdict, jury2_passage_ids,
)
from .prompt_loader import load_prompt_spec
from .schema import ContractError, exact_object, model_text, nonempty_string


JURY2_FIELDS = frozenset({"passages"})
JURY2_PASSAGE_FIELDS = frozenset({"id", "reason", "fits_claim"})
# Output shape offered to providers that can enforce a JSON Schema at the
# transport level (currently the claude_cli and Ollama server backends; every
# other backend ignores it and keeps its own output handling).  The number of
# passages is not expressible here; parse_jury2_response remains the authority
# and stays strict, including for extra fields.  Keys are declared in sorted
# order: the transport serializes in declaration order and this keeps the
# serialized bytes identical to those sent before key order was preserved.
JURY2_OUTPUT_SCHEMA = {
    "additionalProperties": False,
    "properties": {
        "passages": {
            "items": {
                "additionalProperties": False,
                "properties": {
                    "fits_claim": {"type": "boolean"},
                    "id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": sorted(JURY2_PASSAGE_FIELDS),
                "type": "object",
            },
            "type": "array",
        },
    },
    "required": sorted(JURY2_FIELDS),
    "type": "object",
}
JURY2_PROMPT_SPEC = load_prompt_spec(
    Path(__file__).with_name("prompts") / "jury2.json",
    "jury2_system_prompt",
)
JURY2_SYSTEM_PROMPT = JURY2_PROMPT_SPEC.system_prompt


def jury2_eligible(candidate: CandidateRecord) -> bool:
    return (
        isinstance(candidate, CandidateRecord)
        and candidate.decision.outcome
        in {"supports", "partial", "contradicts"}
    )


def build_jury2_payload(
    claim: str,
    citation_marker: str,
    candidate: CandidateRecord,
) -> dict[str, Any]:
    nonempty_string(claim, "claim")
    nonempty_string(citation_marker, "citation_marker")
    if not jury2_eligible(candidate):
        raise ContractError("Jury2 is not permitted for this candidate")
    if not candidate.grounded:
        raise ContractError("Jury2 selected passages are missing")

    return {
        "claim": claim,
        "citation_marker": citation_marker,
        "passages": [
            {"id": passage_id, "text": nonempty_string(item.text, "passage")}
            for passage_id, item in zip(
                jury2_passage_ids(len(candidate.grounded)), candidate.grounded,
            )
        ],
    }


def build_jury2_prompt(
    claim: str,
    citation_marker: str,
    candidate: CandidateRecord,
) -> tuple[str, str]:
    payload = build_jury2_payload(claim, citation_marker, candidate)
    return (
        JURY2_SYSTEM_PROMPT,
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
    )


def parse_jury2_response(value: Any, payload: bytes | dict[str, Any]) -> Jury2Decision:
    """Validate one verdict per request passage; any deviation is a protocol error."""
    expected = _expected_ids(payload)
    answer = exact_object(value, JURY2_FIELDS)
    rows = answer["passages"]
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ContractError(
            "passages must list exactly the request passages",
            code="response_fields_invalid",
        )
    verdicts = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != JURY2_PASSAGE_FIELDS:
            raise ContractError(
                "passage verdict fields must be exact",
                code="response_fields_invalid",
            )
        if type(row["id"]) is not str:
            raise ContractError(
                "passage id must be a string", code="response_string_invalid",
            )
        if type(row["fits_claim"]) is not bool:
            raise ContractError(
                "fits_claim must be boolean", code="response_boolean_invalid",
            )
        verdicts.append(Jury2PassageVerdict(
            row["id"], row["fits_claim"], model_text(row["reason"], "reason"),
        ))
    if tuple(verdict.id for verdict in verdicts) != expected:
        raise ContractError(
            "passage ids must match the request passages in order",
            code="response_fields_invalid",
        )
    return Jury2Decision(tuple(verdicts))


def _expected_ids(payload: bytes | dict[str, Any]) -> tuple[str, ...]:
    try:
        request = json.loads(payload) if isinstance(payload, (bytes, bytearray)) else payload
        rows = request["passages"]
        ids = tuple(row["id"] for row in rows)
    except (KeyError, TypeError, ValueError) as exc:
        raise ContractError("request passages are invalid") from exc
    if not ids or ids != jury2_passage_ids(len(ids)):
        raise ContractError("request passage ids are invalid")
    return ids
