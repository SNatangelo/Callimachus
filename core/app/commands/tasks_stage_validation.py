# core/app/commands/tasks_stage_validation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch stage record schema, path and file validation."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import threading
from typing import Any

from core.app.commands.tasks_support import _file_sha256
from core.shared.filesystem_paths import io_path, logical_path


_GUIDED_FETCH_STAGE_SCHEMA = "callimachus.guided-fetch-stage.v2"
_GUIDED_FETCH_STAGE_ROOT = "sources/guided_fetch_stages"
_GUIDED_FETCH_STAGE_LOCK = threading.RLock()
_GUIDED_FETCH_STAGE_FIELDS = {
    "schema", "action", "sequence", "event_id", "task_id", "task_kind",
    "task_generation", "ref_id", "source_tier", "identity_attested",
    "source_ref", "original_filename", "original_path", "controlled_path",
    "sha256", "byte_count", "supersedes_ocr_scan_ids", "source_metadata",
}
_GUIDED_FETCH_IDENTITY_SKIP_FIELDS = {
    "schema", "action", "sequence", "event_id", "task_id", "task_kind",
    "task_generation", "ref_id", "source_tier", "source_stage_event_id",
    "source_sha256", "actor_type",
}
def guided_fetch_stage_key(ref_id: str) -> str:
    """Return the 16-hex stage directory key of ``ref_id``.

    The key only names a directory. Every record keeps its full ``ref_id``,
    and the loader fails closed when one directory holds two references.
    """
    return hashlib.sha256(ref_id.encode("utf-8")).hexdigest()[:16]


_GUIDED_FETCH_STAGE_FILENAME = re.compile(r"^(?P<sequence>[0-9]{8})-(?P<event_id>[0-9a-f]{12})\.json$")


def _validate_guided_fetch_stage_record(record: Any, *, ref_key: str) -> None:
    if isinstance(record, dict) and record.get("action") == "identity_skip":
        _validate_guided_fetch_identity_skip_record(record, ref_key=ref_key)
        return
    # A stage that accepts identity warnings names them; any other has no field.
    if not isinstance(record, dict) or set(record) - {
        "accepted_identity_warnings",
    } != _GUIDED_FETCH_STAGE_FIELDS:
        raise ValueError("guided Fetch stage record has unsupported fields")
    if (
        record.get("schema") != _GUIDED_FETCH_STAGE_SCHEMA
        or record.get("action") not in {"stage", "discard"}
        or type(record.get("sequence")) is not int
        or record["sequence"] < 1
        or not isinstance(record.get("event_id"), str)
        or not re.fullmatch(r"[0-9a-f]{12}", record["event_id"])
        or not isinstance(record.get("task_id"), str)
        or not record["task_id"].strip()
        or record.get("task_kind") not in {"fetch", "browser_challenge"}
        or type(record.get("task_generation")) is not int
        or record["task_generation"] < 0
        or not isinstance(record.get("ref_id"), str)
        or guided_fetch_stage_key(record["ref_id"]) != ref_key
    ):
        raise ValueError("guided Fetch stage identity is invalid")
    ocr_ids = record.get("supersedes_ocr_scan_ids")
    if (
        not isinstance(ocr_ids, list)
        or ocr_ids != sorted(set(ocr_ids))
        or any(not isinstance(item, str) or not re.fullmatch(r"[0-9a-f]{64}", item) for item in ocr_ids)
    ):
        raise ValueError("guided Fetch OCR supersession list is invalid")
    if record["action"] == "discard":
        if any(record.get(key) is not None for key in (
            "source_tier", "identity_attested", "source_ref", "original_filename",
            "original_path", "controlled_path", "sha256", "byte_count",
            "source_metadata",
        )):
            raise ValueError("guided Fetch discard event must not contain a source")
        return
    if (
        record.get("source_tier") not in {"fulltext", "abstract"}
        or record.get("identity_attested") is not True
        or not isinstance(record.get("original_filename"), str)
        or not record["original_filename"]
        or Path(record["original_filename"]).name != record["original_filename"]
        or not isinstance(record.get("original_path"), str)
        or not record["original_path"].strip()
        or not isinstance(record.get("source_ref"), (str, type(None)))
        or not isinstance(record.get("controlled_path"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", str(record.get("sha256") or ""))
        or type(record.get("byte_count")) is not int
        or record["byte_count"] < 0
    ):
        raise ValueError("guided Fetch source artifact metadata is invalid")
    source_metadata = record.get("source_metadata")
    if source_metadata is not None:
        if not isinstance(source_metadata, dict) or (
                record.get("source_tier") != "fulltext" and set(source_metadata) - {"doi"}):
            raise ValueError("guided Fetch source metadata is invalid")
        from core.app.library.catalog_metadata import _normalize_metadata

        try:
            _normalize_metadata(source_metadata, {})
        except (TypeError, ValueError):
            raise ValueError("guided Fetch source metadata is invalid") from None
    if "accepted_identity_warnings" in record:
        from core.fetch.admission import identity_warnings

        accepted = record["accepted_identity_warnings"]
        try:
            canonical = identity_warnings.validated(accepted)
        except ValueError:
            canonical = ()
        if not canonical or list(canonical) != accepted:
            raise ValueError("guided Fetch accepted identity warnings are invalid")


def _validate_guided_fetch_identity_skip_record(
    record: dict[str, Any], *, ref_key: str,
) -> None:
    if not isinstance(record, dict) or set(record) != _GUIDED_FETCH_IDENTITY_SKIP_FIELDS:
        raise ValueError("guided Fetch identity skip event has unsupported fields")
    if (
        record.get("schema") != _GUIDED_FETCH_STAGE_SCHEMA
        or record.get("action") != "identity_skip"
        or type(record.get("sequence")) is not int
        or record["sequence"] < 1
        or not isinstance(record.get("event_id"), str)
        or not re.fullmatch(r"[0-9a-f]{12}", record["event_id"])
        or not isinstance(record.get("task_id"), str)
        or not record["task_id"].strip()
        or record.get("task_kind") not in {"fetch", "browser_challenge"}
        or type(record.get("task_generation")) is not int
        or record["task_generation"] < 0
        or not isinstance(record.get("ref_id"), str)
        or guided_fetch_stage_key(record["ref_id"]) != ref_key
        or record.get("source_tier") not in {"fulltext", "abstract"}
        or not isinstance(record.get("source_stage_event_id"), str)
        or not re.fullmatch(r"[0-9a-f]{12}", record["source_stage_event_id"])
        or not isinstance(record.get("source_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", record["source_sha256"])
        or record.get("actor_type") != "user"
    ):
        raise ValueError("guided Fetch identity skip event binding is invalid")


def _guided_fetch_stage_payload(root: Path, record: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "found": True,
        "guided_fetch": True,
        "identity_attested": record["identity_attested"],
        "source_tier": record["source_tier"],
        "file_path": str(root.joinpath(*PurePosixPath(record["controlled_path"]).parts)),
    }
    if record["source_ref"] is not None:
        payload["url"] = record["source_ref"]
    if record.get("source_metadata") is not None:
        payload["source_metadata"] = record["source_metadata"]
    if record.get("accepted_identity_warnings"):
        payload["accepted_identity_warnings"] = list(record["accepted_identity_warnings"])
    return payload


def _validate_guided_fetch_stage_files(root: Path, record: dict[str, Any]) -> None:
    _validate_guided_fetch_stage_file(
        root, record["controlled_path"], ref_id=record["ref_id"],
        sequence=record["sequence"], event_id=record["event_id"], suffix="source",
        sha256=record["sha256"], byte_count=record["byte_count"],
    )


def _validate_committed_guided_fetch_stage_files(
    root: Path, record: dict[str, Any], checkpoint_files: dict[str, tuple[str, int]],
) -> None:
    _validate_guided_fetch_stage_files(root, record)
    expected = checkpoint_files.get(record["controlled_path"])
    if expected != (record["sha256"], record["byte_count"]):
        raise ValueError("guided Fetch controlled copy is absent from the signed checkpoint")


def _validate_guided_fetch_stage_file(
    root: Path,
    relative: str,
    *,
    ref_id: str,
    sequence: int,
    event_id: str,
    suffix: str,
    sha256: str,
    byte_count: int,
) -> None:
    if (
        not isinstance(relative, str) or "\\" in relative
        or PurePosixPath(relative).is_absolute()
        or re.match(r"^[A-Za-z]:", relative)
    ):
        raise ValueError("guided Fetch controlled path is invalid")
    parts = PurePosixPath(relative).parts
    ref_key = guided_fetch_stage_key(ref_id)
    if (
        len(parts) != 4 or parts[:3] != ("sources", "guided_fetch_stages", ref_key)
        or not parts[3].startswith(f"{sequence:08d}-{event_id}-{suffix}")
    ):
        raise ValueError("guided Fetch controlled path is outside its event directory")
    path = root.joinpath(*parts)
    path_io = Path(io_path(path))
    if path_io.is_symlink() or not path_io.is_file():
        raise ValueError("guided Fetch controlled source copy is missing")
    resolved = logical_path(path, strict=True)
    resolved.relative_to(root)
    if _file_sha256(resolved) != sha256 or path_io.stat().st_size != byte_count:
        raise ValueError("guided Fetch controlled source copy failed its hash")


def _copy_guided_fetch_stage_file(
    source: Path,
    temporary: Path,
    target: Path,
    *,
    expected_sha256: str | None,
    expected_byte_count: int | None,
) -> None:
    source_io = Path(io_path(source))
    temporary_io = Path(io_path(temporary))
    target_io = Path(io_path(target))
    if source_io.is_symlink() or not source_io.is_file():
        raise ValueError("guided Fetch source changed before its controlled copy")
    with source_io.open("rb") as reader, temporary_io.open("xb") as writer:
        shutil.copyfileobj(reader, writer, length=1024 * 1024)
        writer.flush()
        os.fsync(writer.fileno())
    if (
        _file_sha256(temporary) != expected_sha256
        or temporary_io.stat().st_size != expected_byte_count
    ):
        raise ValueError("guided Fetch source changed while it was being copied")
    if os.path.lexists(target_io):
        raise ValueError("guided Fetch controlled source copy already exists")
    os.replace(temporary_io, target_io)
