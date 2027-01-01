# core/verify/backends/openai.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""OpenAI Responses API backend."""
import os
from urllib.parse import urlsplit

from core.verify.backends._registry import BackendSpec, register
from core.verify.backends._chat_transport import (
    credential_value, get_json_post, incomplete_reply_error, llm_timeout,
    reasoning_mode, reasoning_effort,
)
from core.verify.backends.errors import ConfigError

_OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
ENV_OPENAI_KEY = "OPENAI_API_KEY"
ENV_OPENAI_BASE_URL = "OPENAI_BASE_URL"
ENV_LLM_SEED = "CITATION_VERIFIER_LLM_SEED"


def _has_foreign_base_url() -> bool:
    """True when OPENAI_BASE_URL points anywhere but the official OpenAI API."""
    base = (os.environ.get(ENV_OPENAI_BASE_URL) or "").strip()
    if not base:
        return False
    try:
        parts = urlsplit(base)
        return not (parts.scheme == "https" and parts.hostname == "api.openai.com")
    except ValueError:
        return True


def _available() -> bool:
    if _has_foreign_base_url():
        return False  # non-official base → openai_compatible, not this backend
    return bool(os.environ.get(ENV_OPENAI_KEY))


def _call_openai_api(system: str, user: str, model: str, max_tokens: int = 1500) -> str:
    if _has_foreign_base_url():
        # This backend only talks to api.openai.com; sending another
        # provider's key there would leak it.  No request is made.
        raise ConfigError(
            f"{ENV_OPENAI_BASE_URL} is set to a non-OpenAI endpoint: the "
            "`openai` backend only uses api.openai.com; use the "
            "`openai_compatible` backend for that endpoint",
            backend="openai",
        )
    key = credential_value(ENV_OPENAI_KEY)
    if not key:
        raise RuntimeError(f"{ENV_OPENAI_KEY} not set - cannot use the OpenAI backend")
    body = {
        "model": model,
        "instructions": system,
        "input": user,
        "max_output_tokens": max_tokens,
        "temperature": 0,
    }
    seed = (os.environ.get(ENV_LLM_SEED) or "").strip()
    if seed:
        try:
            body["seed"] = int(seed)
        except ValueError:
            pass  # non-numeric seed: skip rather than fail the whole call
    mode = reasoning_mode()
    if mode == "on":
        body["reasoning"] = {
            "effort": reasoning_effort(),
        }
    data = get_json_post()(
        _OPENAI_RESPONSES_URL,
        body,
        {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        timeout=llm_timeout(),
    )

    status = data.get("status")
    if (status is not None and status != "completed") or data.get("incomplete_details"):
        # "incomplete" (max_output_tokens / content_filter), "failed", ...
        raise incomplete_reply_error(
            "openai",
            (data.get("incomplete_details") or {}).get("reason") or status,
        )

    # _first_text_line equivalent inline
    def _collect_text(obj) -> list[str]:
        out = []
        if isinstance(obj, str):
            return [obj]
        if isinstance(obj, list):
            for item in obj:
                out.extend(_collect_text(item))
            return out
        if not isinstance(obj, dict):
            return out
        if isinstance(obj.get("output_text"), str):
            out.append(obj["output_text"])
        typ = obj.get("type")
        if typ in ("output_text", "text") and isinstance(obj.get("text"), str):
            out.append(obj["text"])
        for value in obj.values():
            out.extend(_collect_text(value))
        return out

    seen = []
    for text in _collect_text(data.get("output", data)):
        if text and text not in seen:
            seen.append(text)
    return "\n".join(seen).strip()


register(BackendSpec(
    name="openai",
    env_key=ENV_OPENAI_KEY,
    env_model="OPENAI_MODEL",
    available=_available,
    call=_call_openai_api,
    supports_tools=True,
    auto_priority=20,
    codex_priority=20,
    claude_code_priority=50,
    antigravity_priority=30,
))
