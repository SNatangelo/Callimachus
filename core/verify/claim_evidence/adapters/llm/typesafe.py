# core/verify/claim_evidence/adapters/llm/typesafe.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Strict decoder for TypeSafe's probability-only SystemOne replies (Jury2 only)."""
from __future__ import annotations

import json
import math
from typing import Any

from ...contracts.schema import ContractError
from ...domain.types import Jury2Decision, Jury2PassageVerdict


def decode(stage: str, raw: str, payload: bytes, minimum: float, model: str) -> object:
    """Decode a TypeSafe reply.

    ``minimum`` is a policy input, deliberately not a wire-contract rule.  A
    syntactically valid below-threshold reply is still an observed provider
    answer and must reach the audit/policy boundary rather than being rewritten
    as a protocol failure.
    """
    try:
        body = json.loads(raw)
    except (TypeError, RecursionError, json.JSONDecodeError) as exc:
        raise ContractError("response is not a JSON object", code="json_object_missing") from exc
    try:
        answers = body["answers"]
    except (TypeError, KeyError) as exc:
        raise _fields_invalid() from exc
    if not isinstance(body, dict) or body.get("model") != model or not isinstance(answers, dict) or not answers:
        raise _fields_invalid()
    if stage != "jury2":
        raise _fields_invalid()
    return _passages(answers, _request_payload(payload), minimum)


def _fields_invalid() -> ContractError:
    return ContractError("response fields are invalid", code="response_fields_invalid")


def _choice(answer: Any) -> tuple[bool, float]:
    if not isinstance(answer, dict) or set(answer) != {"type", "choice", "probabilities", "confidence"} or answer["type"] != "choice":
        raise _fields_invalid()
    if answer["choice"] not in {"true", "false"}:
        raise _fields_invalid()
    probs = answer["probabilities"]
    if not isinstance(probs, dict) or set(probs) != {"true", "false"}:
        raise _fields_invalid()
    for value in (*probs.values(), answer["confidence"]):
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise _fields_invalid()
    if not math.isclose(
        sum(float(value) for value in probs.values()),
        1.0,
        rel_tol=0.0,
        abs_tol=1e-6,
    ):
        raise _fields_invalid()
    if float(probs[answer["choice"]]) != max(float(value) for value in probs.values()):
        raise _fields_invalid()
    return answer["choice"] == "true", float(answer["confidence"])


def _request_payload(payload: bytes) -> dict[str, Any]:
    try:
        request = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError("request payload is invalid") from exc
    if not isinstance(request, dict):
        raise ContractError("request payload is invalid")
    return request


def _passages(
    answers: dict[str, Any], request: dict[str, Any], minimum: float,
) -> Jury2Decision:
    """One choice per passage id; a below-minimum passage makes it uncertain
    unless another passage is a confident rejection."""
    rows = request.get("passages")
    ids = [row.get("id") for row in rows] if isinstance(rows, list) else None
    if not ids or any(not isinstance(item, str) for item in ids) or set(answers) != set(ids):
        raise _fields_invalid()
    verdicts = []
    for passage_id in ids:
        value, confidence = _choice(answers[passage_id])
        verdicts.append((Jury2PassageVerdict(passage_id, value, None, confidence), confidence))
    confident_rejection = any(
        not item.fits_claim and confidence >= minimum for item, confidence in verdicts
    )
    return Jury2Decision(
        tuple(item for item, _ in verdicts),
        not confident_rejection and any(confidence < minimum for _, confidence in verdicts),
    )
