# core/gui/guided/preflight_mutation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch source preflight and mutation (controller delegated to by the window)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from core.app.browser_capture.retention import DISCARDED_BY_USER, REPLACED_BY_USER
from core.app.guided_fetch import source_payload
from core.fetch.admission.identity_warnings import FOREIGN_IDENTIFIER
from .files import _source_file_stamp
from .identity_warning_confirm import with_accepted_warnings
from .recorded_reasons import shown_reason


def captured_source_payload(capture: dict[str, Any], path: str, tier: str) -> dict[str, Any]:
    """The source to stage for a browser capture, with the page DOI the user accepted there."""
    payload = source_payload(file_path=path, tier=tier, source_ref=capture.get("source_url"))
    metadata = capture.get("metadata")
    page_doi = capture.get("confirmed_page_doi")
    if page_doi:
        payload["accepted_identity_warnings"] = [FOREIGN_IDENTIFIER]
        if tier == "abstract":
            # The DOI only, so admission warns even when the text prints none.
            payload["source_metadata"] = {"doi": page_doi}
    if tier == "fulltext" and isinstance(metadata, dict) and metadata:
        payload["source_metadata"] = metadata
    return payload


# Not lru_cached: a per-window class parameter would pin each window in the cache.
def build_preflight_mutation_controller(QtCore, run_dir, PreflightWorker, SourceMutationWorker, ack_task_capture, pending_task_captures, request_guided_fulltext):
    class PreflightMutationController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def preflight_busy(self) -> bool:
            window = self._window
            return window._preflight_thread is not None or bool(window._preflight_pending)

        def queue_preflight(self, kind: str, path: str, tier: str, **context):
            window = self._window
            window._next_preflight_request_id += 1
            request = {
                "request_id": window._next_preflight_request_id,
                "kind": kind,
                "path": path,
                "tier": tier,
                "run_dir": run_dir,
                **context,
            }
            if window._preflight_thread is None:
                window._start_preflight_worker(request)
            else:
                window._preflight_pending[kind] = request
            window._update_ocr_button()
            window._update_proceed_button()
            return request["request_id"]

        def start_preflight_worker(self, request):
            window = self._window
            if window._preflight_thread is not None or window._preflight_close_when_finished:
                window._preflight_pending[request["kind"]] = request
                return
            thread = QtCore.QThread(window)
            worker = PreflightWorker(request)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            window._connect_gui_signal(worker.finished, window._preflight_worker_result)
            worker.finished.connect(thread.quit)
            thread.finished.connect(worker.deleteLater)
            window._connect_gui_signal(thread.finished, window._preflight_worker_stopped)
            window._preflight_active_request = request
            window._preflight_thread = thread
            window._preflight_worker = worker
            thread.start()

        def preflight_worker_result(self, request, result):
            window = self._window
            labels = self._labels
            active = window._preflight_active_request
            if (
                active is None
                or active.get("request_id") != request.get("request_id")
                or window._preflight_close_when_finished
            ):
                if request.get("kind") == "extension_capture":
                    capture = request.get("capture")
                    capture_id = capture.get("capture_id") if isinstance(capture, dict) else None
                    window._capture_ids_in_progress.discard(capture_id)
                return
            kind = request.get("kind")
            error = result.get("error")
            status = result.get("status")
            if kind == "extension_capture":
                capture = request.get("capture")
                capture_id = capture.get("capture_id") if isinstance(capture, dict) else None
                if error is not None:
                    if capture_id:
                        window._capture_ids_in_progress.discard(capture_id)
                        window._reject_browser_capture(capture_id, str(error))
                    return
                ref_id = request.get("ref_id")
                if not capture_id or not window._model.can_submit_source(ref_id):
                    if capture_id:
                        window._capture_ids_in_progress.discard(capture_id)
                        try:
                            ack_task_capture(
                                capture_id, "rejected",
                                reason="the Fetch action is no longer pending",
                                service=window._browser_capture_service,
                            )
                        except Exception:
                            pass
                    return
                try:
                    payload = captured_source_payload(capture, request["path"], request["tier"])
                    queued = window._queue_source_stage(
                        ref_id,
                        payload,
                        display_name=capture.get("file_name") or Path(request["path"]).name,
                        audit_path=request["path"],
                        preflight=status,
                        capture_id=capture_id,
                        expected_capture_sha256=capture.get("sha256"),
                        expected_task_id=capture.get("task_id"),
                        expected_task_generation=capture.get("task_generation"),
                    )
                    queue_error = None
                except Exception as exc:
                    queue_error = str(exc)
                    active_mutation = window._source_mutation_active_request
                    queued = (
                        active_mutation is not None
                        and active_mutation.get("capture_id") == capture_id
                    ) or any(
                        mutation.get("capture_id") == capture_id
                        for mutation in window._source_mutation_queue
                    )
                if not queued:
                    window._capture_ids_in_progress.discard(capture_id)
                    try:
                        ack_task_capture(
                            capture_id, "rejected",
                            reason=(
                                queue_error
                                or "another source mutation is already queued for this reference"
                            ),
                            service=window._browser_capture_service,
                        )
                    except Exception:
                        pass
                elif queue_error is not None:
                    window.statusBar().showMessage(
                        labels.get(
                            "guided_fetch_stage_refresh_failed",
                            "Source stage is queued, but Guided fetch could not refresh "
                            "the display: {error}",
                        ).format(error=queue_error),
                        15_000,
                    )
            elif kind == "local_source":
                if error is not None:
                    window._application_modal_warning(
                        labels["guided_fetch_upload_source_error_title"],
                        shown_reason(error, labels),
                    )
                    return
                try:
                    window._stage_local_source_after_preflight(request, status)
                except Exception as exc:
                    window._application_modal_warning(
                        labels["guided_fetch_upload_source_error_title"],
                        str(exc),
                    )

        def stage_local_source_after_preflight(self, request, status):
            window = self._window
            labels = self._labels
            ref_id = request.get("ref_id")
            if not isinstance(ref_id, str):
                raise ValueError(labels.get(
                    "guided_fetch_reference_unavailable",
                    "The selected source reference is unavailable.",
                ))
            if window._model.identity_review(ref_id) is not None:
                raise ValueError(
                    labels.get(
                        "guided_fetch_needs_identity_decision",
                        "This reference requires an identity decision, not a new source.",
                    )
                )
            if window._source_mutation_for_ref(ref_id) is not None:
                raise ValueError(labels.get(
                    "guided_fetch_source_already_saving",
                    "A source for this reference is already being saved.",
                ))
            replace_existing = request.get("replace_existing") is True
            task_id = None
            task_generation = None
            if not window._model.can_submit_source(ref_id):
                can_request = (
                    window._model.can_request_fulltext(
                        ref_id, replace_existing=True,
                        allow_flagged_no_text=True,
                    )
                    if replace_existing
                    else window._model.can_request_fulltext(
                        ref_id, allow_flagged_no_text=True,
                    )
                )
                if not can_request:
                    raise ValueError(
                        labels.get(
                            "guided_fetch_no_pending_action",
                            "This reference no longer has a pending Fetch action.",
                        )
                    )
                if replace_existing:
                    created_task_id = request_guided_fulltext(
                        window._run_dir, ref_id, replace_existing=True,
                    )
                elif window._model.flagged_no_text_request_available(ref_id):
                    created_task_id = request_guided_fulltext(
                        window._run_dir, ref_id, allow_flagged_no_text=True,
                    )
                else:
                    created_task_id = request_guided_fulltext(window._run_dir, ref_id)
                window._refresh_inventory_preserving_navigation(
                    window._inventory_loader(window._run_dir)
                )
                task_id, task_generation = window._pending_fetch_task_binding(ref_id)
                if task_id != created_task_id:
                    raise ValueError(
                        labels.get(
                            "guided_fetch_action_not_matched",
                            "The newly created Fetch action could not be matched to this "
                            "reference.",
                        )
                    )
            else:
                task_id, task_generation = window._pending_fetch_task_binding(ref_id)
            payload = source_payload(
                file_path=request["path"],
                tier=request["tier"],
            )
            if not window._queue_source_stage(
                ref_id,
                payload,
                display_name=Path(request["path"]).name,
                audit_path=request["path"],
                preflight=status,
                expected_task_id=task_id,
                expected_task_generation=task_generation,
            ):
                raise ValueError(labels.get(
                    "guided_fetch_source_already_saving",
                    "A source for this reference is already being saved.",
                ))

        def pending_fetch_task_binding(self, ref_id: str) -> tuple[str, int]:
            window = self._window
            labels = self._labels
            fetch = window._model.entry(ref_id).get("fetch")
            fetch = fetch if isinstance(fetch, dict) else {}
            pending = [
                task for task in fetch.get("pending_tasks") or []
                if isinstance(task, dict)
                and task.get("task_kind") in {"fetch", "browser_challenge"}
            ]
            if len(pending) != 1:
                raise ValueError(
                    labels.get(
                        "guided_fetch_pending_action_not_unique",
                        "This reference does not have exactly one pending Fetch action.",
                    )
                )
            task_id = pending[0].get("task_id")
            task_generation = pending[0].get("task_generation")
            if (
                not isinstance(task_id, str) or not task_id
                or isinstance(task_generation, bool)
                or not isinstance(task_generation, int)
                or task_generation < 0
            ):
                raise ValueError(
                    labels.get(
                        "guided_fetch_pending_action_incomplete",
                        "The pending Fetch action is missing its task generation.",
                    )
                )
            return task_id, task_generation

        def preflight_worker_stopped(self):
            window = self._window
            window._join_worker_thread(window._preflight_thread)
            request = window._preflight_active_request
            if request is None:
                return
            window._preflight_active_request = None
            window._preflight_thread = None
            window._preflight_worker = None
            if window._preflight_close_when_finished:
                for pending_request in (request, *window._preflight_pending.values()):
                    if pending_request.get("kind") != "extension_capture":
                        continue
                    capture = pending_request.get("capture")
                    capture_id = capture.get("capture_id") if isinstance(capture, dict) else None
                    window._capture_ids_in_progress.discard(capture_id)
                window._preflight_pending.clear()
                window._preflight_close_when_finished = False
                window.close()
                return
            while window._preflight_pending:
                next_request = min(
                    window._preflight_pending.values(), key=lambda item: item["request_id"]
                )
                window._preflight_pending.pop(next_request["kind"], None)
                window._start_preflight_worker(next_request)
                break
            window._selected()
            window._update_ocr_button()
            window._update_proceed_button()
            window._start_pending_auto_ocr()
            window._schedule_pending_proceed_resume()

        def source_stage_busy(self) -> bool:
            """Whether a confirmed stage or discard mutation is active or queued."""
            window = self._window
            return bool(
                window._source_mutation_thread is not None
                or window._source_mutation_active_request is not None
                or window._source_mutation_queue
            )

        def source_mutation_for_ref(self, ref_id: str | None):
            window = self._window
            if ref_id is None:
                return None
            active = window._source_mutation_active_request
            if active is not None and active.get("ref_id") == ref_id:
                return active
            return next(
                (
                    request for request in window._source_mutation_queue
                    if request.get("ref_id") == ref_id
                ),
                None,
            )

        def queue_source_stage(
            self,
            ref_id: str,
            payload: dict[str, Any],
            *,
            display_name: str,
            audit_path: str | None,
            preflight: str,
            capture_id: str | None = None,
            expected_capture_sha256: str | None = None,
            expected_task_id: str | None = None,
            expected_task_generation: int | None = None,
        ) -> bool:
            window = self._window
            if window._source_mutation_for_ref(ref_id) is not None:
                return False
            payload = with_accepted_warnings(window, self._labels, ref_id, payload)
            if window._source_mutation_for_ref(ref_id) is not None:
                return False
            window._next_source_mutation_id += 1
            request = {
                "request_id": window._next_source_mutation_id,
                "action": "stage",
                "ref_id": ref_id,
                "path": payload["file_path"],
                "tier": payload.get("source_tier", "fulltext"),
                "source_ref": payload.get("url"),
                "payload": dict(payload),
                "source_stamp": _source_file_stamp(payload["file_path"]),
                "capture_id": capture_id,
                "expected_capture_sha256": expected_capture_sha256,
                "expected_task_id": expected_task_id,
                "expected_task_generation": expected_task_generation,
                "display_name": display_name,
                "audit_path": audit_path,
                "preflight": preflight,
            }
            window._source_mutation_queue.append(request)
            window._start_next_source_mutation()
            window._refresh_source_mutation_ui()
            return True

        def queue_source_discard(self, ref_id: str, *, source_path: str | None):
            window = self._window
            if window._source_mutation_for_ref(ref_id) is not None:
                return False
            window._next_source_mutation_id += 1
            window._source_mutation_queue.append({
                "request_id": window._next_source_mutation_id,
                "action": "discard",
                "ref_id": ref_id,
                "path": source_path,
                "tier": None,
                "source_ref": None,
                "payload": None,
                "display_name": None,
                "audit_path": source_path,
                "preflight": None,
            })
            window._start_next_source_mutation()
            window._refresh_source_mutation_ui()
            return True

        def start_next_source_mutation(self):
            window = self._window
            if (
                window._source_mutation_thread is not None
                or window._source_mutation_active_request is not None
                or not window._source_mutation_queue
            ):
                return
            request = window._source_mutation_queue.pop(0)
            thread = QtCore.QThread(window)
            worker = SourceMutationWorker(
                request, window._submit_source, window._discard_source, window._withdraw_answer,
                window._refresh_library_sources, window._inventory_loader,
            )
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.finished.connect(thread.quit)
            window._connect_gui_signal(thread.finished, window._source_mutation_thread_finished)
            thread.finished.connect(worker.deleteLater)
            window._source_mutation_active_request = request
            window._source_mutation_thread = thread
            window._source_mutation_worker = worker
            thread.start()

        def source_mutation_worker_finished(self, outcome):
            window = self._window
            labels = self._labels
            request = window._source_mutation_active_request
            if (
                request is None
                or not isinstance(outcome, dict)
                or outcome.get("request_id") != request.get("request_id")
            ):
                return
            error = outcome.get("error")
            if request["action"] == "library_refresh":
                window._library_inventory_refresh_pending = error is not None
                if outcome.get("inventory") is not None:
                    window._refresh_inventory_preserving_navigation(outcome["inventory"])
                if error is not None:
                    window.statusBar().showMessage(labels.get(
                        "guided_fetch_library_refresh_error",
                        "Library source refresh: {error}",
                    ).format(error=error), 15_000)
                elif outcome.get("inventory") is not None:
                    window.statusBar().showMessage(labels["guided_fetch_source_received"], 10_000)
                return
            if request["action"] == "withdraw":
                window._answer_withdrawal_controller.withdrawal_finished(outcome)
                return
            if error is not None:
                capture_id = request.get("capture_id")
                if capture_id:
                    window._reject_browser_capture(capture_id, str(error))
                    window._capture_ids_in_progress.discard(capture_id)
                else:
                    title = (
                        labels.get("guided_fetch_not_discarded_title", "Source not discarded")
                        if request["action"] == "discard"
                        else labels.get("guided_fetch_not_captured_title", "Source not captured")
                    )
                    message = shown_reason(error, labels)
                    window._application_modal_critical(title, message)
                    window.statusBar().showMessage(message, 15_000)
                window._refresh_source_mutation_ui()
                return
            if request["action"] == "stage":
                capture_id = request.get("capture_id")
                if capture_id:
                    window._retire_browser_captures(
                        request["ref_id"],
                        REPLACED_BY_USER,
                        keep_capture_id=capture_id,
                    )
                    window._browser_capture_ids_by_ref[request["ref_id"]] = capture_id
                    try:
                        ack_task_capture(
                            capture_id, "staged", service=window._browser_capture_service
                        )
                    except Exception as exc:
                        window._application_modal_critical(
                            labels.get(
                                "guided_fetch_capture_unconfirmed_title",
                                "Browser capture acknowledgement failed",
                            ), str(exc)
                        )
                        window._capture_ids_in_progress.discard(capture_id)
                        window._refresh_source_mutation_ui()
                        return
                    window._capture_ids_in_progress.discard(capture_id)
                window._source_origin_by_ref[request["ref_id"]] = (
                    "browser" if capture_id else "upload"
                )
                window._mark_queued(
                    request["ref_id"],
                    request["display_name"],
                    audit_path=request.get("audit_path"),
                    source_tier=request["tier"],
                    ocr_pending=request.get("preflight") == "ocr_pending",
                    preserve_navigation=True,
                )
                window.statusBar().showMessage(
                    f"{labels['guided_fetch_source_received']} · {request['display_name']}", 10_000
                )
                if (
                    request.get("preflight") == "ocr_pending"
                    and window._run_ocr is not None
                ):
                    window._queue_auto_ocr([{
                        "ref_id": request["ref_id"], "scan_id": None,
                    }])
            else:
                window._finish_source_discard(request)
            window._refresh_source_mutation_ui()

        def retire_browser_captures(self, ref_id, reason, *, keep_capture_id=None):
            """Retire superseded source receipts, including drafts reopened from disk."""
            window = self._window
            labels = self._labels
            capture_ids = set()
            previous = window._browser_capture_ids_by_ref.get(ref_id)
            if previous and previous != keep_capture_id:
                capture_ids.add(previous)
            errors = []
            try:
                capture_ids.update(
                    capture["capture_id"]
                    for capture in pending_task_captures(
                        window._run_dir, service=window._browser_capture_service
                    )
                    if capture.get("ref_id") == ref_id
                    and capture.get("status") == "staged"
                    and capture.get("capture_id") != keep_capture_id
                )
            except Exception as exc:
                errors.append(str(exc))
            for capture_id in capture_ids:
                try:
                    ack_task_capture(
                        capture_id, "rejected", reason=reason,
                        service=window._browser_capture_service,
                    )
                except Exception as exc:
                    errors.append(str(exc))
                else:
                    if window._browser_capture_ids_by_ref.get(ref_id) == capture_id:
                        window._browser_capture_ids_by_ref.pop(ref_id, None)
            if errors:
                window._application_modal_warning(
                    labels.get(
                        "guided_fetch_receipt_unconfirmed_title",
                        "Browser receipt acknowledgement failed",
                    ), "\n".join(errors)
                )

        def finish_source_discard(self, request):
            window = self._window
            labels = self._labels
            ref_id = request["ref_id"]
            window._retire_browser_captures(ref_id, DISCARDED_BY_USER)
            window._queued_sources.pop(ref_id, None)
            window._source_origin_by_ref.pop(ref_id, None)
            window._staged_source_tiers.pop(ref_id, None)
            window._staged_source_records.pop(ref_id, None)
            window._inventory_staged_source_refs.discard(ref_id)
            window._staged_ocr_refs.discard(ref_id)
            window._ocr_row_status.pop(ref_id, None)
            window.statusBar().showMessage(
                labels.get(
                    "guided_fetch_discarded_status",
                    "Provided source discarded; it is no longer queued.",
                ),
                10_000,
            )
            window._application_modal_information(
                labels.get("guided_fetch_discarded_title", "Source discarded"),
                labels.get(
                    "guided_fetch_discarded_text",
                    "The artifact is no longer queued. Its captured audit file was not "
                    "deleted.",
                ),
            )

        def source_mutation_thread_finished(self):
            window = self._window
            window._join_worker_thread(window._source_mutation_thread)
            worker = window._source_mutation_worker
            outcome = worker.outcome if worker is not None else None
            request = window._source_mutation_active_request
            if (
                request is not None
                and (
                    not isinstance(outcome, dict)
                    or outcome.get("request_id") != request.get("request_id")
                )
            ):
                outcome = {
                    "request_id": request.get("request_id"),
                    "error": "RuntimeError: source mutation worker returned no result",
                }
            if (
                window._pending_proceed_after_library_refresh
                and request is not None
                and request.get("action") == "library_refresh"
                and isinstance(outcome, dict)
                and outcome.get("inventory") is None
            ):
                try:
                    outcome["inventory"] = window._inventory_loader(window._run_dir)
                except Exception as exc:
                    previous_error = outcome.get("error") or ""
                    outcome["error"] = (
                        f"{previous_error} Inventory refresh: {exc}".strip()
                    )
                    window._pending_proceed_after_library_refresh = False
            window._source_mutation_worker_finished(outcome)
            window._source_mutation_thread = None
            window._source_mutation_worker = None
            window._source_mutation_active_request = None
            if window._source_mutation_queue:
                window._start_next_source_mutation()
            window._refresh_source_mutation_ui()
            if not window._source_stage_busy():
                if window._source_mutation_close_when_finished:
                    window._source_mutation_close_when_finished = False
                    window.close()
                else:
                    window._start_pending_auto_ocr()
                    window._schedule_pending_proceed_resume()

        def refresh_source_mutation_ui(self):
            window = self._window
            window._render_rows(select_ref_id=window._current_ref_id)
            if window._current_ref_id is not None:
                window._selected()
            window._update_ocr_button()
            window._update_proceed_button()

    return PreflightMutationController
