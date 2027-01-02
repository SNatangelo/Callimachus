# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Capture request lifecycle reconciliation against authoritative task state."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from core.app.browser_capture.store import _delete_active_handoff_for_request
from core.app.browser_capture.validation import BrowserCaptureError


def _service_module():
    """Resolve the service module at call time so patched names stay effective."""
    from core.app.browser_capture import service
    return service


def _reconcile_request_lifecycle(service, request_id: str) -> None:
    """Mirror only exact, read-only RunRepository task outcomes locally."""
    try:
        request = service._request(request_id)
    except BrowserCaptureError:
        return
    if request.get("mode") not in {"task", "identity"}:
        return
    try:
        task, view = service._read_authoritative_task(request)
    except Exception:
        # No read means no proof of application. Leave the durable queue intact.
        return

    with service.store.connect() as connection:
        captures = connection.execute(
            "SELECT * FROM captures WHERE request_id=? AND mode='task'",
            (request_id,),
        ).fetchall()
        decision = connection.execute(
            "SELECT * FROM identity_decisions WHERE request_id=?", (request_id,),
        ).fetchone()

    detail = "bound run task or generation is no longer current"
    if not service._task_matches_request(request, task):
        with service.store.connect() as connection:
            for capture in captures:
                if capture["status"] in {"awaiting_desktop_stage", "staged", "answered"}:
                    connection.execute(
                        "UPDATE captures SET status='rejected',last_error=?,updated_at=? WHERE capture_id=?",
                        (detail, _service_module().utc_now(), capture["capture_id"]),
                    )
            if decision is not None and decision["status"] in {"pending", "answered"}:
                connection.execute(
                    "UPDATE identity_decisions SET status='rejected',result_reason=?,updated_at=? WHERE decision_id=?",
                    (detail, _service_module().utc_now(), decision["decision_id"]),
                )
                connection.execute(
                    "UPDATE capture_requests SET status='decision_rejected',updated_at=? WHERE request_id=?",
                    (_service_module().utc_now(), request_id),
                )
            else:
                connection.execute(
                    "UPDATE capture_requests SET status='completed',updated_at=? WHERE request_id=?",
                    (_service_module().utc_now(), request_id),
                )
            _delete_active_handoff_for_request(connection, request_id)
        return

    task_status = getattr(task, "status", None)
    if request["mode"] == "task":
        if not captures:
            if task_status in {"answered", "applied"}:
                service._complete_request(request_id)
            return
        matched_capture = False
        retire_request = False
        with service.store.connect() as connection:
            for capture in captures:
                capture_value = dict(capture)
                current = capture["status"]
                if current not in {"awaiting_desktop_stage", "staged", "answered"}:
                    continue
                if task_status in {"answered", "applied"} and current == "awaiting_desktop_stage":
                    connection.execute(
                        "UPDATE captures SET status='rejected',last_error=?,updated_at=? WHERE capture_id=?",
                        ("the bound task was answered before this capture was staged", _service_module().utc_now(), capture["capture_id"]),
                    )
                    retire_request = True
                    continue
                if current in {"staged", "answered"}:
                    current_stage = service._current_capture_stage(request, capture_value)
                    exact_answer = (
                        current_stage is not None
                        and task_status in {"answered", "applied"}
                        and service._capture_matches_task_answer(request, current_stage, view)
                    )
                    if current_stage is None or (
                        task_status in {"answered", "applied"} and not exact_answer
                    ):
                        connection.execute(
                            "UPDATE captures SET status='rejected',last_error=?,updated_at=? WHERE capture_id=?",
                            (
                                "the authoritative task answer or current controller source does not match this browser capture",
                                _service_module().utc_now(), capture["capture_id"],
                            ),
                        )
                        retire_request = True
                        continue
                    if task_status not in {"answered", "applied"}:
                        if current == "answered":
                            connection.execute(
                                "UPDATE captures SET status='rejected',last_error=?,updated_at=? WHERE capture_id=?",
                                ("the bound Guided Fetch task no longer accepts this capture", _service_module().utc_now(), capture["capture_id"]),
                            )
                            retire_request = True
                        continue
                    matched_capture = True
                if task_status == "answered" and current == "staged":
                    connection.execute(
                        "UPDATE captures SET status='answered',updated_at=? WHERE capture_id=? AND status='staged'",
                        (_service_module().utc_now(), capture["capture_id"]),
                    )
                elif task_status == "applied":
                    connection.execute(
                        "UPDATE captures SET status='applied',last_error=NULL,updated_at=? WHERE capture_id=?",
                        (_service_module().utc_now(), capture["capture_id"]),
                    )
            if task_status == "answered" and matched_capture:
                connection.execute(
                    "UPDATE capture_requests SET status='answer_pending',updated_at=? WHERE request_id=?",
                    (_service_module().utc_now(), request_id),
                )
                _delete_active_handoff_for_request(connection, request_id)
            elif task_status == "applied" or retire_request:
                connection.execute(
                    "UPDATE capture_requests SET status='completed',updated_at=? WHERE request_id=?",
                    (_service_module().utc_now(), request_id),
                )
                _delete_active_handoff_for_request(connection, request_id)
        return

    if decision is None:
        if task_status in {"answered", "applied"}:
            service._complete_request(request_id)
        return

    if task_status not in {"answered", "applied"}:
        return
    answer = view.get("answer") if isinstance(view, dict) else None
    answer_meta = view.get("answer_meta") if isinstance(view, dict) else None
    matches_answer = bool(
        isinstance(answer, dict)
        and isinstance(answer_meta, dict)
        and answer_meta.get("accepted_for_processing") is True
        and answer.get("action") == decision["action"]
        and answer.get("target_sha256") == decision["target_sha256"]
        and answer.get("reason") == decision["reason"]
    )
    if not matches_answer:
        detail = "run task answer does not match the submitted browser decision"
        with service.store.connect() as connection:
            connection.execute(
                "UPDATE identity_decisions SET status='rejected',result_reason=?,updated_at=? WHERE decision_id=? AND status IN ('pending','answered')",
                (detail, _service_module().utc_now(), decision["decision_id"]),
            )
            connection.execute(
                "UPDATE capture_requests SET status='decision_rejected',updated_at=? WHERE request_id=?",
                (_service_module().utc_now(), request_id),
            )
            _delete_active_handoff_for_request(connection, request_id)
        return

    mirror_status = "applied" if task_status == "applied" else "answered"
    request_status = "decision_applied" if mirror_status == "applied" else "decision_answered"
    with service.store.connect() as connection:
        connection.execute(
            "UPDATE identity_decisions SET status=?,updated_at=? WHERE decision_id=? AND status IN ('pending','answered')",
            (mirror_status, _service_module().utc_now(), decision["decision_id"]),
        )
        connection.execute(
            "UPDATE capture_requests SET status=?,updated_at=? WHERE request_id=?",
            (request_status, _service_module().utc_now(), request_id),
        )
        _delete_active_handoff_for_request(connection, request_id)


def _reconcile_pending_lifecycles(
    service, run_dir: str | os.PathLike[str] | None = None, *, mode: str | None = None,
) -> None:
    query = (
        "SELECT request_id FROM capture_requests WHERE mode IN ('task','identity') "
        "AND status IN ('queued','decision_pending','answer_pending','decision_answered')"
    )
    params: list[Any] = []
    if run_dir is not None:
        query += " AND run_dir=?"
        params.append(str(Path(run_dir).expanduser().resolve()))
    if mode is not None:
        query += " AND mode=?"
        params.append(mode)
    with service.store.connect() as connection:
        request_ids = [row["request_id"] for row in connection.execute(query, params).fetchall()]
    for request_id in request_ids:
        service._reconcile_request_lifecycle(str(request_id))
