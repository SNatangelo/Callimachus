# core/report/human/projection_records.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared JSON-value coercion, record access and deterministic ordering helpers."""

from __future__ import annotations

import math
from typing import Any, Mapping


JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]

_STAGE_ORDER = {
    "support_gate": 0,
    "overclaim_gate": 1,
    "full_support_gate": 2,
    "contrary_gate": 3,
    "topic_gate": 4,
    "explanation_evidence": 5,
    "jury2": 6,
}


def _json_value(value: Any) -> JsonValue:
    """Copy only JSON primitives so renderer input is deterministic and safe."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("human report projection requires finite numbers")
        return value
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("human report projection requires string object keys")
        return {key: _json_value(value[key]) for key in sorted(value)}
    raise ValueError("human report projection requires JSON-serializable values")


def _required_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"human report projection is missing {label}")
    return value


def _records(value: Any, label: str) -> list[Mapping[str, Any]]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"human report projection {label} must be a list")
    if any(not isinstance(item, Mapping) for item in value):
        raise ValueError(f"human report projection {label} has an invalid record")
    return list(value)


def _identifier(record: Mapping[str, Any], key: str, label: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"human report projection {label} is missing {key}")
    return value


def _sorted_records(records: list[Mapping[str, Any]], *keys: str) -> list[Mapping[str, Any]]:
    return sorted(records, key=lambda record: tuple(str(record.get(key) or "") for key in keys))


def _request_order(record: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        int(record.get("candidate_cycle") or 0),
        _STAGE_ORDER.get(str(record.get("stage") or ""), len(_STAGE_ORDER)),
        str(record.get("created_at") or ""),
        str(record.get("logical_request_id") or ""),
    )


def _candidate_order(record: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        int(record.get("candidate_cycle") or 0),
        str(record.get("created_at") or ""),
        str(record.get("candidate_id") or ""),
    )


def _without_issue_rosters(resolution: Any) -> Any:
    """Replace complete issue or proceedings lists with their size and the matched entry.

    One edition can list thousands of works and is attested once per reference.
    The complete lists stay in the run database; sources and hashes stay here.
    """
    evidence = resolution.get("evidence_profile") if isinstance(resolution, Mapping) else None
    if not isinstance(evidence, Mapping) or not evidence.get("issue_attestations"):
        return resolution
    summaries = []
    for attestation in evidence["issue_attestations"]:
        summary = {key: value for key, value in attestation.items() if key != "members"}
        members = attestation["members"]
        order = attestation["target_member_order"]
        summary["members_count"] = len(members)
        matched = order is not None and order < len(members)
        summary["target_member"] = members[order] if matched else None
        summaries.append(summary)
    return {**resolution, "evidence_profile": {**evidence, "issue_attestations": summaries}}


def _event_order(record: Mapping[str, Any]) -> tuple[str, str]:
    return (str(record.get("created_at") or ""), str(record.get("event_id") or ""))


def _attempt_order(record: Mapping[str, Any]) -> tuple[str, str]:
    return (
        str(record.get("created_at") or record.get("queued_at") or ""),
        str(record.get("dispatch_attempt_id") or ""),
    )
