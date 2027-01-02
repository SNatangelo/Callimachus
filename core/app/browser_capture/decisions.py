# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identity decisions and the desktop-side capture/decision queue consumers."""
from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from core.app.browser_capture import page_doi
from core.app.browser_capture.store import _delete_active_handoff_for_request
from core.shared.filesystem_paths import io_path, is_within, logical_path
from core.app.browser_capture.validation import (
    BrowserCaptureError,
    _HEX_256,
    _safe_file,
    _text,
    _uuid,
)


def _service_module():
    """Resolve the service module at call time so patched names stay effective."""
    from core.app.browser_capture import service
    return service


def _identity_decision(service, message: dict[str, Any]) -> dict[str, Any]:
    request_id = _uuid(message.get("request_id"), "request_id")
    service._reconcile_request_lifecycle(request_id)
    digest = message.get("target_sha256")
    if not isinstance(digest, str) or not _HEX_256.fullmatch(digest):
        raise BrowserCaptureError("target_sha256 must be lowercase SHA-256")
    action = message.get("action")
    if action not in {"attest_identity", "keep_unverified"}:
        raise BrowserCaptureError("identity action is unsupported")
    reason = _text(message.get("reason"), "identity decision reason", limit=1000, allow_empty=False)
    with service.store.connect() as connection:
        request = connection.execute(
            "SELECT * FROM capture_requests WHERE request_id=?", (request_id,),
        ).fetchone()
        if request is None or request["mode"] != "identity":
            raise BrowserCaptureError("identity review request is unavailable")
        if request["status"] not in {"queued", "decision_pending"}:
            raise BrowserCaptureError("identity review request is no longer pending")
        if request["target_sha256"] != digest:
            raise BrowserCaptureError("identity decision target hash does not match the live request")
    request_value = dict(request)
    try:
        task, _view = service._read_authoritative_task(request_value)
    except Exception as exc:
        raise BrowserCaptureError("identity review task is unavailable") from exc
    if (
        not service._task_matches_request(request_value, task)
        or getattr(task, "status", None) != "pending"
    ):
        raise BrowserCaptureError("identity review task or generation is no longer pending")
    evidence = service._identity_request_evidence(request_value)
    if evidence["target_sha256"] != digest:
        raise BrowserCaptureError("identity review target changed; reopen the current review")
    with service.store.connect() as connection:
        existing = connection.execute(
            "SELECT * FROM identity_decisions WHERE request_id=?", (request_id,),
        ).fetchone()
        if existing is not None:
            if existing["action"] != action or existing["target_sha256"] != digest or existing["reason"] != reason:
                raise BrowserCaptureError("identity request already has a different decision")
            return {
                "decision_id": existing["decision_id"],
                "status": existing["status"],
                "message": "Decision is waiting for the desktop controller.",
            }
        decision_id = str(uuid.uuid4())
        now = _service_module().utc_now()
        connection.execute(
            "INSERT INTO identity_decisions(decision_id,request_id,ref_id,task_id,task_generation,target_sha256,action,reason,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                decision_id, request_id, request["ref_id"], request["task_id"],
                request["task_generation"], digest, action, reason, "pending", now, now,
            ),
        )
        connection.execute(
            "UPDATE capture_requests SET status='decision_pending',updated_at=? WHERE request_id=?",
            (now, request_id),
        )
    return {
        "decision_id": decision_id,
        "status": "pending_desktop_controller",
        "message": "Decision is waiting for the desktop controller.",
    }


def _identity_request_evidence(service, request: dict[str, Any]) -> dict[str, Any]:
    from core.infra.db.repository import RunRepository

    run_dir = request.get("run_dir")
    ref_id = request.get("ref_id")
    source_text_id = request.get("source_text_id")
    if not all(isinstance(item, str) and item for item in (run_dir, ref_id, source_text_id)):
        raise BrowserCaptureError("identity review source target is incomplete")
    repo = RunRepository.open_readonly(str(run_dir))
    try:
        target = repo.source_identity_attestation_target(
            ref_id=str(ref_id), source_text_id=str(source_text_id),
        )
        source = repo.get_source_text(str(source_text_id))
    except (RuntimeError, ValueError) as exc:
        raise BrowserCaptureError(f"identity review target is unavailable: {exc}") from None
    finally:
        repo.close()
    if (
        source is None
        or target.get("target_sha256") != request.get("target_sha256")
        or target.get("source_text_sha256") != request.get("source_text_sha256")
        or source.sha256 != target.get("source_text_sha256")
    ):
        raise BrowserCaptureError("identity review target no longer matches its stored hash")
    stored_path = source.stored_path
    path_value = PurePosixPath(stored_path) if isinstance(stored_path, str) else None
    if (
        path_value is None
        or "\\" in stored_path
        or path_value.is_absolute()
        or path_value.parts[:1] != ("sources",)
        or any(part in {"", ".", ".."} for part in path_value.parts)
    ):
        raise BrowserCaptureError("identity review source path is not run-local")
    root = Path(run_dir).expanduser()
    source_path = logical_path(root / Path(*path_value.parts), strict=True)
    source_io = io_path(source_path)
    if not is_within(source_path, root) or os.path.islink(source_io) or not os.path.isfile(source_io):
        raise BrowserCaptureError("identity review source path escaped the run")
    digest = hashlib.sha256()
    preview_parts: list[str] = []
    preview_remaining = 24000
    preview_truncated = False
    with open(source_io, "rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
            if preview_remaining:
                decoded = block.decode("utf-8", errors="replace")
                take = decoded[:preview_remaining]
                preview_parts.append(take)
                if len(decoded) > preview_remaining:
                    preview_truncated = True
                preview_remaining -= len(take)
            else:
                preview_truncated = True
    if digest.hexdigest() != target["source_text_sha256"]:
        raise BrowserCaptureError("identity review source bytes do not match the stored source hash")
    snapshot = target
    reference = snapshot.get("reference") if isinstance(snapshot.get("reference"), dict) else {}
    source_identity = snapshot.get("source_identity") if isinstance(snapshot.get("source_identity"), dict) else {}
    resolve_identity = snapshot.get("resolve_identity") if isinstance(snapshot.get("resolve_identity"), dict) else {}
    return {
        "target_sha256": snapshot["target_sha256"],
        "reference": {
            key: reference.get(key)
            for key in ("ref_number", "raw_entry", "title", "doi", "pmid", "url", "isbn", "year", "authors")
            if reference.get(key) not in (None, "", [], {})
        },
        "source": {
            "source_text_id": snapshot["source_text_id"],
            "sha256": snapshot["source_text_sha256"],
            "tier": snapshot["source_tier"],
            **{
                key: source_identity.get(key)
                for key in ("identity_key", "origin", "mapping", "match_signal", "match_score", "identity_status", "identity_note", "supplied_by", "supplied_via")
                if source_identity.get(key) is not None
            },
        },
        "resolve": {
            key: resolve_identity.get(key)
            for key in ("status", "matched_title", "reference_status_tag", "fabrication_risk", "retracted", "resolution_basis", "reason", "tag_reason", "resolved_identifier")
            if resolve_identity.get(key) is not None
        },
        "source_preview": "".join(preview_parts),
        "source_preview_truncated": preview_truncated,
    }


def pending_task_captures(
    service, *, run_dir: str | os.PathLike[str] | None = None,
) -> list[dict[str, Any]]:
    service._reconcile_pending_lifecycles(run_dir, mode="task")
    with service.store.connect() as connection:
        if run_dir is None:
            rows = connection.execute(
                "SELECT c.*,r.run_dir,r.ref_id,r.task_id,r.task_generation,r.task_kind,r.target_sha256 "
                "FROM captures c JOIN capture_requests r USING(request_id) "
                "WHERE c.mode='task' AND c.status IN ('awaiting_desktop_stage','staged','answered') "
                "ORDER BY c.created_at,c.capture_id"
            ).fetchall()
        else:
            target = str(Path(run_dir).expanduser().resolve())
            rows = connection.execute(
                "SELECT c.*,r.run_dir,r.ref_id,r.task_id,r.task_generation,r.task_kind,r.target_sha256 "
                "FROM captures c JOIN capture_requests r USING(request_id) "
                "WHERE c.mode='task' AND r.run_dir=? AND c.status IN ('awaiting_desktop_stage','staged','answered') "
                "ORDER BY c.created_at,c.capture_id", (target,),
            ).fetchall()
    result = []
    for row in rows:
        value = service._capture_view(dict(row))
        metadata = service._load_capture_metadata(str(row["capture_id"]))
        value.update({
            "run_dir": row["run_dir"],
            "ref_id": row["ref_id"],
            "task_id": row["task_id"],
            "task_generation": row["task_generation"],
            "task_kind": row["task_kind"],
            "target_sha256": row["target_sha256"],
            "file_path": str(_safe_file(row["file_path"], service.store.files_dir)),
            "source_tier": row["task_source_tier"],
            "operator_confirmed": bool(row["operator_confirmed"]),
            "operator_reason": row["operator_reason"],
            "metadata": metadata,
            "confirmed_page_doi": page_doi.confirmed(metadata, row["operator_reason"]),
        })
        result.append(value)
    return result


def ack_task_capture(
    service, capture_id: str, status: str, *, reason: str | None = None,
) -> dict[str, Any]:
    capture_id = _uuid(capture_id, "capture_id")
    if status not in {"staged", "answered", "rejected"}:
        raise BrowserCaptureError("task capture acknowledgement status is invalid")
    detail = None if reason is None else _text(reason, "acknowledgement reason", limit=1000)
    if status == "answered":
        with service.store.connect() as connection:
            prior = connection.execute(
                "SELECT request_id FROM captures WHERE capture_id=? AND mode='task'",
                (capture_id,),
            ).fetchone()
        if prior is None:
            raise BrowserCaptureError("task capture is missing")
        service._reconcile_request_lifecycle(str(prior["request_id"]))
    with service.store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM captures WHERE capture_id=? AND mode='task'", (capture_id,),
        ).fetchone()
        if row is None:
            raise BrowserCaptureError("task capture is missing")
        if row["status"] == status or (status == "answered" and row["status"] == "applied"):
            return service._capture_view(dict(row))
    if status == "answered":
        raise BrowserCaptureError(
            "the bound Guided Fetch task has not durably accepted this capture"
        )
    allowed = {
        "awaiting_desktop_stage": {"staged", "rejected"},
        "staged": {"rejected"},
        "answered": {"rejected"},
        "applied": set(),
        "rejected": set(),
    }
    with service.store.connect() as connection:
        if status not in allowed.get(row["status"], set()):
            raise BrowserCaptureError("task acknowledgement would skip or reverse a lifecycle state")
        connection.execute(
            "UPDATE captures SET status=?,last_error=?,updated_at=? WHERE capture_id=?",
            (status, detail, _service_module().utc_now(), capture_id),
        )
        if status == "rejected":
            connection.execute(
                "UPDATE capture_requests SET status='completed',updated_at=? WHERE request_id=?",
                (_service_module().utc_now(), row["request_id"]),
            )
            _delete_active_handoff_for_request(connection, row["request_id"])
    return service._capture_view(service._capture_row(capture_id))


def pending_identity_decisions(
    service, *, run_dir: str | os.PathLike[str] | None = None,
) -> list[dict[str, Any]]:
    service._reconcile_pending_lifecycles(run_dir, mode="identity")
    query = (
        "SELECT d.*,r.run_dir,r.source_text_id,r.source_text_sha256,r.source_tier,"
        "r.citation_title,r.citation_raw_entry,r.citation_doi,r.citation_pmid,r.citation_pmcid,r.citation_arxiv_id,r.citation_isbn,r.citation_year,r.citation_authors "
        "FROM identity_decisions d JOIN capture_requests r USING(request_id) "
        "WHERE d.status='pending'"
    )
    params: tuple[Any, ...] = ()
    if run_dir is not None:
        query += " AND r.run_dir=?"
        params = (str(Path(run_dir).expanduser().resolve()),)
    query += " ORDER BY d.created_at,d.decision_id"
    with service.store.connect() as connection:
        rows = connection.execute(query, params).fetchall()
    result = []
    for row in rows:
        value = dict(row)
        try:
            value["identity_review"] = service._identity_request_evidence(value)
        except BrowserCaptureError as exc:
            value["identity_review_error"] = str(exc)
        result.append(value)
    return result


def ack_identity_decision(
    service, decision_id: str, status: str, *, reason: str | None = None,
) -> dict[str, Any]:
    decision_id = _uuid(decision_id, "decision_id")
    if status not in {"answered", "rejected"}:
        raise BrowserCaptureError("identity acknowledgement status is invalid")
    detail = None if reason is None else _text(reason, "identity acknowledgement reason", limit=1000)
    if status == "answered":
        with service.store.connect() as connection:
            prior = connection.execute(
                "SELECT request_id FROM identity_decisions WHERE decision_id=?",
                (decision_id,),
            ).fetchone()
        if prior is None:
            raise BrowserCaptureError("identity decision is missing")
        service._reconcile_request_lifecycle(str(prior["request_id"]))
    with service.store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM identity_decisions WHERE decision_id=?", (decision_id,),
        ).fetchone()
        if row is None:
            raise BrowserCaptureError("identity decision is missing")
        if row["status"] in {"answered", "applied"} and status == "answered":
            return dict(row)
        if row["status"] in {"answered", "applied", "rejected"}:
            raise BrowserCaptureError("identity decision has already been acknowledged")
        now = _service_module().utc_now()
        if status == "rejected":
            connection.execute(
                "UPDATE identity_decisions SET status='rejected',result_reason=?,updated_at=? WHERE decision_id=?",
                (detail, now, decision_id),
            )
            connection.execute(
                "UPDATE capture_requests SET status='decision_rejected',updated_at=? WHERE request_id=?",
                (now, row["request_id"]),
            )
        else:
            raise BrowserCaptureError(
                "the bound identity task has not durably accepted this decision"
            )
        _delete_active_handoff_for_request(connection, row["request_id"])
        updated = connection.execute(
            "SELECT * FROM identity_decisions WHERE decision_id=?", (decision_id,),
        ).fetchone()
    return dict(updated)
