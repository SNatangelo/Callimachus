# core/infra/llm_runtime/validation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fail-closed shape and secret checks on values entering the runtime projections."""

from __future__ import annotations

import math
import re
from typing import Any

_FINGERPRINT = re.compile(r"^[0-9a-f]{64}$")
_PROVIDER = re.compile(r"^[A-Za-z0-9_.-]+$")
_SECRET_FIELDS = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "access_token",
        "credential_value",
        "raw_key",
        "secret",
    }
)
# A key by its prefix and its shape: a jury may well write "sk-learn" or "ghp_...".
_SECRET_SHAPE = re.compile(
    r"sk-(?=[A-Za-z_-]*[0-9])[A-Za-z0-9_-]{20,}"
    r"|AIza[A-Za-z0-9_-]{30,}"
    r"|ghp_[A-Za-z0-9]{30,}"
    r"|xoxb-[0-9]{6,}-[A-Za-z0-9-]{10,}"
)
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
_RETRY_CAUSES = frozenset({"rate_limited", "credential_invalid", "lane_unavailable", "timeout", "transport", "provider_failure", "context_window_exceeded", "lease_expired"})


def _credential_identity(
    credential_id: str,
    provider_id: str,
    credential_alias: str,
    credential_fingerprint: str | None,
) -> None:
    _provider(provider_id)
    if credential_id != credential_alias:
        raise ValueError("credential id must equal its configured alias")
    credentialless = credential_alias == f"{provider_id}:credentialless"
    # ``provider:N#<fingerprint>`` names a key rotated into slot N.
    credentialed = re.fullmatch(
        rf"{re.escape(provider_id)}:[1-9][0-9]*(?:#(?P<key>[0-9a-f]{{64}}))?", credential_alias
    )
    if not credentialless and credentialed is None:
        raise ValueError("credential id must be a configured alias")
    if credentialless and credential_fingerprint is not None:
        raise ValueError("credentialless identity forbids a fingerprint")
    if not credentialless:
        _fingerprint(credential_fingerprint)
        if credentialed.group("key") not in (None, credential_fingerprint):
            raise ValueError("credential id must name its own fingerprint")


def _provider(value: object) -> None:
    if not isinstance(value, str) or _PROVIDER.fullmatch(value) is None:
        raise ValueError("provider_id is invalid")


def _fingerprint(value: object) -> None:
    if not isinstance(value, str) or _FINGERPRINT.fullmatch(value) is None:
        raise ValueError("credential fingerprint must be SHA-256")


def _text(name: str, value: object) -> None:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
    ):
        raise ValueError(f"{name} must be non-empty trimmed text")


def _optional_text(name: str, value: object) -> None:
    if value is not None:
        _text(name, value)

def _optional_int(name: str, value: object) -> None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
        raise ValueError(f"{name} must be a non-negative integer")


def _nonnegative(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")


def _positive(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")


def _cooldown_state(payload: dict[str, Any] | None) -> tuple[int, int | None, int | None, int, str] | None:
    if payload is None:
        return None
    if not isinstance(payload, dict) or set(payload) != {"next_eligible_at", "last_applied_seconds", "learned_seconds", "post_cooldown_successes", "policy_version"}:
        raise ValueError("cooldown state shape is invalid")
    _nonnegative("next_eligible_at", payload["next_eligible_at"])
    for field in ("last_applied_seconds", "learned_seconds"):
        if payload[field] is not None: _nonnegative(field, payload[field])
    _nonnegative("post_cooldown_successes", payload["post_cooldown_successes"])
    _text("policy_version", payload["policy_version"])
    _reject_secrets(payload)
    return tuple(payload[field] for field in ("next_eligible_at", "last_applied_seconds", "learned_seconds", "post_cooldown_successes", "policy_version"))

def _observation_payload(
    payload: dict[str, Any] | None,
    event_type: str,
    *,
    source_event_id: str | None = None,
    logical_request_id: str | None = None,
    credential_id: str | None = None,
    provider_id: str | None = None,
    model_id: str | None = None,
) -> None:
    if event_type not in {"started", "completed", "failed", "abandoned"}:
        raise ValueError("invalid model observation event type")
    if not isinstance(payload, dict):
        raise ValueError("runtime payload must be an object")
    _reject_secrets(payload)
    if event_type == "started":
        if payload:
            raise ValueError("runtime observation payload shape is invalid")
        return
    base = {
        "technical_result",
        "http_status",
        "latency_ms",
        "retry_cause",
        "answer_hash",
        "retry_after_seconds",
    }
    expected = base | ({"answer"} if event_type == "completed" else set())
    if set(payload) not in {frozenset(expected), frozenset(expected | {"scheduler_control"})}:
        raise ValueError("runtime observation payload shape is invalid")
    if event_type != "completed" and payload["answer_hash"] is not None:
        raise ValueError("runtime observation payload shape is invalid")
    latency = payload["latency_ms"]
    if event_type == "abandoned":
        if latency is not None:
            raise ValueError("abandoned latency_ms is invalid")
    elif isinstance(latency, bool) or not isinstance(latency, (int, float)) or not math.isfinite(latency) or latency < 0:
        raise ValueError("latency_ms is invalid")
    for key in ("answer_hash", "technical_result", "retry_cause"):
        if key in payload and payload[key] is not None:
            _text(key, payload[key])
    if event_type == "completed":
        if (
            payload["technical_result"] != "answer_received"
            or payload["retry_cause"] is not None
            or payload["retry_after_seconds"] is not None
        ):
            raise ValueError("completed terminal semantics are invalid")
        _validate_answer(
            payload["answer"], payload["answer_hash"], logical_request_id
        )
    elif event_type == "failed":
        if (
            payload["technical_result"] not in _FAILURE_TECHNICAL_RESULTS
            or payload["retry_cause"] not in _RETRY_CAUSES - {"lease_expired"}
        ):
            raise ValueError("failed terminal semantics are invalid")
    elif (
        payload["technical_result"] != "not_started"
        or payload["retry_cause"] != "lease_expired"
        or payload["http_status"] is not None
        or payload["retry_after_seconds"] is not None
        or "scheduler_control" in payload
    ):
        raise ValueError("abandoned terminal semantics are invalid")
    if payload["http_status"] is not None and (isinstance(payload["http_status"], bool) or not isinstance(payload["http_status"], int) or not 100 <= payload["http_status"] <= 599):
        raise ValueError("http_status is invalid")
    if "retry_after_seconds" in payload and payload["retry_after_seconds"] is not None:
        _nonnegative("retry_after_seconds", payload["retry_after_seconds"])
        if payload["retry_cause"] != "rate_limited":
            raise ValueError("retry_after_seconds is invalid")
    if "scheduler_control" in payload and payload["scheduler_control"] is not None:
        control = payload["scheduler_control"]
        if not isinstance(control, dict) or set(control) != {"source_event_id", "cooldown", "lane", "profile"}:
            raise ValueError("scheduler_control shape is invalid")
        if source_event_id is not None and control["source_event_id"] != source_event_id:
            raise ValueError("scheduler_control source_event_id is invalid")
        if not any(control[key] is not None for key in ("cooldown", "lane", "profile")):
            raise ValueError("scheduler_control is empty")
        _validate_scheduler_cooldown(control["cooldown"])
        _validate_scheduler_lane(control["lane"])
        _validate_scheduler_profile(control["profile"])
        _validate_scheduler_binding(
            control,
            credential_id=credential_id,
            provider_id=provider_id,
            model_id=model_id,
        )

def _validate_answer(
    answer: object,
    answer_hash: object,
    logical_request_id: str | None,
) -> None:
    if not isinstance(answer, dict):
        raise ValueError("answer shape is invalid")
    request_id = str(answer.get("logical_request_id", ""))
    stages = (
        "support_gate", "overclaim_gate", "full_support_gate",
        "contrary_gate", "topic_gate",
        "explanation_evidence", "jury2",
    )
    matched = [stage for stage in stages if f":{stage}:" in request_id]
    stage = matched[0] if len(matched) == 1 else None
    expected = {"decision", "logical_request_id", "payload_fingerprint"}
    if set(answer) != expected:
        raise ValueError("answer shape is invalid")
    _text("logical_request_id", answer["logical_request_id"])
    if logical_request_id is not None and answer["logical_request_id"] != logical_request_id:
        raise ValueError("answer logical request identity is invalid")
    _fingerprint(answer["payload_fingerprint"])
    _fingerprint(answer_hash)
    from core.verify.claim_evidence.domain.fingerprint import answer_fingerprint
    if answer_hash != answer_fingerprint(answer):
        raise ValueError("answer hash is invalid")
    if stage is None:
        raise ValueError("answer stage is invalid")
    from core.infra.db.llm_dispatches import _validate_answer_decision
    decision = answer["decision"]
    if not isinstance(decision, dict):
        raise ValueError("answer decision is invalid")
    _validate_answer_decision(answer, stage)


def _validate_scheduler_cooldown(value: object) -> None:
    if value is None: return
    if not isinstance(value, dict): raise ValueError("scheduler cooldown is invalid")
    common={"credential_id","model_id","next_eligible_at","status","disabled","reason"}
    status=value.get("status")
    expected=common if status == "quarantined" else common | {"payload"}
    if set(value) != expected: raise ValueError("scheduler cooldown shape is invalid")
    _text("credential_id", value["credential_id"]); _text("model_id", value["model_id"])
    if status == "quarantined":
        if value["disabled"] is not True or value["reason"] != "credential_invalid" or value["next_eligible_at"] is not None: raise ValueError("scheduler quarantine is invalid")
    elif status == "cooldown":
        _nonnegative("next_eligible_at", value["next_eligible_at"])
        if value["disabled"] is not False or value["reason"] != "rate_limited": raise ValueError("scheduler cooldown is invalid")
        state = _cooldown_state(value["payload"])
        if state is None or value["next_eligible_at"] != state[0] * 1000:
            raise ValueError("scheduler cooldown eligibility is inconsistent")
    elif status == "cleared":
        if value["disabled"] is not False or value["reason"] is not None or value["next_eligible_at"] is not None: raise ValueError("scheduler cleared is invalid")
        _cooldown_state(value["payload"])
    else: raise ValueError("scheduler cooldown status is invalid")

def _validate_scheduler_lane(value: object) -> None:
    if value is None: return
    if not isinstance(value, dict) or set(value) != {"credential_id","model_id","lane_id","available"}: raise ValueError("scheduler lane shape is invalid")
    for key in ("credential_id","model_id","lane_id"): _text(key, value[key])
    if value["available"] is not False:
        raise ValueError("scheduler lane available is invalid")

def _validate_scheduler_profile(value: object) -> None:
    if value is None: return
    keys={"provider_id","credential_fingerprint","model_id","profile_version","baseline_seconds","multiplier","local_max_seconds","stable_successes"}
    if not isinstance(value, dict) or set(value) != keys: raise ValueError("scheduler profile shape is invalid")
    _provider(value["provider_id"]); _fingerprint(value["credential_fingerprint"]); _text("model_id", value["model_id"]); _text("profile_version", value["profile_version"])
    _nonnegative("baseline_seconds", value["baseline_seconds"]); _positive("multiplier", value["multiplier"]); _nonnegative("local_max_seconds", value["local_max_seconds"]); _nonnegative("stable_successes", value["stable_successes"])
    if value["local_max_seconds"] < value["baseline_seconds"]: raise ValueError("scheduler profile is invalid")


def _validate_scheduler_binding(
    control: dict[str, Any],
    *,
    credential_id: str | None,
    provider_id: str | None,
    model_id: str | None,
) -> None:
    for child_name in ("cooldown", "lane"):
        child = control[child_name]
        if child is not None and (
            credential_id is not None
            and child["credential_id"] != credential_id
            or model_id is not None
            and child["model_id"] != model_id
        ):
            raise ValueError("scheduler control observation binding is invalid")
    profile = control["profile"]
    if profile is not None and (
        provider_id is not None
        and profile["provider_id"] != provider_id
        or model_id is not None
        and profile["model_id"] != model_id
    ):
        raise ValueError("scheduler profile observation binding is invalid")


def _reject_secrets(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = str(key).lower()
            if normalized in _SECRET_FIELDS:
                raise ValueError("raw key material is forbidden")
            _reject_secrets(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_secrets(item)
    elif isinstance(value, str) and _SECRET_SHAPE.match(value):
        raise ValueError("raw key material is forbidden")
