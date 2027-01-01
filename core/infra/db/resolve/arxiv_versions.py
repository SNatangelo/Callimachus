#!/usr/bin/env python3
# core/infra/db/resolve/arxiv_versions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Persisted arXiv version helpers for source rows."""

from __future__ import annotations

import json
import re
import urllib.parse
from datetime import datetime
from typing import Any


_ARXIV_SOURCE_ID_RE = re.compile(
    r"(?:\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*(?:\.[a-z]{2})?/\d{7})"
)


def _arxiv_version_value(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if type(value) is not dict:
        raise ValueError("source arxiv_version must be an object or null")
    required = {"arxiv_id", "version", "versioned_url", "version_evidence"}
    optional = {"version_date", "latest_version", "latest_observation"}
    if not required <= set(value) or set(value) - required - optional:
        raise ValueError("source arxiv_version has an invalid field set")
    arxiv_id = value["arxiv_id"]
    if (
        type(arxiv_id) is not str
        or arxiv_id != arxiv_id.lower()
        or not _ARXIV_SOURCE_ID_RE.fullmatch(arxiv_id)
    ):
        raise ValueError("source arxiv_version.arxiv_id is invalid")
    version = value["version"]
    if type(version) is not int or version <= 0:
        raise ValueError("source arxiv_version.version must be a positive integer")
    expected_url = f"https://arxiv.org/pdf/{arxiv_id}v{version}"
    if value["versioned_url"] != expected_url:
        raise ValueError("source arxiv_version.versioned_url is not canonical")
    if type(value["version_evidence"]) is not str or value["version_evidence"] not in {
        "document_header", "versioned_source_url",
    }:
        raise ValueError("source arxiv_version.version_evidence is invalid")
    version_date = value.get("version_date")
    if version_date is not None:
        if type(version_date) is not str:
            raise ValueError("source arxiv_version.version_date must be a date or null")
        try:
            parsed_date = datetime.strptime(version_date, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError("source arxiv_version.version_date must be ISO YYYY-MM-DD") from exc
        if parsed_date.isoformat() != version_date:
            raise ValueError("source arxiv_version.version_date must be canonical")
    if value["version_evidence"] == "versioned_source_url" and version_date is not None:
        raise ValueError("versioned source URL cannot establish an arXiv version date")
    has_latest_version = "latest_version" in value
    has_latest_observation = "latest_observation" in value
    if has_latest_version != has_latest_observation:
        raise ValueError("source arxiv_version latest version and observation must be paired")
    result = {
        "arxiv_id": arxiv_id,
        "version": version,
        "version_date": version_date,
        "versioned_url": expected_url,
        "version_evidence": value["version_evidence"],
    }
    if has_latest_version:
        latest_version = value["latest_version"]
        observation = value["latest_observation"]
        if type(latest_version) is not int or latest_version < version:
            raise ValueError("source arxiv_version.latest_version is invalid")
        if type(observation) is not dict or set(observation) != {"request_url", "response_sha256"}:
            raise ValueError("source arxiv_version.latest_observation has an invalid field set")
        request_url = observation["request_url"]
        response_sha256 = observation["response_sha256"]
        if type(request_url) is not str or type(response_sha256) is not str:
            raise ValueError("source arxiv_version.latest_observation fields must be strings")
        parsed_url = urllib.parse.urlparse(request_url)
        query = urllib.parse.parse_qsl(parsed_url.query, keep_blank_values=True)
        if (
            parsed_url.scheme != "https"
            or parsed_url.netloc.lower() != "export.arxiv.org"
            or parsed_url.path != "/api/query"
            or parsed_url.params
            or parsed_url.fragment
            or query != [("id_list", arxiv_id)]
        ):
            raise ValueError("source arxiv_version.latest_observation must be the exact unversioned arXiv id_list query")
        if not re.fullmatch(r"[0-9a-f]{64}", response_sha256):
            raise ValueError("source arxiv_version.latest_observation response hash is invalid")
        result["latest_version"] = latest_version
        result["latest_observation"] = {
            "request_url": request_url,
            "response_sha256": response_sha256,
        }
    return result


def _arxiv_version_json(value: Any) -> str | None:
    normalized = _arxiv_version_value(value)
    if normalized is None:
        return None
    return json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _arxiv_version_from_json(value: str | None) -> dict[str, Any] | None:
    if value is None:
        return None
    try:
        parsed = json.loads(value)
        normalized = _arxiv_version_value(parsed)
        if normalized is None or _arxiv_version_json(normalized) != value:
            raise ValueError("source arxiv_version JSON is not canonical")
        return normalized
    except (TypeError, ValueError) as exc:
        raise RuntimeError("source arxiv_version JSON is invalid") from exc

