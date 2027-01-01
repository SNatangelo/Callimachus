# core/verify/aggregate/fingerprint.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fingerprint and task id of one aggregation request.

The fingerprint is the sha256 of the canonical JSON of the exact payload, the
prompt sha, the model and the call parameters: any change to a passage, a
source correction (new evidence), the prompt or the call makes an old decision
obsolete.
"""
from __future__ import annotations

from hashlib import sha256
import json
import re
from typing import Any, Mapping

_SHA256 = re.compile(r"[0-9a-f]{64}")


def aggregate_fingerprint(
    payload: Mapping[str, Any],
    *,
    prompt_sha256: str,
    model: str,
    call_params: Mapping[str, Any],
) -> str:
    if not isinstance(payload, Mapping) or not payload:
        raise ValueError("payload is invalid")
    if not isinstance(prompt_sha256, str) or _SHA256.fullmatch(prompt_sha256) is None:
        raise ValueError("prompt_sha256 is invalid")
    if not isinstance(model, str) or not model.strip():
        raise ValueError("model is invalid")
    if not isinstance(call_params, Mapping) or any(not isinstance(key, str) for key in call_params):
        raise ValueError("call_params are invalid")
    try:
        canonical = json.dumps(
            {
                "call_params": dict(call_params),
                "model": model,
                "payload": dict(payload),
                "prompt_sha256": prompt_sha256,
            },
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("fingerprint input is not canonical JSON") from exc
    return sha256(canonical.encode("utf-8")).hexdigest()


def aggregate_task_id(claim_id: str, fingerprint: str) -> str:
    """Task id of one citation group: its parser ``claim_id`` and the fingerprint."""
    if (
        not isinstance(claim_id, str) or not claim_id or claim_id != claim_id.strip()
        or ":" in claim_id or any(ch.isspace() for ch in claim_id)
    ):
        raise ValueError("claim_id is invalid")
    if not isinstance(fingerprint, str) or _SHA256.fullmatch(fingerprint) is None:
        raise ValueError("fingerprint is invalid")
    return f"aggregate:{claim_id}:{fingerprint}"
