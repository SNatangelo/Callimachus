# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Authenticated, bounded control frames for desktop source corrections."""
from __future__ import annotations

import base64
import hashlib
import json
import queue
import re
from typing import Any, Mapping

from core.app.source_corrections.contracts import canonical_json
from core.fetch.transport.network_consent import encode_message


_REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_CHUNK_BYTES = 6000
_MAX_BYTES = 16 * 1024 * 1024
_MAX_PARTS = (_MAX_BYTES + _CHUNK_BYTES - 1) // _CHUNK_BYTES
_MAX_ASSEMBLIES = 32
_REQUEST_FIELDS = {
    "request_id", "target_ref_id", "base_sha256", "source_texts",
    "attributions", "origin_kind", "origin_task_id",
}


def encode_request_frames(key: str, run_id: str, request: Mapping[str, Any]) -> list[str]:
    """Split a correction into independently authenticated transport frames."""
    if not isinstance(run_id, str) or not run_id or set(request) != _REQUEST_FIELDS:
        raise ValueError("source correction control request is invalid")
    request_id = request.get("request_id")
    if not isinstance(request_id, str) or _REQUEST_ID.fullmatch(request_id) is None:
        raise ValueError("source correction control request identity is invalid")
    data = canonical_json(dict(request)).encode("utf-8")
    if not data or len(data) > _MAX_BYTES:
        raise ValueError("source correction request is too large")
    digest = hashlib.sha256(data).hexdigest()
    count = (len(data) + _CHUNK_BYTES - 1) // _CHUNK_BYTES
    return [
        encode_message(key, {
            "type": "source_correction_part", "run_id": run_id,
            "request_id": request_id, "sha256": digest,
            "index": index, "count": count,
            "data": base64.b64encode(data[index * _CHUNK_BYTES:(index + 1) * _CHUNK_BYTES]).decode("ascii"),
        })
        for index in range(count)
    ]


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate source correction field")
        result[key] = value
    return result


class SourceCorrectionInbox:
    """Assemble authenticated parts without touching the active run database."""

    def __init__(self):
        self._assemblies: dict[str, dict[str, Any]] = {}
        self._ready: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()

    def accept(self, payload: object) -> bool:
        if not isinstance(payload, dict) or set(payload) != {
            "type", "run_id", "request_id", "sha256", "index", "count", "data",
        } or payload.get("type") != "source_correction_part":
            return False
        request_id, run_id, digest = payload["request_id"], payload["run_id"], payload["sha256"]
        index, count = payload["index"], payload["count"]
        if (
            not isinstance(request_id, str) or _REQUEST_ID.fullmatch(request_id) is None
            or not isinstance(run_id, str) or not run_id or "\0" in run_id
            or not isinstance(digest, str) or _HASH.fullmatch(digest) is None
            or type(index) is not int or type(count) is not int
            or not 1 <= count <= _MAX_PARTS or not 0 <= index < count
            or not isinstance(payload["data"], str)
        ):
            return False
        try:
            chunk = base64.b64decode(payload["data"], validate=True)
        except (ValueError, TypeError):
            return False
        if not chunk or len(chunk) > _CHUNK_BYTES or (index < count - 1 and len(chunk) != _CHUNK_BYTES):
            return False
        if request_id not in self._assemblies and len(self._assemblies) >= _MAX_ASSEMBLIES:
            return False
        assembly = self._assemblies.setdefault(request_id, {
            "run_id": run_id, "sha256": digest, "count": count, "parts": {},
        })
        if (assembly["run_id"], assembly["sha256"], assembly["count"]) != (run_id, digest, count):
            return False
        parts = assembly["parts"]
        if index in parts and parts[index] != chunk:
            return False
        parts[index] = chunk
        if len(parts) != count:
            return True
        data = b"".join(parts[index] for index in range(count))
        del self._assemblies[request_id]
        if len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
            return False
        try:
            request = json.loads(
                data.decode("utf-8"), object_pairs_hook=_unique_object,
                parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("non-finite value")),
            )
        except (UnicodeError, ValueError):
            return False
        if not isinstance(request, dict) or set(request) != _REQUEST_FIELDS or request.get("request_id") != request_id:
            return False
        self._ready.put((run_id, request))
        return True

    def pop(self) -> tuple[str, dict[str, Any]] | None:
        try:
            return self._ready.get_nowait()
        except queue.Empty:
            return None

    def wait(self, timeout: float) -> tuple[str, dict[str, Any]] | None:
        try:
            return self._ready.get(timeout=timeout)
        except queue.Empty:
            return None

    def put_back(self, item: tuple[str, dict[str, Any]]) -> None:
        self._ready.put(item)
