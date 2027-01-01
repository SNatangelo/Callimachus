# core/gui/guided/ocr.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch OCR job handling (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from ..guided_fetch_viewmodel import GuidedFetchViewModel


@lru_cache(maxsize=None)
def build_ocr_controller(QtCore, OcrWorker):
    class OcrController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def ocr_jobs(self) -> list[dict[str, Any]]:
            window = self._window
            jobs = [
                {"ref_id": scan["ref_id"], "scan_id": scan["scan_id"]}
                for scan in window._model.ocr_queue()
                if scan["ref_id"] not in window._staged_ocr_refs
                and scan["ref_id"] not in window._queued_sources
                and window._ocr_row_status.get(scan["ref_id"], {}).get("status") != "done"
            ]
            jobs.extend(
                {"ref_id": ref_id, "scan_id": None}
                for ref_id in sorted(window._staged_ocr_refs)
                if window._ocr_row_status.get(ref_id, {}).get("status") != "done"
            )
            return jobs

        def update_ocr_button(self):
            window = self._window
            labels = self._labels
            was_visible = not window.ocr_button.isHidden()
            previous_text = window.ocr_button.text()
            count = len(window._ocr_jobs())
            active = window._ocr_thread is not None
            window.ocr_button.setVisible(bool(count or active))
            window.ocr_button.setEnabled(bool(
                count and window._run_ocr is not None and not active
                and not window._preflight_busy()
                and not window._identity_operation_busy()
                and not window._source_stage_busy()
                and not window._proceed_preparing
            ))
            if active:
                completed = sum(
                    window._ocr_row_status.get(job["ref_id"], {}).get("status") in {"done", "failed"}
                    for job in window._ocr_active_jobs
                )
                window.ocr_button.setText(labels["ocr_button_active"].format(
                    done=completed, total=len(window._ocr_active_jobs)
                ))
            else:
                window.ocr_button.setText(
                    labels["ocr_button_count"].format(count=count) if count else labels["ocr_button"]
                )
            if getattr(window, "_atlas_embedded", False) and (
                was_visible != (not window.ocr_button.isHidden())
                or previous_text != window.ocr_button.text()
            ):
                QtCore.QTimer.singleShot(0, window, window._update_action_layouts)

        def start_ocr(self, jobs: list[dict[str, Any]] | None = None):
            window = self._window
            if (
                window._ocr_thread is not None
                or window._preflight_busy()
                or window._identity_operation_busy()
                or window._source_stage_busy()
                or window._proceed_preparing
                or window._run_ocr is None
            ):
                return
            jobs = list(jobs if jobs is not None else window._ocr_jobs())
            if not jobs:
                return
            window._ocr_active_jobs = jobs
            for job in jobs:
                window._ocr_row_status[job["ref_id"]] = {"status": "queued"}
            thread = QtCore.QThread(window)
            worker = OcrWorker(window._run_ocr, jobs)
            worker.moveToThread(thread)
            window._ocr_thread = thread
            window._ocr_worker = worker
            thread.started.connect(worker.run)
            window._connect_gui_signal(worker.progress, window._ocr_progress)
            window._connect_gui_signal(worker.finished, window._ocr_finished)
            window._connect_gui_signal(worker.failed, window._ocr_failed)
            worker.finished.connect(thread.quit)
            worker.failed.connect(thread.quit)
            thread.finished.connect(worker.deleteLater)
            window._connect_gui_signal(thread.finished, window._ocr_thread_finished)
            thread.start()
            window._render_rows(select_ref_id=window._current_ref_id)
            window._selected()
            window._update_proceed_button()

        def queue_auto_ocr(self, jobs: list[dict[str, Any]]):
            window = self._window
            for job in jobs:
                key = (job.get("ref_id"), job.get("scan_id"))
                if not any(
                    (pending.get("ref_id"), pending.get("scan_id")) == key
                    for pending in window._pending_auto_ocr_jobs
                ):
                    window._pending_auto_ocr_jobs.append(dict(job))
            window._start_pending_auto_ocr()

        def start_pending_auto_ocr(self):
            window = self._window
            if (
                not window._pending_auto_ocr_jobs
                or window._ocr_thread is not None
                or window._preflight_busy()
                or window._identity_operation_busy()
                or window._source_stage_busy()
                or window._proceed_preparing
                or window._run_ocr is None
            ):
                return
            pending_jobs = window._pending_auto_ocr_jobs
            window._pending_auto_ocr_jobs = []
            jobs = [
                job for job in pending_jobs
                if job.get("scan_id") is None
                and job.get("ref_id") in window._staged_ocr_refs
                and window._ocr_row_status.get(job.get("ref_id"), {}).get("status") != "done"
            ]
            if not jobs:
                return
            window._start_ocr(jobs)

        def ocr_progress(self, event: dict[str, Any]):
            window = self._window
            ref_id = event.get("ref_id") if isinstance(event, dict) else None
            if not isinstance(ref_id, str):
                return
            status = event.get("status")
            if status not in {"queued", "running", "done", "failed"}:
                return
            window._ocr_row_status[ref_id] = {
                "status": status,
                "reason": str(event.get("reason") or ""),
            }
            if window._on_ocr_event is not None:
                window._on_ocr_event(event)
            window._render_rows(select_ref_id=window._current_ref_id)
            if ref_id == window._current_ref_id:
                window._show_queued_status(ref_id)

        def ocr_finished(self, results: Any):
            window = self._window
            labels = self._labels
            if not isinstance(results, list):
                window._ocr_failed(labels.get(
                    "guided_fetch_ocr_invalid_result", "OCR returned an invalid result.",
                ))
                return
            reported = set()
            completed_refs = set()
            for result in results:
                if not isinstance(result, dict) or not isinstance(result.get("ref_id"), str):
                    continue
                reported.add(result["ref_id"])
                if result.get("status") == "done":
                    completed_refs.add(result["ref_id"])
                window._ocr_row_status[result["ref_id"]] = {
                    "status": result.get("status") if result.get("status") in {"done", "failed"} else "failed",
                    "reason": str(result.get("reason") or ""),
                }
                if result.get("status") == "done":
                    window._staged_ocr_refs.discard(result["ref_id"])
            for job in window._ocr_active_jobs:
                if job["ref_id"] not in reported:
                    window._ocr_row_status[job["ref_id"]] = {
                        "status": "failed",
                        "reason": labels.get(
                            "guided_fetch_ocr_no_result", "OCR returned no result for this PDF.",
                        ),
                    }
            done = sum(item.get("status") == "done" for item in results if isinstance(item, dict))
            failed = len(window._ocr_active_jobs) - done
            window.statusBar().showMessage(labels["ocr_finished_summary"].format(
                done=done, failed=failed
            ), 15_000)
            refresh_error = None
            if completed_refs:
                try:
                    window._model = GuidedFetchViewModel(
                        window._inventory_loader(window._run_dir), labels=labels,
                    )
                except Exception as exc:
                    refresh_error = str(exc)
            window._render_rows(select_ref_id=window._current_ref_id)
            if window._current_ref_id is not None:
                window._selected()
            if refresh_error is not None:
                window.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_ocr_refresh_failed",
                        "OCR completed, but Guided fetch could not refresh its preview: "
                        "{error}. Close and reopen Guided fetch.",
                    ).format(error=refresh_error),
                    15_000,
                )
            window._update_proceed_button()

        def ocr_failed(self, reason: str):
            window = self._window
            labels = self._labels
            for job in window._ocr_active_jobs:
                if window._ocr_row_status.get(job["ref_id"], {}).get("status") in {"queued", "running"}:
                    window._ocr_row_status[job["ref_id"]] = {"status": "failed", "reason": reason}
            window.statusBar().showMessage(labels["ocr_stopped_summary"].format(reason=reason), 15_000)
            window._render_rows(select_ref_id=window._current_ref_id)
            window._update_proceed_button()

        def ocr_thread_finished(self):
            window = self._window
            window._join_worker_thread(window._ocr_thread)
            window._ocr_thread = None
            window._ocr_worker = None
            window._ocr_active_jobs = []
            window._update_ocr_button()
            window._selected()
            window._update_proceed_button()
            window._start_pending_auto_ocr()
            window._schedule_pending_proceed_resume()

    return OcrController
