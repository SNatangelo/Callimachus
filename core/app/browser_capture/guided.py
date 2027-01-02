# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch handoffs, session leases and source attachment."""
from __future__ import annotations

import sqlite3
from datetime import timezone
from typing import Any

from core.app.browser_capture.install import allowed_extension_origins
from core.app.browser_capture.store import GUIDED_EXTENSION_LINK_SECONDS, utc_now_precise
from core.app.browser_capture.validation import (
    BrowserCaptureError,
    _UUID,
    _parse_time,
    _safe_url,
    _text,
    _uuid,
)


def _service_module():
    """Resolve the service module at call time so patched names stay effective."""
    from core.app.browser_capture import service
    return service


def _active_handoff_for(service, pending_rows: Any) -> dict[str, str] | None:
    handoff = service.store.active_request()
    if handoff is None or not any(
        row["request_id"] == handoff["active_request_id"] for row in pending_rows
    ):
        return None
    return handoff


def _guided_handoffs_for(service, pending_rows: Any, *, prune: bool = True) -> list[dict[str, Any]]:
    live_ids = {
        str(row["request_id"])
        for row in pending_rows
        if row["mode"] in {"task", "identity"}
        and row["status"] in {"queued", "decision_pending"}
    }
    result = []
    for receipt in service.store.guided_handoffs():
        if receipt["active_request_id"] not in live_ids:
            if prune:
                service.store.clear_guided_handoff(receipt["activation_token"])
            continue
        view = dict(receipt)
        navigation_url = view.get("navigation_url")
        if navigation_url is not None:
            try:
                view["navigation_url"] = _safe_url(navigation_url)
            except BrowserCaptureError:
                view.pop("navigation_url", None)
        if view.get("navigation_url") is None:
            view.pop("navigation_url", None)
        result.append(view)
    return result


def _guided_session_lease(service, session_id: str | None = None):
    lease = service.store.active_guided_session()
    if lease is None or (session_id is not None and lease["session_id"] != session_id):
        return None
    from core.infra.db.repository import RunRepository

    try:
        repo = RunRepository.open_readonly(lease["run_dir"])
        try:
            run = repo.get_run()
            active_run_session = repo.get_active_session()
            if (
                run.phase != "fetch"
                or run.status != "paused"
                or active_run_session is not None
            ):
                return None
        finally:
            repo.close()
    except Exception:
        return None
    return lease


def _guided_session_state(service, session_id: str | None = None):
    lease = service._guided_session_lease(session_id)
    if lease is None:
        return None
    from core.app.guided_fetch import build_source_inventory
    from core.gui.guided_fetch_viewmodel import GuidedFetchViewModel

    try:
        inventory = build_source_inventory(
            lease["run_dir"], include_fetch_attempts=False,
        )
    except Exception:
        return None
    current_lease = service._guided_session_lease(session_id)
    if (
        current_lease is None
        or current_lease["session_id"] != lease["session_id"]
        or current_lease["run_dir"] != lease["run_dir"]
    ):
        return None
    lease = current_lease
    try:
        model = GuidedFetchViewModel(inventory, env={})
    except (TypeError, ValueError):
        return None
    return lease, inventory, model


def _guided_fetch_status(service) -> dict[str, Any] | None:
    lease = service._guided_session_lease()
    if lease is None:
        return None
    receipts = service.store.guided_extension_links()
    now = _service_module().datetime.now(timezone.utc)
    linked = any(
        receipt["native_origin"] in allowed_extension_origins()
        and receipt["session_id"] == lease["session_id"]
        and receipt["run_dir"] == lease["run_dir"]
        and (observed := _parse_time(receipt["observed_at"])) is not None
        and 0 <= (now - observed).total_seconds() <= GUIDED_EXTENSION_LINK_SECONDS
        for receipt in receipts
    )
    return {
        "session_id": lease["session_id"],
        "run_dir": lease["run_dir"],
        "linked": linked,
    }


def _guided_session_ack(service, message: dict[str, Any]) -> dict[str, Any]:
    if service.native_origin not in allowed_extension_origins():
        raise BrowserCaptureError("native messaging caller origin is not allowed")
    if service._guided_extension_link_owner is None:
        raise BrowserCaptureError("native messaging connection is unavailable")
    session_id = _uuid(message.get("session_id"), "session_id")
    lease = service._guided_session_lease(session_id)
    if lease is None:
        raise BrowserCaptureError("Guided Fetch session is no longer active and paused")
    service.store.record_guided_extension_link(
        session_id=lease["session_id"],
        run_dir=lease["run_dir"],
        observed_at=utc_now_precise(),
        native_origin=service.native_origin,
        owner_token=service._guided_extension_link_owner,
    )
    return {
        "session_id": lease["session_id"],
        "linked": True,
    }


def close_guided_extension_link(service) -> bool:
    owner_token = service._guided_extension_link_owner
    if owner_token is None:
        return False
    try:
        return service.store.clear_guided_extension_link_for_owner(owner_token)
    except (OSError, RuntimeError, sqlite3.Error, ValueError):
        return False


def _guided_source_view(
    inventory: dict[str, Any], model: Any, entry: dict[str, Any],
    staged_ref_ids: set[str] | None = None,
) -> dict[str, Any]:
    ref_id = entry["ref_id"]
    parsed = entry.get("parsed") if isinstance(entry.get("parsed"), dict) else {}
    row = model.row(ref_id)
    tier = row.status if row.status in {"fulltext", "abstract"} else "none"
    if staged_ref_ids is None:
        staged_ref_ids = {
            item.get("ref_id")
            for item in inventory.get("staged_sources", [])
            if isinstance(item, dict) and isinstance(item.get("ref_id"), str)
        }
    requires_replacement = (
        tier in {"fulltext", "abstract"} or ref_id in staged_ref_ids
    )
    try:
        identity_review = model.identity_review(ref_id)
        can_submit = model.can_submit_source(ref_id)
        can_request = model.can_request_fulltext(
            ref_id, replace_existing=requires_replacement,
            allow_flagged_no_text=True,
        )
    except (TypeError, ValueError):
        identity_review = {"invalid": True}
        can_submit = False
        can_request = False
    can_select = identity_review is None and (can_submit or can_request)

    raw_authors = parsed.get("authors")
    authors: list[str] = []
    if isinstance(raw_authors, list):
        for author in raw_authors:
            if isinstance(author, str) and author.strip():
                authors.append(author.strip())
            elif isinstance(author, dict):
                name = author.get("name")
                if not isinstance(name, str) or not name.strip():
                    name = " ".join(
                        str(author.get(field) or "").strip()
                        for field in ("given", "family")
                        if author.get(field)
                    )
                if isinstance(name, str) and name.strip():
                    authors.append(name.strip())
    title = parsed.get("title") or row.title
    resolved = entry.get("resolve") if isinstance(entry.get("resolve"), dict) else {}
    resolved_identifier = resolved.get("resolved_identifier")
    resolved_identifier = resolved_identifier if isinstance(resolved_identifier, dict) else {}
    resolved_doi = resolved.get("doi")
    if not resolved_doi and str(resolved_identifier.get("type") or "").casefold() == "doi":
        resolved_doi = resolved_identifier.get("value")
    doi = parsed.get("doi") or resolved_doi
    year = parsed.get("year")
    return {
        "ref_id": ref_id,
        "title": title if isinstance(title, str) and title.strip() else None,
        "authors": authors,
        "year": year if type(year) is int else None,
        "doi": doi if isinstance(doi, str) and doi.strip() else None,
        "tier": tier,
        "can_select": bool(can_select),
        "requires_replacement": bool(requires_replacement),
    }


def _guided_sources(service) -> dict[str, Any]:
    state = service._guided_session_state()
    if state is None:
        return {"session_id": None, "sources": []}
    lease, inventory, model = state
    staged_ref_ids = {
        item.get("ref_id")
        for item in inventory.get("staged_sources", [])
        if isinstance(item, dict) and isinstance(item.get("ref_id"), str)
    }
    sources = []
    for entry in inventory.get("references", []):
        if not isinstance(entry, dict) or not isinstance(entry.get("ref_id"), str):
            continue
        try:
            sources.append(service._guided_source_view(
                inventory, model, entry, staged_ref_ids,
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return {"session_id": lease["session_id"], "sources": sources}


def _guided_session(service) -> dict[str, Any]:
    """Name the current session without its sources, whose list can be very large."""
    lease = service._guided_session_lease()
    return {"session_id": None if lease is None else lease["session_id"]}


def _guided_attach(service, message: dict[str, Any]) -> dict[str, Any]:
    session_id = _uuid(message.get("session_id"), "session_id")
    ref_id = _text(message.get("ref_id"), "ref_id", limit=512, allow_empty=False).strip()
    if not ref_id:
        raise BrowserCaptureError("ref_id must be non-empty")
    replace_existing = message.get("replace_existing")
    if type(replace_existing) is not bool:
        raise BrowserCaptureError("replace_existing must be a boolean")
    state = service._guided_session_state(session_id)
    if state is None:
        raise BrowserCaptureError("Guided Fetch session is no longer active and paused")
    lease, inventory, model = state
    staged_ref_ids = {
        item.get("ref_id")
        for item in inventory.get("staged_sources", [])
        if isinstance(item, dict) and isinstance(item.get("ref_id"), str)
    }
    try:
        entry = model.entry(ref_id)
        source = service._guided_source_view(
            inventory, model, entry, staged_ref_ids,
        )
    except (KeyError, TypeError, ValueError):
        raise BrowserCaptureError("reference is not part of the active Guided Fetch session") from None
    if replace_existing != source["requires_replacement"]:
        raise BrowserCaptureError("source replacement intent is required for this selection")
    if not source["can_select"]:
        raise BrowserCaptureError("this reference has no eligible Guided Fetch source action")

    fetch = entry.get("fetch") if isinstance(entry.get("fetch"), dict) else {}
    pending_task_ids = {
        task.get("task_id")
        for task in fetch.get("pending_tasks", [])
        if isinstance(task, dict)
        and task.get("task_kind") in {"fetch", "browser_challenge"}
        and isinstance(task.get("task_id"), str)
    }
    if model.can_submit_source(ref_id):
        if model.identity_review(ref_id) is not None:
            raise BrowserCaptureError("identity review must be completed before attaching a source")
        if len(pending_task_ids) != 1:
            raise BrowserCaptureError("source selection does not match one pending Fetch task")
        task_id = None
    else:
        from core.app.commands.tasks import request_guided_fulltext

        task_id = request_guided_fulltext(
            lease["run_dir"], ref_id, replace_existing=replace_existing,
            **(
                {"allow_flagged_no_text": True}
                if model.flagged_no_text_request_available(ref_id)
                else {}
            ),
        )
    request = _service_module().queue_task_capture(lease["run_dir"], ref_id, service=service)
    if (
        not isinstance(request, dict)
        or request.get("status") != "queued"
        or request.get("mode") != "task"
        or request.get("ref_id") != ref_id
        or not isinstance(request.get("request_id"), str)
        or not _UUID.fullmatch(request["request_id"])
        or (task_id is not None and request.get("task_id") != task_id)
        or (task_id is None and request.get("task_id") not in pending_task_ids)
    ):
        raise BrowserCaptureError("could not validate the queued Guided Fetch request")
    return {"request": request}
