# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Capture request views and matching captures to the authoritative task and its answer stage."""
from __future__ import annotations

import os
import sqlite3
import urllib.parse
from pathlib import Path
from typing import Any

from core.app.browser_capture.store import _delete_active_handoff_for_request
from core.app.browser_capture.task_source import _ACTIVE_NAVIGATION_URLS
from core.app.browser_capture.validation import BrowserCaptureError, _safe_file, _sha256_file
from core.shared.filesystem_paths import io_path, is_within, logical_path


def _service_module():
    """Resolve the service module at call time so patched names stay effective."""
    from core.app.browser_capture import service
    return service


def _request(service, request_id: str) -> dict[str, Any]:
    with service.store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM capture_requests WHERE request_id=?", (request_id,),
        ).fetchone()
    if row is None:
        raise BrowserCaptureError("capture request is missing or expired")
    value = dict(row)
    value["metadata_missing"] = [
        field for field in str(value.get("metadata_missing") or "").split(",") if field
    ]
    value["citation_authors"] = [
        item for item in str(value.get("citation_authors") or "").split("\n") if item
    ]
    return value


def _complete_request(service, request_id: str | None) -> None:
    if request_id is None:
        return
    _ACTIVE_NAVIGATION_URLS.pop(request_id, None)
    with service.store.connect() as connection:
        connection.execute(
            "UPDATE capture_requests SET status='completed',updated_at=? WHERE request_id=?",
            (_service_module().utc_now(), request_id),
        )
        _delete_active_handoff_for_request(connection, request_id)
    service.store.clear_guided_handoffs_for_request(request_id)


def _request_view(service, row: dict[str, Any]) -> dict[str, Any]:
    citation = {
        "title": row.get("citation_title"),
        "raw_entry": row.get("citation_raw_entry"),
        "authors": row.get("citation_authors") or [],
        "year": row.get("citation_year"),
        "doi": row.get("citation_doi"),
        "pmid": row.get("citation_pmid"),
        "pmcid": row.get("citation_pmcid"),
        "arxiv_id": row.get("citation_arxiv_id"),
        "isbn": row.get("citation_isbn"),
        "url": row.get("citation_url"),
    }
    view = {
        "request_id": row["request_id"],
        "mode": row["mode"],
        "status": row["status"],
        "ref_id": row.get("ref_id"),
        "task_id": row.get("task_id"),
        "task_generation": row.get("task_generation"),
        "task_kind": row.get("task_kind"),
        "target_sha256": row.get("target_sha256"),
        "source_text_id": row.get("source_text_id"),
        "source_text_sha256": row.get("source_text_sha256"),
        "source_tier": row.get("source_tier"),
        "open_url": row.get("open_url"),
        "original_citation": citation if row["mode"] != "library" else None,
        "metadata_missing": row.get("metadata_missing", []),
        "created_at": row.get("created_at"),
    }
    if row["mode"] == "task":
        bibliography = service._load_request_bibliography(str(row["request_id"]))
        view["bibliography"] = bibliography
        if row.get("task_kind") == "browser_challenge" and bibliography:
            view["bibliography_ready"] = service._challenge_bibliography_ready(row, bibliography)
    return view


def _challenge_bibliography_ready(row: dict[str, Any], bibliography: dict[str, Any]) -> bool:
    if not all(bibliography.get(field) for field in ("title", "authors", "year")):
        return False
    from core.infra.db.repository import RunRepository

    try:
        repo = RunRepository.open_readonly(str(row["run_dir"]))
        try:
            result = repo.get_resolve_result(str(row["ref_id"]))
        finally:
            repo.close()
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return False
    identifier = getattr(result, "resolved_identifier", None)
    return bool(
        getattr(result, "status", None) == "resolved"
        and getattr(result, "matched_title", None)
        and isinstance(identifier, dict)
        and str(identifier.get("validated_via") or "").strip()
    )


def _read_authoritative_task(service, request: dict[str, Any]):
    """Read the bound run task without changing its lifecycle."""
    from core.infra.db.repository import RunRepository

    run_dir = request.get("run_dir")
    task_id = request.get("task_id")
    if not isinstance(run_dir, str) or not run_dir or not isinstance(task_id, str) or not task_id:
        raise BrowserCaptureError("capture request has no bound run task")
    repo = RunRepository.open_readonly(str(Path(run_dir).expanduser().resolve()))
    try:
        task = repo.get_task(task_id)
        view = repo.task_view(task_id) if task is not None else None
        return task, view
    finally:
        repo.close()


def _task_matches_request(request: dict[str, Any], task: Any) -> bool:
    if (
        task is None
        or task.task_id != request.get("task_id")
        or task.generation != request.get("task_generation")
        or task.task_kind != request.get("task_kind")
    ):
        return False
    payload = task.task_payload if isinstance(task.task_payload, dict) else {}
    if request.get("mode") == "identity":
        return bool(
            task.task_kind == "source_identity_attestation"
            and task.slot in {"fetch", "verify"}
            and task.ref_id == request.get("ref_id")
            and payload.get("source_text_id") == request.get("source_text_id")
            and payload.get("source_text_sha256") == request.get("source_text_sha256")
            and payload.get("target_sha256") == request.get("target_sha256")
        )
    if request.get("mode") != "task" or task.slot != "fetch":
        return False
    if task.task_kind == "fetch":
        return task.ref_id == request.get("ref_id")
    if task.task_kind == "browser_challenge":
        references = payload.get("references")
        return isinstance(references, list) and any(
            isinstance(item, dict) and item.get("ref_id") == request.get("ref_id")
            for item in references
        )
    return False


def _current_capture_stage(request: dict[str, Any], capture: dict[str, Any]) -> dict[str, Any] | None:
    """Return this request's exact, current controller stage when it binds the capture."""
    if (
        capture.get("request_id") != request.get("request_id")
        or capture.get("mode") != "task"
        or capture.get("role") != "main"
        or not bool(capture.get("operator_confirmed"))
        or capture.get("status") not in {"staged", "answered"}
        or capture.get("task_source_tier") not in {"fulltext", "abstract"}
        or not isinstance(capture.get("expected_sha256"), str)
    ):
        return None
    run_dir = request.get("run_dir")
    ref_id = request.get("ref_id")
    if not isinstance(run_dir, str) or not isinstance(ref_id, str) or not ref_id:
        return None
    try:
        from core.app.commands.tasks import load_guided_fetch_stage_artifacts
        from core.app.commands.tasks_stage_validation import guided_fetch_stage_key

        state = load_guided_fetch_stage_artifacts(run_dir)
        ref_key = guided_fetch_stage_key(ref_id)
        if ref_key in state.get("issues", {}):
            return None
        latest = state.get("latest", {}).get(ref_key)
        if not isinstance(latest, dict):
            return None
        record = latest.get("record")
        payload = latest.get("payload")
        if (
            not isinstance(record, dict)
            or not isinstance(payload, dict)
            or record.get("action") != "stage"
            or record.get("task_id") != request.get("task_id")
            or record.get("task_kind") != request.get("task_kind")
            or record.get("task_generation") != request.get("task_generation")
            or record.get("ref_id") != ref_id
            or record.get("identity_attested") is not True
            or record.get("source_tier") != capture.get("task_source_tier")
            or record.get("sha256") != capture.get("expected_sha256")
            or payload.get("found") is not True
            or payload.get("guided_fetch") is not True
            or payload.get("identity_attested") is not True
            or payload.get("source_tier") != capture.get("task_source_tier")
        ):
            return None
        staged_path = payload.get("file_path")
        if not isinstance(staged_path, str) or not staged_path:
            return None
        controlled_path = logical_path(staged_path, strict=True)
        if (
            not is_within(controlled_path, Path(run_dir).expanduser())
            or not os.path.isfile(io_path(controlled_path))
            or _sha256_file(controlled_path) != capture.get("expected_sha256")
        ):
            return None
        return {
            "record": record,
            "payload": payload,
            "file_path": controlled_path,
            "sha256": capture["expected_sha256"],
            "source_tier": capture["task_source_tier"],
        }
    except (OSError, RuntimeError, TypeError, ValueError, KeyError):
        return None


def _capture_matches_task_answer(
    request: dict[str, Any], staged: dict[str, Any], view: Any,
) -> bool:
    """Require the accepted answer to cite this exact staged capture source."""
    if not isinstance(view, dict):
        return False
    answer_meta = view.get("answer_meta")
    answer = view.get("answer")
    if (
        not isinstance(answer_meta, dict)
        or answer_meta.get("accepted_for_processing") is not True
        or answer_meta.get("actor_type") != "user"
        or not isinstance(answer, dict)
    ):
        return False
    if request.get("task_kind") == "browser_challenge":
        items = answer.get("items")
        if not isinstance(items, list):
            return False
        selected = [
            item for item in items
            if isinstance(item, dict) and item.get("ref_id") == request.get("ref_id")
        ]
        if len(selected) != 1:
            return False
        answer = selected[0]
    elif request.get("task_kind") != "fetch":
        return False

    raw_path = answer.get("file_path")
    if not isinstance(raw_path, str) or not raw_path:
        return False
    try:
        run_root = logical_path(Path(request["run_dir"]).expanduser(), strict=True)
        answer_path = _safe_file(raw_path, run_root)
        answer_sha256 = _sha256_file(answer_path)
    except (BrowserCaptureError, OSError, ValueError, KeyError):
        return False
    direct_match = bool(
        answer.get("found") is True
        and answer.get("guided_fetch") is True
        and answer.get("identity_attested") is True
        and (answer.get("source_tier") or "fulltext") == staged["source_tier"]
        and answer.get("url") == staged["record"].get("source_ref")
        and answer_sha256 == staged["sha256"]
    )
    if direct_match:
        return True

    # OCR answers are derivative text files. Accept them only when the
    # task-storage attachment points to this capture's exact PDF bytes and
    # the existing Guided Fetch OCR loader validates the sidecar/text pair.
    # The sidecar's identity_attested value is preserved as-is; this does
    # not upgrade an OCR result whose admitted value is False.
    if (
        staged["source_tier"] != "fulltext"
        or answer.get("found") is not True
        or answer.get("guided_fetch") is not True
        or (answer.get("source_tier") or "fulltext") != "fulltext"
        or type(answer.get("identity_attested", False)) is not bool
        or Path(raw_path).suffix.lower() != ".txt"
    ):
        return False
    marker = "#callimachus-scan-attachment="
    source_ref = answer.get("url")
    if not isinstance(source_ref, str):
        return False
    scan_ref, separator, encoded_scan_path = source_ref.partition(marker)
    expected_scan_ref = f"urn:callimachus:ocr-scan:sha256:{staged['sha256']}"
    if not separator or scan_ref != expected_scan_ref or not encoded_scan_path:
        return False
    try:
        scan_path = _safe_file(urllib.parse.unquote(encoded_scan_path), run_root)
        if _sha256_file(scan_path) != staged["sha256"]:
            return False
        from core.app.guided_fetch import _load_guided_ocr_artifacts

        artifacts = _load_guided_ocr_artifacts(str(run_root))
    except (BrowserCaptureError, OSError, RuntimeError, ValueError, KeyError):
        return False
    identity_attested = answer.get("identity_attested", False)
    for artifact in artifacts.values():
        if (
            not isinstance(artifact, dict)
            or artifact.get("ref_id") != request.get("ref_id")
            or artifact.get("status") != "done"
            or artifact.get("discarded") is not False
            or artifact.get("scan_sha256") != staged["sha256"]
            or artifact.get("identity_attested") is not identity_attested
        ):
            continue
        try:
            artifact_scan = _safe_file(artifact.get("scan_path"), run_root)
            text_path = _safe_file(artifact.get("text_file_path"), run_root)
        except (BrowserCaptureError, OSError, RuntimeError, ValueError, TypeError):
            continue
        if (
            artifact_scan != scan_path
            or artifact.get("text_sha256") != answer_sha256
            or _sha256_file(text_path) != answer_sha256
        ):
            continue
        return True
    return False
