# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed native-messaging protocol and desktop-side capture queue API."""
from __future__ import annotations

import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from core.app.browser_capture.install import EXTENSION_ID, allowed_extension_origins, NATIVE_HOST_NAME
from core.app.browser_capture.store import CaptureStore
from core.app.runtime_paths import (
    environment_file,
    process_environment_without_dotenv,
    resource_root,
    settings_template_file,
    user_data_root,
)
from core.app.settings.config import _dotenv_values, gui_engine_defaults
from datetime import datetime  # noqa: F401  (patched through this module)
from core.app.browser_capture.store import utc_now  # noqa: F401  (patched through this module)
from core.app.browser_capture import (
    decisions as _decisions_ops,
    guided as _guided_ops,
    library_intake as _library_intake_ops,
    library_metadata as _library_metadata_ops,
    library_save as _library_save_ops,
    lifecycle as _lifecycle_ops,
    protocol as _protocol_ops,
    task_match as _task_match_ops,
    transfer as _transfer_ops,
)
from core.app.browser_capture.validation import (  # noqa: F401  (names patched or imported through this module)
    BrowserCaptureError,
    PROTOCOL_VERSION,
    _AUTHOR_KEYS,
    _HEX_256,
    _IDENTITY_FIELDS,
    _IMPORT_CHECKPOINT_PENDING,
    _MESSAGE_FIELDS,
    _SENSITIVE_QUERY_KEYS,
    _UUID,
    _extension_set,
    _metadata_payload,
    _parse_time,
    _safe_file,
    _safe_filename,
    _safe_metadata_url,
    _safe_url,
    _sha256_file,
    _text,
    _uuid,
)
from core.app.browser_capture.task_source import (  # noqa: F401  (names patched or imported through this module)
    _ACTIVE_NAVIGATION_URLS,
    _capture_navigation,
    _citation_from_run,
    _citation_open_url,
    _metadata_missing,
    _safe_navigation_fallback,
    _task_bibliography_snapshot,
    _validated_navigation_url,
    queue_identity_review,
    queue_library_capture,
    queue_task_capture,
)


class BrowserCaptureService:
    """Native host protocol plus the desktop's durable queue consumer methods."""

    def __init__(
        self,
        state_root: str | os.PathLike[str] | None = None,
        *,
        environ: dict[str, str] | None = None,
        native_origin: str | None = None,
    ) -> None:
        self.store = CaptureStore(state_root or user_data_root())
        self.state_root = self.store.root
        self.store.prepare()
        self.runs_root = self.state_root / "runs"
        self.environ = dict(environ) if environ is not None else self._application_environment()
        self.anchor_run = str(self.runs_root / ".desktop-cache-anchor")
        self.native_origin = native_origin
        self._guided_extension_link_owner = (
            uuid.uuid4().hex if native_origin in allowed_extension_origins() else None
        )

    @staticmethod
    def _application_environment() -> dict[str, str]:
        root = resource_root()
        values = _dotenv_values(environment_file(source_root=root))
        values.update(process_environment_without_dotenv())
        values.update(gui_engine_defaults(settings_template_file(source_root=root)))
        # Capture and Library writes need local storage and authority settings,
        # not model credentials from an interactive OS credential store.
        return {
            name: str(values.get(name) or "")
            for name in ("CITATION_VERIFIER_STATE_DIR", "CITATION_VERIFIER_INTEGRITY_SOCKET")
        }

    def capabilities(self) -> dict[str, Any]:
        return _protocol_ops.capabilities(self)

    def extension_status(self, browser: str | None = None) -> dict[str, Any]:
        return _protocol_ops.extension_status(self, browser)

    def open_in_browser(self, request_id: str, *, guided: bool = False) -> dict[str, Any]:
        return _protocol_ops.open_in_browser(self, request_id, guided=guided)

    def open_task_source(self, request_id: str) -> dict[str, Any]:
        return _protocol_ops.open_task_source(self, request_id)

    def _dispatch(self, message: dict[str, Any]) -> dict[str, Any]:
        return _protocol_ops._dispatch(self, message)

    def handle_message(self, message: Any) -> dict[str, Any]:
        return _protocol_ops.handle_message(self, message)

    def _active_handoff_for(self, pending_rows: Any) -> dict[str, str] | None:
        return _guided_ops._active_handoff_for(self, pending_rows)

    def _guided_handoffs_for(self, pending_rows: Any, *, prune: bool = True) -> list[dict[str, Any]]:
        return _guided_ops._guided_handoffs_for(self, pending_rows, prune=prune)

    def _guided_session_lease(self, session_id: str | None = None):
        return _guided_ops._guided_session_lease(self, session_id)

    def _guided_session_state(self, session_id: str | None = None):
        return _guided_ops._guided_session_state(self, session_id)

    def _guided_fetch_status(self) -> dict[str, Any] | None:
        return _guided_ops._guided_fetch_status(self)

    def _guided_session_ack(self, message: dict[str, Any]) -> dict[str, Any]:
        return _guided_ops._guided_session_ack(self, message)

    def close_guided_extension_link(self) -> bool:
        return _guided_ops.close_guided_extension_link(self)

    @staticmethod
    def _guided_source_view(
        inventory: dict[str, Any], model: Any, entry: dict[str, Any],
        staged_ref_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        return _guided_ops._guided_source_view(inventory, model, entry, staged_ref_ids)

    def _guided_sources(self) -> dict[str, Any]:
        return _guided_ops._guided_sources(self)

    def _guided_session(self) -> dict[str, Any]:
        return _guided_ops._guided_session(self)

    def _guided_attach(self, message: dict[str, Any]) -> dict[str, Any]:
        return _guided_ops._guided_attach(self, message)

    def _request(self, request_id: str) -> dict[str, Any]:
        return _task_match_ops._request(self, request_id)

    def _complete_request(self, request_id: str | None) -> None:
        return _task_match_ops._complete_request(self, request_id)

    def _request_view(self, row: dict[str, Any]) -> dict[str, Any]:
        return _task_match_ops._request_view(self, row)

    @staticmethod
    def _challenge_bibliography_ready(row: dict[str, Any], bibliography: dict[str, Any]) -> bool:
        return _task_match_ops._challenge_bibliography_ready(row, bibliography)

    def _read_authoritative_task(self, request: dict[str, Any]):
        return _task_match_ops._read_authoritative_task(self, request)

    @staticmethod
    def _task_matches_request(request: dict[str, Any], task: Any) -> bool:
        return _task_match_ops._task_matches_request(request, task)

    @staticmethod
    def _current_capture_stage(request: dict[str, Any], capture: dict[str, Any]) -> dict[str, Any] | None:
        return _task_match_ops._current_capture_stage(request, capture)

    @staticmethod
    def _capture_matches_task_answer(
        request: dict[str, Any], staged: dict[str, Any], view: Any,
    ) -> bool:
        return _task_match_ops._capture_matches_task_answer(request, staged, view)

    def _reconcile_request_lifecycle(self, request_id: str) -> None:
        return _lifecycle_ops._reconcile_request_lifecycle(self, request_id)

    def _reconcile_pending_lifecycles(
        self, run_dir: str | os.PathLike[str] | None = None, *, mode: str | None = None,
    ) -> None:
        return _lifecycle_ops._reconcile_pending_lifecycles(self, run_dir, mode=mode)

    def _begin(self, message: dict[str, Any]) -> dict[str, Any]:
        return _transfer_ops._begin(self, message)

    def _chunk(self, message: dict[str, Any]) -> dict[str, Any]:
        return _transfer_ops._chunk(self, message)

    def _commit(self, message: dict[str, Any]) -> dict[str, Any]:
        return _transfer_ops._commit(self, message)

    @staticmethod
    def _capture_view(row: dict[str, Any]) -> dict[str, Any]:
        return _transfer_ops._capture_view(row)

    def _status(self, message: dict[str, Any]) -> dict[str, Any]:
        return _transfer_ops._status(self, message)

    def _task_confirm(self, message: dict[str, Any]) -> dict[str, Any]:
        return _transfer_ops._task_confirm(self, message)

    def _identity_decision(self, message: dict[str, Any]) -> dict[str, Any]:
        return _decisions_ops._identity_decision(self, message)

    def _identity_request_evidence(self, request: dict[str, Any]) -> dict[str, Any]:
        return _decisions_ops._identity_request_evidence(self, request)

    def pending_task_captures(
        self, *, run_dir: str | os.PathLike[str] | None = None,
    ) -> list[dict[str, Any]]:
        return _decisions_ops.pending_task_captures(self, run_dir=run_dir)

    def ack_task_capture(
        self, capture_id: str, status: str, *, reason: str | None = None,
    ) -> dict[str, Any]:
        return _decisions_ops.ack_task_capture(self, capture_id, status, reason=reason)

    def pending_identity_decisions(
        self, *, run_dir: str | os.PathLike[str] | None = None,
    ) -> list[dict[str, Any]]:
        return _decisions_ops.pending_identity_decisions(self, run_dir=run_dir)

    def ack_identity_decision(
        self, decision_id: str, status: str, *, reason: str | None = None,
    ) -> dict[str, Any]:
        return _decisions_ops.ack_identity_decision(self, decision_id, status, reason=reason)

    def _importer(self, capture: dict[str, Any]):
        return _library_metadata_ops._importer(self, capture)

    def _capture_row(self, capture_id: str) -> dict[str, Any]:
        return _library_metadata_ops._capture_row(self, capture_id)

    def _ensure_library_inspection(
        self, capture: dict[str, Any], *, include_preview: bool = False,
    ) -> tuple[Any, dict[str, Any]]:
        return _library_metadata_ops._ensure_library_inspection(self, capture, include_preview=include_preview)

    def _library_finalization_pending(self, capture: dict[str, Any]) -> bool:
        return _library_metadata_ops._library_finalization_pending(self, capture)

    def _library_inspect(self, message: dict[str, Any]) -> dict[str, Any]:
        return _library_metadata_ops._library_inspect(self, message)

    @staticmethod
    def _metadata_suggestions(row: dict[str, Any], extracted: dict[str, Any], capture: dict[str, Any]) -> dict[str, Any]:
        return _library_metadata_ops._metadata_suggestions(row, extracted, capture)

    @staticmethod
    def _normalize_metadata(raw: Any) -> dict[str, Any]:
        return _library_metadata_ops._normalize_metadata(raw)

    def _save_capture_metadata(self, capture_id: str, metadata: dict[str, Any]) -> None:
        return _library_metadata_ops._save_capture_metadata(self, capture_id, metadata)

    def _load_capture_metadata(self, capture_id: str) -> dict[str, Any]:
        return _library_metadata_ops._load_capture_metadata(self, capture_id)

    def _save_request_bibliography(
        self, connection: sqlite3.Connection, request_id: str,
        metadata: dict[str, Any],
    ) -> None:
        return _library_metadata_ops._save_request_bibliography(self, connection, request_id, metadata)

    def _load_request_bibliography(self, request_id: str) -> dict[str, Any] | None:
        return _library_metadata_ops._load_request_bibliography(self, request_id)

    def _library_review(self, message: dict[str, Any], *, revalidate_after_rollback: bool = False) -> dict[str, Any]:
        return _library_save_ops._library_review(self, message, revalidate_after_rollback=revalidate_after_rollback)

    def _library_mutation(self, operation):
        return _library_save_ops._library_mutation(self, operation)

    def _library_save(self, message: dict[str, Any]) -> dict[str, Any]:
        return _library_save_ops._library_save(self, message)

    def _saved_library_outcome(self, capture: dict[str, Any]) -> dict[str, bool]:
        return _library_save_ops._saved_library_outcome(self, capture)

    def _recover_saved_library_receipt(self, capture: dict[str, Any], importer: Any) -> dict[str, Any] | None:
        return _library_save_ops._recover_saved_library_receipt(self, capture, importer)

    def _library_bibliography_save(self, message: dict[str, Any]) -> dict[str, Any]:
        return _library_intake_ops._library_bibliography_save(self, message)

    def _bibliography_submission(self, submission_id: str) -> dict[str, Any] | None:
        return _library_intake_ops._bibliography_submission(self, submission_id)

    def _download_import(self, message: dict[str, Any]) -> dict[str, Any]:
        return _library_intake_ops._download_import(self, message)


def extension_status(browser: str | None = None, *, service: BrowserCaptureService | None = None) -> dict[str, Any]:
    return (service or BrowserCaptureService()).extension_status(browser)


def install_extension(
    browser: str = "chrome", *, state_root: str | os.PathLike[str] | None = None,
    _repair_only: bool = False,
) -> dict[str, Any]:
    from core.app.browser_capture.install import install_extension as install

    return install(browser=browser, state_root=state_root, _repair_only=_repair_only)


def unregister_native_host(*, state_root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    from core.app.browser_capture.install import unregister_native_host as unregister

    return unregister(state_root=state_root)


def open_in_browser(request_id: str, *, service: BrowserCaptureService | None = None) -> dict[str, Any]:
    return (service or BrowserCaptureService()).open_in_browser(request_id)


def open_task_source(
    request_id: str, *, service: BrowserCaptureService | None = None,
) -> dict[str, Any]:
    return (service or BrowserCaptureService()).open_task_source(request_id)


def pending_task_captures(
    run_dir: str | os.PathLike[str] | None = None,
    *, service: BrowserCaptureService | None = None,
) -> list[dict[str, Any]]:
    return (service or BrowserCaptureService()).pending_task_captures(run_dir=run_dir)


def ack_task_capture(
    capture_id: str, status: str, *, reason: str | None = None,
    service: BrowserCaptureService | None = None,
) -> dict[str, Any]:
    return (service or BrowserCaptureService()).ack_task_capture(capture_id, status, reason=reason)


def pending_identity_decisions(
    run_dir: str | os.PathLike[str] | None = None,
    *, service: BrowserCaptureService | None = None,
) -> list[dict[str, Any]]:
    return (service or BrowserCaptureService()).pending_identity_decisions(run_dir=run_dir)


def ack_identity_decision(
    decision_id: str, status: str, *, reason: str | None = None,
    service: BrowserCaptureService | None = None,
) -> dict[str, Any]:
    return (service or BrowserCaptureService()).ack_identity_decision(decision_id, status, reason=reason)


__all__ = [
    "BrowserCaptureError", "BrowserCaptureService", "EXTENSION_ID", "NATIVE_HOST_NAME",
    "ack_identity_decision", "ack_task_capture", "extension_status", "install_extension",
    "open_in_browser", "open_task_source", "pending_identity_decisions",
    "pending_task_captures", "queue_identity_review", "queue_library_capture",
    "queue_task_capture", "unregister_native_host",
]
