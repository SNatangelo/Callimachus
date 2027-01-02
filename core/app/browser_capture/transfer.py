# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Chunked capture upload, commit, status and task confirmation."""
from __future__ import annotations

import base64
import binascii
import os
import time
import uuid
from pathlib import Path
from typing import Any

from core.app.browser_capture import page_doi
from core.app.browser_capture.store import CHUNK_BYTES, MAX_CAPTURE_BYTES, _sync_directory
from core.shared.filesystem_paths import io_path
from core.app.browser_capture.validation import (
    BrowserCaptureError,
    _HEX_256,
    _extension_set,
    _safe_file,
    _safe_filename,
    _safe_url,
    _sha256_file,
    _text,
    _uuid,
)


# Far beyond any live transfer: a capture is sent in one sitting.
_ABANDONED_UPLOAD_SECONDS = 24 * 60 * 60


def _service_module():
    """Resolve the service module at call time so patched names stay effective."""
    from core.app.browser_capture import service
    return service


def _begin(service, message: dict[str, Any]) -> dict[str, Any]:
    capture_id = _uuid(message.get("capture_id"), "capture_id")
    request_id_value = message.get("request_id")
    request_id = None if request_id_value is None else _uuid(request_id_value, "request_id")
    file_name_raw = _text(message.get("file_name"), "file name", limit=240, allow_empty=False)
    extension = Path(file_name_raw.replace("\\", "/")).suffix.casefold()
    if not extension or extension not in _extension_set():
        raise BrowserCaptureError("capture format is not in the current supported format registry")
    file_name = _safe_filename(file_name_raw, extension)
    content_type = _text(message.get("content_type", "application/octet-stream"), "content type", limit=160, allow_empty=False).lower()
    source_url = _safe_url(message.get("source_url"))
    role = message.get("role", "main")
    if role not in {"main", "supplement"}:
        raise BrowserCaptureError("capture role must be main or supplement")
    if role == "supplement":
        raise BrowserCaptureError("supplements can be saved as a copy, but cannot enter a reusable full-text capture")
    size = message.get("size")
    if type(size) is not int or size < 1 or size > MAX_CAPTURE_BYTES:
        raise BrowserCaptureError("capture size is outside the supported range")
    digest = message.get("sha256")
    if not isinstance(digest, str) or not _HEX_256.fullmatch(digest):
        raise BrowserCaptureError("capture SHA-256 must be lowercase hexadecimal")
    chunk_count = (size + CHUNK_BYTES - 1) // CHUNK_BYTES
    request: dict[str, Any] | None = None
    if request_id is not None:
        request = service._request(request_id)
        if request["mode"] not in {"task", "library"}:
            raise BrowserCaptureError("this request cannot receive a file capture")
    part_path = service.store.uploads_dir / f"{capture_id}.part"
    with service.store.connect() as connection:
        prior = connection.execute(
            "SELECT * FROM captures WHERE capture_id=?", (capture_id,),
        ).fetchone()
        if prior is not None:
            if (
                prior["expected_sha256"] != digest
                or prior["request_id"] != request_id
                or prior["byte_count"] != size
                or prior["file_name"] != file_name
                or prior["extension"] != extension
                or prior["content_type"] != content_type
                or prior["source_url"] != source_url
                or prior["role"] != role
            ):
                raise BrowserCaptureError("capture id was already used for different content")
            return {
                "capture_id": capture_id, "status": prior["status"],
                "next_sequence": chunk_count, "chunk_bytes": CHUNK_BYTES,
            }
        upload = connection.execute(
            "SELECT * FROM capture_uploads WHERE capture_id=?", (capture_id,),
        ).fetchone()
        if upload is not None:
            if (
                upload["expected_sha256"] != digest
                or upload["expected_size"] != size
                or upload["request_id"] != request_id
                or upload["file_name"] != file_name
                or upload["extension"] != extension
                or upload["content_type"] != content_type
                or upload["source_url"] != source_url
                or upload["role"] != role
            ):
                raise BrowserCaptureError("capture id was already used for different content")
            return {
                "capture_id": capture_id,
                "status": "uploading",
                "next_sequence": upload["next_sequence"],
                "bytes_received": upload["bytes_received"],
                "chunk_bytes": CHUNK_BYTES,
            }
        if part_path.exists() or part_path.is_symlink():
            raise BrowserCaptureError("an incomplete upload file already exists")
        part_path.touch(exist_ok=False)
        try:
            connection.execute(
                "INSERT INTO capture_uploads(capture_id,request_id,file_name,extension,content_type,source_url,role,expected_size,expected_sha256,chunk_count,next_sequence,bytes_received,part_path,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,0,0,?,'uploading',?)",
                (
                    capture_id, request_id, file_name, extension, content_type, source_url,
                    role, size, digest, chunk_count, str(part_path), _service_module().utc_now(),
                ),
            )
        except BaseException:
            # Without its row the body would block this capture id for good.
            part_path.unlink(missing_ok=True)
            raise
    return {
        "capture_id": capture_id,
        "status": "uploading",
        "next_sequence": 0,
        "bytes_received": 0,
        "chunk_bytes": CHUNK_BYTES,
    }


def _chunk(service, message: dict[str, Any]) -> dict[str, Any]:
    capture_id = _uuid(message.get("capture_id"), "capture_id")
    sequence = message.get("sequence")
    if type(sequence) is not int or sequence < 0:
        raise BrowserCaptureError("chunk sequence must be a non-negative integer")
    encoded = message.get("data")
    if not isinstance(encoded, str) or len(encoded) > CHUNK_BYTES * 2:
        raise BrowserCaptureError("chunk data is missing or too large")
    try:
        block = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise BrowserCaptureError("chunk data is not valid base64") from None
    if not block or len(block) > CHUNK_BYTES:
        raise BrowserCaptureError("chunk length is outside the supported range")
    with service.store.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        upload = connection.execute(
            "SELECT * FROM capture_uploads WHERE capture_id=?", (capture_id,),
        ).fetchone()
        if upload is None or upload["status"] != "uploading":
            raise BrowserCaptureError("upload is missing or no longer writable")
        path = _safe_file(upload["part_path"], service.store.uploads_dir)
        expected_sequence = int(upload["next_sequence"])
        expected_bytes = int(upload["bytes_received"])
        if sequence < expected_sequence:
            with open(io_path(path), "rb") as existing:
                existing.seek(sequence * CHUNK_BYTES)
                prior = existing.read(len(block))
            if prior != block:
                raise BrowserCaptureError("retried chunk differs from the durable upload")
            return {
                "capture_id": capture_id, "next_sequence": expected_sequence,
                "bytes_received": expected_bytes, "duplicate": True,
            }
        if sequence != expected_sequence:
            raise BrowserCaptureError("chunk is out of sequence")
        if expected_bytes + len(block) > int(upload["expected_size"]):
            raise BrowserCaptureError("chunk exceeds the declared capture size")
        if sequence < int(upload["chunk_count"]) - 1 and len(block) != CHUNK_BYTES:
            raise BrowserCaptureError("non-final chunk has an invalid length")
        observed_size = path.stat().st_size
        if observed_size < expected_bytes:
            raise BrowserCaptureError("durable upload body is shorter than its recorded byte count")
        if observed_size > expected_bytes:
            if observed_size > expected_bytes + CHUNK_BYTES:
                raise BrowserCaptureError("durable upload body has unexpected extra bytes")
            # The previous append may have reached disk before its SQLite
            # transaction rolled back. Reconcile precisely that uncommitted
            # suffix before accepting the same sequence again.
            with path.open("r+b") as target:
                target.truncate(expected_bytes)
                target.flush()
                os.fsync(target.fileno())
        with path.open("r+b") as target:
            target.seek(expected_bytes)
            target.write(block)
            target.flush()
            os.fsync(target.fileno())
        new_bytes = expected_bytes + len(block)
        connection.execute(
            "UPDATE capture_uploads SET next_sequence=?,bytes_received=? WHERE capture_id=?",
            (expected_sequence + 1, new_bytes, capture_id),
        )
    return {
        "capture_id": capture_id,
        "next_sequence": sequence + 1,
        "bytes_received": new_bytes,
        "duplicate": False,
    }


def _commit(service, message: dict[str, Any]) -> dict[str, Any]:
    capture_id = _uuid(message.get("capture_id"), "capture_id")
    with service.store.connect() as connection:
        prior = connection.execute(
            "SELECT * FROM captures WHERE capture_id=?", (capture_id,),
        ).fetchone()
        if prior is not None:
            return service._capture_view(dict(prior))
        upload = connection.execute(
            "SELECT * FROM capture_uploads WHERE capture_id=?", (capture_id,),
        ).fetchone()
        if upload is None or upload["status"] != "uploading":
            raise BrowserCaptureError("upload is missing or cannot be committed")
        if (
            upload["bytes_received"] != upload["expected_size"]
            or upload["next_sequence"] != upload["chunk_count"]
        ):
            raise BrowserCaptureError("upload is incomplete")
        final_path = service.store.files_dir / f"{capture_id}{upload['extension']}"
        part_candidate = Path(upload["part_path"])
        final_exists = final_path.exists() or final_path.is_symlink()
        part_exists = part_candidate.exists() or part_candidate.is_symlink()
        if final_exists:
            final_file = _safe_file(final_path, service.store.files_dir)
            if (
                os.stat(io_path(final_file)).st_size != int(upload["expected_size"])
                or _sha256_file(final_file) != upload["expected_sha256"]
            ):
                raise BrowserCaptureError("capture destination already contains different bytes")
            observed = str(upload["expected_sha256"])
            if part_exists:
                part_file = _safe_file(part_candidate, service.store.uploads_dir)
                if (
                    os.stat(io_path(part_file)).st_size != int(upload["expected_size"])
                    or _sha256_file(part_file) != upload["expected_sha256"]
                ):
                    raise BrowserCaptureError("recovery upload body differs from the committed capture")
        else:
            if not part_exists:
                raise BrowserCaptureError("upload body and committed capture are both missing")
            part_path = _safe_file(part_candidate, service.store.uploads_dir)
            observed = _sha256_file(part_path)
            if observed != upload["expected_sha256"]:
                connection.execute(
                    "UPDATE capture_uploads SET status='rejected' WHERE capture_id=?",
                    (capture_id,),
                )
                # Keep the refusal: raising inside the transaction would undo it.
                connection.commit()
                try:
                    part_path.unlink()
                except OSError:
                    pass  # cleared at a later host start
                raise BrowserCaptureError("capture SHA-256 does not match the declared digest")
            os.replace(io_path(part_path), final_path)
            _sync_directory(service.store.files_dir)
            final_file = _safe_file(final_path, service.store.files_dir)
        mode = "library"
        if upload["request_id"] is not None:
            request = connection.execute(
                "SELECT mode FROM capture_requests WHERE request_id=?",
                (upload["request_id"],),
            ).fetchone()
            if request is None or request["mode"] not in {"library", "task"}:
                raise BrowserCaptureError("capture request is no longer valid")
            mode = str(request["mode"])
        session_id = str(uuid.uuid4())
        now = _service_module().utc_now()
        status = "library_review" if mode == "library" else "pending_review"
        connection.execute(
            "INSERT INTO captures(capture_id,request_id,mode,status,file_name,extension,content_type,source_url,role,expected_sha256,byte_count,file_path,importer_session_id,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                capture_id, upload["request_id"], mode, status,
                upload["file_name"], upload["extension"], upload["content_type"],
                upload["source_url"], upload["role"], observed, upload["expected_size"],
                str(final_path), session_id, now, now,
            ),
        )
        connection.execute("DELETE FROM capture_uploads WHERE capture_id=?", (capture_id,))
        row = connection.execute(
            "SELECT * FROM captures WHERE capture_id=?", (capture_id,),
        ).fetchone()
    if part_exists:
        # A matching duplicate body may remain after a crash between a
        # successful move and SQLite commit. Remove it only after the
        # capture row is durable.
        try:
            part_candidate.unlink()
            _sync_directory(service.store.uploads_dir)
        except FileNotFoundError:
            pass
    return service._capture_view(dict(row))


def clear_abandoned_uploads(store) -> None:
    """Delete upload bodies nothing has written to for a day, with their rows.

    Only ``uploads/*.part`` files are touched, never a completed capture. A
    refused capture keeps its row, so that it stays refused.
    """
    cutoff = time.time() - _ABANDONED_UPLOAD_SECONDS
    abandoned = []
    with store.connect() as connection:
        # Chunks are appended under the same write lock.
        connection.execute("BEGIN IMMEDIATE")
        for path in store.uploads_dir.glob("*.part"):
            try:
                if str(uuid.UUID(path.stem)) != path.stem or path.lstat().st_mtime > cutoff:
                    continue
            except (OSError, ValueError):
                continue
            abandoned.append(path)
            row = connection.execute(
                "SELECT extension,status FROM capture_uploads WHERE capture_id=?", (path.stem,),
            ).fetchone()
            # A body already moved into files/ still needs its row to be committed.
            if (
                row is not None and row["status"] != "rejected"
                and not (store.files_dir / f"{path.stem}{row['extension']}").exists()
            ):
                connection.execute("DELETE FROM capture_uploads WHERE capture_id=?", (path.stem,))
    # Rows first: a body left by an interruption here is found again next time,
    # a row without its body would never be.
    for path in abandoned:
        try:
            path.unlink()
        except OSError:
            pass


def _capture_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "capture_id": row["capture_id"],
        "request_id": row.get("request_id"),
        "mode": row["mode"],
        "status": row["status"],
        "file_name": row["file_name"],
        "extension": row["extension"],
        "content_type": row["content_type"],
        "source_url": row.get("source_url"),
        "role": row["role"],
        "sha256": row["expected_sha256"],
        "byte_count": row["byte_count"],
        "source_tier": row.get("task_source_tier"),
        "operator_confirmed": bool(row.get("operator_confirmed")),
        "reason": row.get("last_error"),
        "updated_at": row.get("updated_at"),
    }


def _status(service, message: dict[str, Any]) -> dict[str, Any]:
    if message.get("capture_id") is not None:
        capture_id = _uuid(message.get("capture_id"), "capture_id")
        with service.store.connect() as connection:
            row = connection.execute(
                "SELECT * FROM captures WHERE capture_id=?", (capture_id,),
            ).fetchone()
            upload = connection.execute(
                "SELECT next_sequence,bytes_received,chunk_count,expected_size FROM capture_uploads WHERE capture_id=?",
                (capture_id,),
            ).fetchone()
        if row is not None:
            service._reconcile_request_lifecycle(str(row["request_id"]))
            row = service._capture_row(capture_id)
            return {
                **service._capture_view(row),
                "metadata": service._load_capture_metadata(capture_id),
            }
        if upload is not None:
            return {
                "capture_id": capture_id,
                "status": "uploading",
                "next_sequence": upload["next_sequence"],
                "bytes_received": upload["bytes_received"],
                "chunk_count": upload["chunk_count"],
                "expected_size": upload["expected_size"],
            }
        raise BrowserCaptureError("capture id is unknown")
    request_id = _uuid(message.get("request_id"), "request_id")
    service._reconcile_request_lifecycle(request_id)
    request = service._request(request_id)
    with service.store.connect() as connection:
        rows = connection.execute(
            "SELECT * FROM captures WHERE request_id=? ORDER BY created_at,rowid",
            (request_id,),
        ).fetchall()
    return {
        "request": service._request_view(request),
        "captures": [service._capture_view(dict(row)) for row in rows],
    }


def _task_confirm(service, message: dict[str, Any]) -> dict[str, Any]:
    request_id = _uuid(message.get("request_id"), "request_id")
    capture_id = _uuid(message.get("capture_id"), "capture_id")
    tier = message.get("source_tier", "fulltext")
    if tier not in {"fulltext", "abstract"}:
        raise BrowserCaptureError("source tier must be fulltext or abstract")
    reason = _text(message.get("reason"), "operator confirmation reason", limit=1000, allow_empty=False)
    metadata = service._normalize_metadata(message.get("metadata", {}))
    with service.store.connect() as connection:
        request = connection.execute(
            "SELECT * FROM capture_requests WHERE request_id=?", (request_id,),
        ).fetchone()
        capture = connection.execute(
            "SELECT * FROM captures WHERE capture_id=?", (capture_id,),
        ).fetchone()
        if request is None or request["mode"] != "task" or capture is None:
            raise BrowserCaptureError("task request or capture is unavailable")
        if capture["request_id"] != request_id or capture["mode"] != "task":
            raise BrowserCaptureError("capture does not belong to this task")
        if capture["role"] != "main":
            raise BrowserCaptureError("only a selected main source can be sent to Guided Fetch")
        if capture["status"] not in {"pending_review", "awaiting_desktop_stage"}:
            raise BrowserCaptureError("capture is no longer available for Guided Fetch")
    metadata, reason = page_doi.confirm(
        message.get("confirmed_page_doi"), metadata,
        service._request_view(service._request(request_id)), reason,
    )
    service._save_capture_metadata(capture_id, metadata)
    with service.store.connect() as connection:
        connection.execute(
            "UPDATE captures SET status='awaiting_desktop_stage',task_source_tier=?,operator_confirmed=1,operator_reason=?,updated_at=?,last_error=NULL WHERE capture_id=?",
            (tier, reason, _service_module().utc_now(), capture_id),
        )
        updated = connection.execute(
            "SELECT * FROM captures WHERE capture_id=?", (capture_id,),
        ).fetchone()
    return {
        "capture": service._capture_view(dict(updated)),
        "task": service._request_view(service._request(request_id)),
        "message": "Queued for desktop review; Guided Fetch has not been completed.",
    }
