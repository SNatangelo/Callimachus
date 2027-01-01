# core/fetch/storage/response_disk_cache.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""On-disk form of the complete HTTP responses cached for one run."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
from dataclasses import dataclass

_CACHE_SCHEMA_VERSION = 2
_SENSITIVE_RESPONSE_HEADERS = {
    "authorization",
    "proxy-authorization",
    "set-cookie",
}


@dataclass(frozen=True)
class PersistedResponse:
    """A stored response whose body is reread from disk instead of kept in memory."""

    metadata: dict
    path: str
    body_sha256: str

    @classmethod
    def of(cls, result: dict, path: str) -> PersistedResponse:
        metadata = {name: value for name, value in result.items() if name != "body"}
        return cls(metadata, path, hashlib.sha256(result["body"]).hexdigest())

    def restore(self, stored: dict) -> dict | None:
        """Rejoin the stored body with its metadata, or ``None`` if the file was replaced."""
        body = stored["body"]
        if hashlib.sha256(body).hexdigest() != self.body_sha256:
            return None
        return {**self.metadata, "body": body}


def read_response(path: str, key: tuple) -> dict | None:
    """Return the stored result for exactly ``key``, or ``None`` when unusable."""
    try:
        with open(path, encoding="utf-8") as f:
            row = json.load(f)
        if not isinstance(row, dict):
            return None
        if row.get("schema_version") != _CACHE_SCHEMA_VERSION:
            return None
        if tuple(row.get("key") or ()) != key:
            return None
        result = dict(row.get("result") or {})
        if isinstance(result.get("body"), str):
            result["body"] = base64.b64decode(result["body"].encode("ascii"))
        return result if isinstance(result.get("body"), bytes) else None
    except (OSError, ValueError, TypeError):
        return None


def write_response(path: str, key: tuple, result: dict, *, max_body_bytes: int) -> bool:
    """Store ``result``; ``True`` only when its exact body can be reread."""
    row = dict(result)
    body = row.get("body")
    body_size = len(body) if isinstance(body, bytes) else len(str(body or "").encode("utf-8"))
    if body_size > max_body_bytes:
        return False
    if isinstance(body, bytes):
        row["body"] = base64.b64encode(body).decode("ascii")
    headers = row.get("headers")
    if isinstance(headers, dict):
        row["headers"] = {
            name: value
            for name, value in headers.items()
            if str(name).lower() not in _SENSITIVE_RESPONSE_HEADERS
        }
    payload = {
        "schema_version": _CACHE_SCHEMA_VERSION,
        "key": list(key),
        "result": row,
    }
    tmp = f"{path}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
    return isinstance(body, bytes)
