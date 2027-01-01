# core/report/human/projection_credentials.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Credential-usage projection and safe query-contract labels."""

from __future__ import annotations

import re
from typing import Any

from .projection_records import JsonValue


_CREDENTIAL_COUNT_FIELDS = (
    "calls",
    "successful_http_responses",
    "http_401",
    "http_403",
    "http_429",
    "other_http_errors",
    "network_errors",
)

_CREDENTIAL_TOTAL_FIELDS = (
    *_CREDENTIAL_COUNT_FIELDS,
    "keys_present_at_start",
    "keys_used",
)

_CREDENTIAL_ROW_FIELDS = {
    "provider",
    "env_name",
    "present_at_start",
    "used",
    *_CREDENTIAL_COUNT_FIELDS,
    "by_channel",
    "warning_code",
}

_CREDENTIAL_CHANNELS = ("resolve", "fetch", "search")

_CREDENTIAL_WARNING = "credential_rejected_or_not_entitled"

_SAFE_QUERY_CONTRACT_LABELS = {
    "GET /journals/{issn}": "Crossref journal lookup by ISSN",
    "GET /sources/issn:{issn}": "OpenAlex source lookup by ISSN",
}


def _label_safe_query_contracts(value: JsonValue) -> JsonValue:
    """Replace only known public API route templates before path sanitisation."""
    if isinstance(value, list):
        return [_label_safe_query_contracts(item) for item in value]
    if isinstance(value, dict):
        return {
            key: (
                _SAFE_QUERY_CONTRACT_LABELS.get(item, item)
                if key == "query_contract" and isinstance(item, str)
                else _label_safe_query_contracts(item)
            )
            for key, item in value.items()
        }
    return value


def _empty_credential_projection() -> dict[str, Any]:
    return {
        "recorded": False,
        "rows": [],
        "totals": {field: 0 for field in _CREDENTIAL_TOTAL_FIELDS},
    }


def _credential_projection(value: Any) -> dict[str, Any]:
    if value is None:
        return _empty_credential_projection()
    if type(value) is not dict or type(value.get("recorded")) is not bool:
        raise ValueError("invalid credential metrics")
    recorded = value["recorded"]
    expected_fields = (
        {"recorded", "recorded_at", "rows", "totals"}
        if recorded
        else {"recorded", "rows", "totals"}
    )
    if set(value) != expected_fields:
        raise ValueError("invalid credential metrics")
    if recorded and (
        type(value["recorded_at"]) is not str
        or not value["recorded_at"].strip()
    ):
        raise ValueError("invalid credential metrics timestamp")
    rows = value["rows"]
    if type(rows) is not list:
        raise ValueError("invalid credential metrics")
    if recorded and not rows:
        raise ValueError("invalid credential metric rows")
    clean = []
    seen_env_names: set[str] = set()
    for row in rows:
        if type(row) is not dict or set(row) != _CREDENTIAL_ROW_FIELDS:
            raise ValueError("invalid credential metric row")
        if (
            type(row["provider"]) is not str
            or re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", row["provider"]) is None
            or type(row["env_name"]) is not str
            or re.fullmatch(r"[A-Z][A-Z0-9_]*", row["env_name"]) is None
            or row["env_name"] in seen_env_names
            or type(row["present_at_start"]) is not bool
            or type(row["used"]) is not bool
        ):
            raise ValueError("invalid credential metric row")
        seen_env_names.add(row["env_name"])
        counts = {field: row[field] for field in _CREDENTIAL_COUNT_FIELDS}
        derived_warning = (
            _CREDENTIAL_WARNING
            if row["calls"]
            and row["http_401"] + row["http_403"] == row["calls"]
            else None
        )
        if (
            any(type(number) is not int or number < 0 for number in counts.values())
            or row["calls"]
            != sum(row[field] for field in _CREDENTIAL_COUNT_FIELDS[1:])
            or row["used"] != (row["calls"] > 0)
            or row["warning_code"] != derived_warning
        ):
            raise ValueError("invalid credential metric row")
        channels = row["by_channel"]
        if type(channels) is not dict or set(channels) != set(_CREDENTIAL_CHANNELS):
            raise ValueError("invalid credential metric channels")
        clean_channels = {}
        for channel in _CREDENTIAL_CHANNELS:
            channel_counts = channels[channel]
            if (
                type(channel_counts) is not dict
                or set(channel_counts) != set(_CREDENTIAL_COUNT_FIELDS)
                or any(
                    type(number) is not int or number < 0
                    for number in channel_counts.values()
                )
                or channel_counts["calls"]
                != sum(
                    channel_counts[field]
                    for field in _CREDENTIAL_COUNT_FIELDS[1:]
                )
            ):
                raise ValueError("invalid credential metric channels")
            clean_channels[channel] = dict(channel_counts)
        if any(
            counts[field]
            != sum(clean_channels[channel][field] for channel in _CREDENTIAL_CHANNELS)
            for field in _CREDENTIAL_COUNT_FIELDS
        ):
            raise ValueError("credential channel metrics do not match row")
        clean_row = dict(row)
        clean_row["by_channel"] = clean_channels
        clean.append(clean_row)
    totals = value["totals"]
    if type(totals) is not dict or set(totals) != set(_CREDENTIAL_TOTAL_FIELDS):
        raise ValueError("invalid credential metric totals")
    if any(type(number) is not int or number < 0 for number in totals.values()):
        raise ValueError("invalid credential metric totals")
    expected = {
        field: sum(row[field] for row in clean)
        for field in _CREDENTIAL_COUNT_FIELDS
    }
    expected["keys_present_at_start"] = sum(row["present_at_start"] for row in clean)
    expected["keys_used"] = sum(row["used"] for row in clean)
    if totals != expected:
        raise ValueError("credential metric totals do not match rows")
    if not recorded:
        if rows or any(totals.values()):
            raise ValueError("unrecorded credential metrics must be empty")
        return _empty_credential_projection()
    return {
        "recorded": True,
        "recorded_at": value["recorded_at"],
        "rows": clean,
        "totals": dict(totals),
    }
