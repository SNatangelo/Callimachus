# core/infra/db/task_storage_values.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Scalar, mapping and row validators shared by the task contract storage modules."""

from __future__ import annotations

import unicodedata
from typing import Any, Mapping


JsonDict = dict[str, Any]
_SHA256 = frozenset("0123456789abcdef")
_LAST_ERROR_FIELDS = {"stage", "type", "message", "traceback"}


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = unicodedata.normalize("NFC", str(value))
    return text.replace("\x00", "\uFFFD")


def _sanitize(value: Any) -> Any:
    if value is None or type(value) in (bool, int, float):
        return value
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, dict):
        return {(_clean_text(key) or ""): _sanitize(item) for key, item in value.items()}
    return _clean_text(value)


def _mapping(value: Any, label: str) -> JsonDict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return dict(value)


def _exact(value: Any, fields: set[str], label: str) -> JsonDict:
    out = _mapping(value, label)
    if set(out) != fields:
        raise ValueError(f"{label} has an unsupported shape")
    return out


def _nonempty_text(value: Any, label: str, *, exact: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be non-empty text")
    if exact:
        return value
    return _clean_text(value) or ""


def _nullable_text(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text or null")
    return _clean_text(value)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text")
    return _clean_text(value) or ""


def _nonnegative_int(value: Any, label: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def _positive_int(value: Any, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{label} must be a positive integer")
    return value


def _sha256(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in _SHA256 for char in value)
    ):
        raise ValueError(f"{label} must be a lowercase SHA-256")
    return value


def _row_value(row: Mapping[str, Any], name: str) -> Any:
    try:
        return row[name]
    except (KeyError, IndexError):
        return None


def _validate_parent(row: Mapping[str, Any], kind: str) -> None:
    expected_slot = {
        "fetch": "fetch",
        "browser_challenge": "fetch",
        "web_research": "research",
        "claim_evidence": "verify",
        "manual_parse_review": "parse_review",
        "source_identity_attestation": {"fetch", "verify"},
    }[kind]
    if (
        row["slot"] not in expected_slot
        if isinstance(expected_slot, set)
        else row["slot"] != expected_slot
    ):
        raise ValueError(f"{kind} task is stored in the wrong slot")
    if kind == "source_identity_attestation":
        if (
            not isinstance(row["ref_id"], str)
            or not row["ref_id"]
            or any(
                _row_value(row, key) is not None
                for key in ("note_id", "claim_id", "scope")
            )
        ):
            raise ValueError("source identity attestation parent is invalid")
    elif kind == "manual_parse_review":
        has_note = isinstance(_row_value(row, "note_id"), str) and bool(_row_value(row, "note_id"))
        has_ref = isinstance(row["ref_id"], str) and bool(row["ref_id"])
        if has_note and has_ref:
            raise ValueError("manual Parse review has conflicting target identity")
    elif kind == "browser_challenge":
        if any(_row_value(row, key) is not None for key in ("ref_id", "claim_id", "scope")):
            raise ValueError("browser task has unexpected parent identity")
    elif kind in {"fetch", "web_research"}:
        if not isinstance(row["ref_id"], str) or not row["ref_id"]:
            raise ValueError(f"{kind} task has no reference identity")
        if _row_value(row, "claim_id") is not None or _row_value(row, "scope") is not None:
            raise ValueError(f"{kind} task has unexpected claim identity")
    else:
        if any(not isinstance(row[key], str) or not row[key] for key in ("ref_id", "claim_id", "scope")):
            raise ValueError("ClaimEvidence task identity is incomplete")


def _last_error(payload: JsonDict) -> JsonDict | None:
    value = payload.get("last_error")
    if value is None:
        return None
    error = _exact(value, _LAST_ERROR_FIELDS, "task last_error")
    return {field: _text(error[field], f"last_error.{field}") for field in sorted(_LAST_ERROR_FIELDS)}


def _validate_status(row: Mapping[str, Any], payload: JsonDict, error: JsonDict | None) -> None:
    status = payload.get("status")
    if row["status"] == "applied":
        if status not in {"pending", "done"}:
            raise ValueError("applied task payload has an invalid status")
        if error is not None:
            raise ValueError("applied task retains a last_error")
    elif status != "pending":
        raise ValueError("open task payload status must be pending")
    if error is not None and row["status"] != "pending":
        raise ValueError("last_error is only valid on a pending task")
    if payload.get("answer") is not None:
        raise ValueError("authoritative task payload must not embed an answer")


def _dense(rows: list[Mapping[str, Any]], key: str, count: int, label: str) -> None:
    if len(rows) != count or [int(row[key]) for row in rows] != list(range(count)):
        raise RuntimeError(f"{label} ordinals/count are inconsistent")
