# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Native-messaging protocol dispatch, capabilities and extension/browser status."""
from __future__ import annotations

import sqlite3
import uuid
from datetime import timezone
from typing import Any

from core.app.browser_capture.store import CHUNK_BYTES, MAX_CAPTURE_BYTES, utc_now_precise
from core.app.browser_capture.task_source import _ACTIVE_NAVIGATION_URLS, _safe_navigation_fallback
from core.app.browser_capture.validation import (
    BrowserCaptureError,
    PROTOCOL_VERSION,
    _MESSAGE_FIELDS,
    _extension_set,
    _parse_time,
    _safe_url,
    _uuid,
)


def _service_module():
    """Resolve the service module at call time so patched names stay effective."""
    from core.app.browser_capture import service
    return service


def capabilities(service) -> dict[str, Any]:
    from core.app.library.catalog_metadata import _METADATA_ALLOWED, _AUTHOR_FIELDS

    return {
        "supported_extensions": sorted(_extension_set()),
        "max_capture_bytes": MAX_CAPTURE_BYTES,
        "chunk_bytes": CHUNK_BYTES,
        "native_message_bytes": 1024 * 1024,
        "catalog_fields": sorted(_METADATA_ALLOWED),
        "author_fields": sorted(_AUTHOR_FIELDS),
        "confirmed_page_doi": True,
    }


def extension_status(service, browser: str | None = None) -> dict[str, Any]:
    from core.app.browser_capture.install import (
        extension_installed,
        native_host_registered,
    )

    selected_browser = "chrome" if browser is None else browser
    if selected_browser != "chrome":
        raise BrowserCaptureError("only Google Chrome extension status is supported")

    last_seen = service.store.last_seen()
    parsed = _parse_time(last_seen)
    age = None if parsed is None else (_service_module().datetime.now(timezone.utc) - parsed).total_seconds()
    registered = native_host_registered(service.state_root)
    installed = extension_installed(selected_browser, state_root=service.state_root)
    guided_fetch = service._guided_fetch_status()
    if installed is not False and age is not None and 0 <= age <= 45:
        status = "connected"
    elif installed is False or not registered:
        status = "disconnected"
    elif installed is None:
        status = "unknown"
    else:
        status = "disconnected"
    return {
        "status": status,
        "browser": selected_browser,
        "host_registered": registered,
        "extension_installed": installed,
        "reason": (
            None if status == "connected" else
            "not_installed" if installed is False else
            "native_host_not_registered" if not registered else
            "not_connected" if status == "disconnected" else
            "extension_status_unknown" if installed is None else None
        ),
        "last_seen": last_seen,
        "supported_extensions": sorted(_extension_set()),
        "guided_fetch": guided_fetch,
    }


def open_in_browser(service, request_id: str, *, guided: bool = False) -> dict[str, Any]:
    request_id = _uuid(request_id, "request_id")
    service._reconcile_request_lifecycle(request_id)
    request = service._request(request_id)
    if request.get("status") not in {"queued", "decision_pending"}:
        raise BrowserCaptureError("capture request is already complete")
    # Exact signed links are kept only in this process memory after being
    # read from the live task. Durable request and extension views receive
    # the redacted URL or a stable publisher landing page.
    url = _ACTIVE_NAVIGATION_URLS.get(request_id)
    if url is None:
        url = _safe_navigation_fallback(request.get("open_url"))
    from core.app.browser_capture.install import open_browser_url

    if guided and (not url or not url.startswith(("https://", "http://"))):
        raise BrowserCaptureError("Guided Fetch request has no publisher URL")
    activation_token = str(uuid.uuid4())
    activated_at = utc_now_precise()
    safe_navigation_url = _safe_url(url)
    service.store.activate_request(
        request["request_id"], activation_token, activated_at,
        navigation_url=safe_navigation_url,
        record_guided_handoff=request.get("mode") in {"task", "identity"},
    )
    try:
        opened = open_browser_url(url, browser="chrome", guided=guided)
    except Exception:
        service.store.clear_guided_handoff(activation_token)
        service.store.clear_active_request(request["request_id"], activation_token)
        raise
    if not isinstance(opened, dict) or opened.get("opened") is not True:
        service.store.clear_guided_handoff(activation_token)
        service.store.clear_active_request(request["request_id"], activation_token)
        raise BrowserCaptureError("Google Chrome could not be opened")
    return {
        "request_id": request["request_id"], "opened": True,
        "activation_token": activation_token, "activated_at": activated_at,
    }


def open_task_source(service, request_id: str) -> dict[str, Any]:
    request = service._request(_uuid(request_id, "request_id"))
    if request.get("mode") not in {"task", "identity"}:
        raise BrowserCaptureError("request is not a Guided Fetch task")
    return service.open_in_browser(request["request_id"], guided=True)


def _dispatch(service, message: dict[str, Any]) -> dict[str, Any]:
    operation = message.get("type")
    if not isinstance(operation, str):
        raise BrowserCaptureError("message type is required")
    if operation in {"hello", "capabilities"}:
        service.store.mark_seen()
        return {"capabilities": service.capabilities(), "status": service.extension_status()["status"]}
    if operation == "pending":
        service.store.mark_seen()
        request_id = message.get("request_id")
        if request_id is None:
            service._reconcile_pending_lifecycles()
            with service.store.connect() as connection:
                rows = connection.execute(
                    "SELECT * FROM capture_requests WHERE status IN ('queued','decision_pending') "
                    "ORDER BY created_at,request_id"
                ).fetchall()
            return {
                "request": None,
                "captures": [],
                "requests": [service._request_view(dict(row)) for row in rows],
                "active_handoff": service._active_handoff_for(rows),
                "guided_handoffs": service._guided_handoffs_for(rows),
            }
        request_id = _uuid(request_id, "request_id")
        service._reconcile_request_lifecycle(request_id)
        request = service._request(request_id)
        with service.store.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM captures WHERE request_id=? ORDER BY created_at,rowid",
                (request["request_id"],),
            ).fetchall()
        request_view = service._request_view(request)
        if request["mode"] == "identity":
            request_view["identity_review"] = service._identity_request_evidence(request)
        return {
            "request": request_view,
            "includes_request_status": True,
            "captures": [
                {
                    **service._capture_view(dict(row)),
                    "metadata": service._load_capture_metadata(str(row["capture_id"])),
                }
                for row in rows
            ],
            "guided_handoffs": service._guided_handoffs_for(
                [request] if request.get("status") in {"queued", "decision_pending"} else [],
                prune=False,
            ),
        }
    if operation == "guided_sources":
        service.store.mark_seen()
        return service._guided_sources()
    if operation == "guided_session":
        service.store.mark_seen()
        return service._guided_session()
    if operation == "guided_session_ack":
        result = service._guided_session_ack(message)
        service.store.mark_seen()
        return result
    if operation == "guided_attach":
        service.store.mark_seen()
        return service._guided_attach(message)
    if operation == "begin":
        return service._begin(message)
    if operation == "chunk":
        return service._chunk(message)
    if operation == "commit":
        return service._commit(message)
    if operation == "status":
        return service._status(message)
    if operation == "task_confirm":
        return service._task_confirm(message)
    if operation == "library_inspect":
        return service._library_inspect(message)
    if operation == "library_review":
        return service._library_review(message)
    if operation == "library_lookup":
        from core.app.library import catalog

        return catalog.lookup_library_content(
            service.anchor_run, service._normalize_metadata(message.get("metadata")),
            environ=service.environ,
        )
    if operation == "library_save":
        return service._library_save(message)
    if operation == "identity_decision":
        return service._identity_decision(message)
    if operation == "library_bibliography_save":
        return service._library_bibliography_save(message)
    if operation == "download_import":
        return service._download_import(message)
    raise BrowserCaptureError("unsupported native message type")


def handle_message(service, message: Any) -> dict[str, Any]:
    """Validate one closed protocol message and return a framed-response body."""
    message_id = message.get("id") if isinstance(message, dict) else None
    try:
        if not isinstance(message, dict):
            raise BrowserCaptureError("message must be an object")
        operation = message.get("type")
        allowed = _MESSAGE_FIELDS.get(operation) if isinstance(operation, str) else None
        if allowed is None:
            raise BrowserCaptureError("unsupported native message type")
        if set(message) - allowed:
            raise BrowserCaptureError("message contains unsupported fields")
        if type(message.get("version")) is not int or message["version"] != PROTOCOL_VERSION:
            raise BrowserCaptureError("unsupported native messaging protocol version")
        if not isinstance(message_id, str) or not message_id or len(message_id) > 128:
            raise BrowserCaptureError("message id must be non-empty text no longer than 128 characters")
        if service.native_origin is not None and operation.startswith("library_"):
            from .library_writer import binding_environment, load_binding, require_standalone_profile, submit_protected

            binding = load_binding(service.store)
            service.environ.update(binding_environment(binding))
            if operation in {"library_save", "library_bibliography_save"}:
                if binding["mode"] == "protected":
                    return submit_protected(service.store, binding, service.native_origin, message)
                require_standalone_profile(service.runs_root)
        result = service._dispatch(message)
        return {"id": message_id, "ok": True, "result": result}
    except (BrowserCaptureError, OSError, sqlite3.Error, RuntimeError, ValueError, TypeError) as exc:
        detail = str(exc).strip() or type(exc).__name__
        return {
            "id": message_id,
            "ok": False,
            "error": detail[:1000],
        }
