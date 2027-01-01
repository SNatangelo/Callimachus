# core/verify/backends/typesafe.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""TypeSafe SystemOne backend (Jev is a pinned audit model)."""
from __future__ import annotations

import json

from ._registry import BackendSpec, register
from ._chat_transport import credential_value, get_json_post, llm_timeout
from .errors import ConfigError

ENV_TYPESAFE_KEY = "TYPESAFE_API_KEY"
ENV_TYPESAFE_MODEL = "TYPESAFE_MODEL"
_URL = "https://api.typesafe.ai/v1/systemone"


def _available() -> bool:
    return bool(credential_value(ENV_TYPESAFE_KEY))


def _request(system: str, user: str) -> tuple[dict, dict]:
    try:
        payload = json.loads(user)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ConfigError("TypeSafe jury payload is invalid") from exc
    if isinstance(payload.get("passages"), list) and "task" not in payload:
        # Jury2: one independent pertinence question per passage id.
        questions = {
            row["id"]: {
                "type": "choice",
                "instructions": (
                    system + f"\n\nTask: judge only passage {row['id']}, as if it "
                    "were the only passage. Answer true when it concerns the "
                    "specific assertion the claim attributes to the cited source "
                    "at the citation marker, and false only when it has nothing "
                    "to do with that assertion."
                ),
                "criteria": {
                    "true": "The passage is pertinent to the claim's assertion.",
                    "false": "The passage has nothing to do with the claim's assertion.",
                },
            }
            for row in payload["passages"]
        }
    else:
        raise ConfigError("TypeSafe serves Jury2 pertinence requests only")
    return payload, questions


def _call(system: str, user: str, model: str | None, max_tokens: int | None) -> str:
    key = credential_value(ENV_TYPESAFE_KEY)
    if not key:
        raise ConfigError("TYPESAFE_API_KEY not set - cannot use the TypeSafe backend")
    if not isinstance(model, str) or not model:
        raise ConfigError("TypeSafe model is required")
    payload, questions = _request(system, user)
    response = get_json_post()(_URL, {"state": payload, "model": model, "questions": questions},
                               {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                               timeout=llm_timeout())
    return json.dumps(response, ensure_ascii=False, separators=(",", ":"))


def _claim_evidence_decode(
    stage: str, raw: str, payload: bytes, minimum: float | None, model: str,
) -> object:
    """Lazy boundary to avoid making common Verify know TypeSafe's wire shape."""
    from core.verify.claim_evidence.adapters.llm.typesafe import decode

    if minimum is None:
        raise ConfigError("TYPESAFE_MIN_CONFIDENCE is required")
    return decode(stage, raw, payload, minimum, model)


register(BackendSpec(name="typesafe", env_key=ENV_TYPESAFE_KEY,
                     env_model=ENV_TYPESAFE_MODEL, available=_available,
                     call=_call, supports_omitted_max_tokens=True,
                     claim_evidence_decode=_claim_evidence_decode,
                     claim_evidence_capabilities={
                         "confidence_env": "TYPESAFE_MIN_CONFIDENCE",
                         "policy_id": "typesafe-citation-confidence-v1",
                         "pinned_model_pattern": r"jev-\d+\.\d+\.\d+",
                         "provider_label": "TypeSafe",
                     }))
