# core/infra/db/dispatch/scheduler_validation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Validation of scheduler control, cooldown, lane and profile payloads."""

from __future__ import annotations

from .constants import _CREDENTIAL_ALIAS_RE, _PROVIDER_RE
from .primitives import require_hash, require_nonnegative_int, require_positive_int, require_text


def _validate_scheduler_control(event_id: str, control: object) -> None:
    if (
        not isinstance(control, dict)
        or set(control) != {"source_event_id", "cooldown", "lane", "profile"}
        or control["source_event_id"] != event_id
    ):
        raise ValueError("scheduler control shape is invalid")
    if not any(control[key] is not None for key in ("cooldown", "lane", "profile")):
        raise ValueError("scheduler control is empty")
    _validate_scheduler_cooldown(control["cooldown"])
    _validate_scheduler_lane(control["lane"])
    _validate_scheduler_profile(control["profile"])


def _validate_cooldown_state(payload: object) -> None:
    expected = {
        "next_eligible_at",
        "last_applied_seconds",
        "learned_seconds",
        "post_cooldown_successes",
        "policy_version",
    }
    if not isinstance(payload, dict) or set(payload) != expected:
        raise ValueError("cooldown state shape is invalid")
    require_nonnegative_int("next_eligible_at", payload["next_eligible_at"])
    for key in ("last_applied_seconds", "learned_seconds"):
        if payload[key] is not None:
            require_nonnegative_int(key, payload[key])
    require_nonnegative_int(
        "post_cooldown_successes", payload["post_cooldown_successes"]
    )
    require_text("policy_version", payload["policy_version"])


def _validate_scheduler_cooldown(value: object) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        raise ValueError("scheduler cooldown is invalid")
    common = {
        "credential_id",
        "model_id",
        "next_eligible_at",
        "status",
        "disabled",
        "reason",
    }
    status = value.get("status")
    expected = common if status == "quarantined" else common | {"payload"}
    if set(value) != expected:
        raise ValueError("scheduler cooldown shape is invalid")
    if (
        not isinstance(value["credential_id"], str)
        or _CREDENTIAL_ALIAS_RE.fullmatch(value["credential_id"]) is None
    ):
        raise ValueError("scheduler cooldown credential_id is invalid")
    require_text("scheduler cooldown model_id", value["model_id"])
    if status == "quarantined":
        if (
            value["disabled"] is not True
            or value["reason"] != "credential_invalid"
            or value["next_eligible_at"] is not None
        ):
            raise ValueError("scheduler quarantine is invalid")
    elif status == "cooldown":
        require_nonnegative_int("next_eligible_at", value["next_eligible_at"])
        if value["disabled"] is not False or value["reason"] != "rate_limited":
            raise ValueError("scheduler cooldown is invalid")
        _validate_cooldown_state(value["payload"])
        if value["next_eligible_at"] != value["payload"]["next_eligible_at"] * 1000:
            raise ValueError("scheduler cooldown eligibility is inconsistent")
    elif status == "cleared":
        if (
            value["disabled"] is not False
            or value["reason"] is not None
            or value["next_eligible_at"] is not None
        ):
            raise ValueError("scheduler cleared is invalid")
        _validate_cooldown_state(value["payload"])
    else:
        raise ValueError("scheduler cooldown status is invalid")


def _validate_scheduler_lane(value: object) -> None:
    if value is None:
        return
    if not isinstance(value, dict) or set(value) != {
        "credential_id",
        "model_id",
        "lane_id",
        "available",
    }:
        raise ValueError("scheduler lane shape is invalid")
    if (
        not isinstance(value["credential_id"], str)
        or _CREDENTIAL_ALIAS_RE.fullmatch(value["credential_id"]) is None
    ):
        raise ValueError("scheduler lane credential_id is invalid")
    for key in ("model_id", "lane_id"):
        require_text(f"scheduler lane {key}", value[key])
    if value["available"] is not False:
        raise ValueError("scheduler lane available is invalid")


def _validate_scheduler_profile(value: object) -> None:
    if value is None:
        return
    expected = {
        "provider_id",
        "credential_fingerprint",
        "model_id",
        "profile_version",
        "baseline_seconds",
        "multiplier",
        "local_max_seconds",
        "stable_successes",
    }
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError("scheduler profile shape is invalid")
    if (
        not isinstance(value["provider_id"], str)
        or _PROVIDER_RE.fullmatch(value["provider_id"]) is None
    ):
        raise ValueError("scheduler profile provider_id is invalid")
    require_hash("credential_fingerprint", value["credential_fingerprint"])
    require_text("scheduler profile model_id", value["model_id"])
    require_text("scheduler profile version", value["profile_version"])
    require_nonnegative_int("baseline_seconds", value["baseline_seconds"])
    require_positive_int("multiplier", value["multiplier"])
    require_nonnegative_int("local_max_seconds", value["local_max_seconds"])
    require_nonnegative_int("stable_successes", value["stable_successes"])
    if value["local_max_seconds"] < value["baseline_seconds"]:
        raise ValueError("scheduler profile is invalid")
