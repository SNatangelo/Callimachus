# core/verify/claim_evidence/contracts/schema.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared fail-closed JSON-shape checks."""
import json
from typing import Any

from ..domain.types import PROTOCOL_ERROR_CODES


class ContractError(ValueError):
    """A model response cannot enter the claim-evidence contract."""

    def __init__(self, message: str, *, code: str = "contract_invalid") -> None:
        if code not in PROTOCOL_ERROR_CODES:
            raise ValueError("protocol error code is invalid")
        super().__init__(message)
        self.code = code


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ContractError(
            "response must not contain duplicate JSON keys",
            code="json_duplicate_keys",
        )
    return dict(pairs)


def _raw_decode(decoder: json.JSONDecoder, source: str, start: int = 0) -> tuple[Any, int]:
    # An answer nested past what the decoder can follow is a bad answer, not a crash.
    try:
        return decoder.raw_decode(source, start)
    except RecursionError:
        raise ContractError("response JSON is nested too deeply") from None


def _decode_single_object(text: str) -> Any:
    """Decode one object while rejecting ambiguous wrapper structure."""
    decoder = json.JSONDecoder(object_pairs_hook=_no_duplicate_keys)
    stripped = text.strip()
    if not stripped:
        raise ContractError("response content must not be empty", code="response_content_empty")
    try:
        value, end = _raw_decode(decoder, stripped)
    except json.JSONDecodeError:
        pass
    else:
        if not stripped[end:].strip():
            return value

    candidates: list[tuple[dict[str, Any], int, int]] = []
    index = 0
    while index < len(stripped):
        start = stripped.find("{", index)
        if start < 0:
            break
        try:
            candidate, end = _raw_decode(decoder, stripped, start)
        except json.JSONDecodeError:
            index = start + 1
            continue
        if isinstance(candidate, dict):
            candidates.append((candidate, start, end))
            index = end
        else:
            index = start + 1

    if not candidates:
        raise ContractError(
            "response must contain a JSON object",
            code="json_object_missing",
        )
    if len(candidates) > 1:
        raise ContractError(
            "response must contain one unambiguous JSON object",
            code="json_object_ambiguous",
        )
    value, start, end = candidates[0]
    before, after = stripped[:start].strip(), stripped[end:].strip()
    wrapper = before + after
    if any(character in wrapper for character in "{}[]"):
        raise ContractError(
            "response wrapper contains competing JSON structure",
            code="json_wrapper_competing",
        )
    for segment in (before, after):
        if not segment:
            continue
        try:
            _extra, extra_end = _raw_decode(decoder, segment)
        except json.JSONDecodeError:
            continue
        if not segment[extra_end:].strip():
            raise ContractError(
                "response wrapper contains another JSON value",
                code="json_wrapper_extra_value",
            )
    return value


def exact_object(value: Any, fields: frozenset[str]) -> dict[str, Any]:
    if isinstance(value, str):
        value = _decode_single_object(value)
    if not isinstance(value, dict) or set(value) != fields:
        raise ContractError(
            "response fields must be exact",
            code="response_fields_invalid",
        )
    return value


def nonempty_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(
            f"{field} must be a non-empty string",
            code="response_string_invalid",
        )
    return value


def require_storable(value: str, field: str) -> str:
    """Refuse model text the run database cannot hold: failing there stops the run.

    Half a character (a lone surrogate) has no UTF-8 form, and SQLite's text
    functions stop at a NUL, so a text that opens with one counts as empty.
    """
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        usable = False
    else:
        usable = "\x00" not in value
    if not usable:
        raise ContractError(
            f"{field} holds characters that cannot be stored",
            code="response_string_invalid",
        )
    return value


def model_text(value: Any, field: str) -> str:
    """Prose written by a model, trimmed: storage refuses surrounding whitespace.

    Not for claims and source passages, which must stay exactly as they are.
    """
    return require_storable(nonempty_string(value, field).strip(), field)


def null(value: Any, field: str) -> None:
    if value is not None:
        raise ContractError(
            f"{field} must be JSON null",
            code="response_expected_null",
        )
    return None


def unique_nonempty_strings(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ContractError(
            f"{field} must be a JSON list of non-empty strings",
            code="response_string_list_invalid",
        )
    if len(value) != len(set(value)):
        raise ContractError(
            f"{field} must not contain duplicates",
            code="response_list_duplicate",
        )
    return tuple(value)
