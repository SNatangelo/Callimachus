# core/gui/reviews/parse_loading.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable task loading, status line and Resume readiness."""
from __future__ import annotations

from typing import Any


def make_load_task(QtCore, load_tasks):
    """Return the background loader QRunnable class for one dialog."""

    class LoadSignals(QtCore.QObject):
        finished = QtCore.Signal(int, object, object)

    class LoadTask(QtCore.QRunnable):
        def __init__(self, generation: int):
            super().__init__()
            self.generation = generation
            self.signals = LoadSignals()

        @QtCore.Slot()
        def run(self):
            try:
                tasks = load_tasks()
                if not isinstance(tasks, list):
                    raise ValueError("task loader must return a list")
                allowed_kinds = {
                    "citation_reference_review", "reference_claim_review",
                    "footnote_source_review", "reference_identity_review",
                }
                for task in tasks:
                    if (
                        not isinstance(task, dict)
                        or not isinstance(task.get("task_id"), str)
                        or task.get("review_kind") not in allowed_kinds
                        or task.get("db_status", task.get("status", "pending"))
                        not in {"pending", "answered"}
                    ):
                        raise ValueError("task loader returned an unsupported Parse review task")
                self.signals.finished.emit(self.generation, tasks, None)
            except Exception as exc:  # surfaced in the dialog for operator action
                self.signals.finished.emit(self.generation, None, str(exc))

    return LoadTask


def make_loading_controller(QtCore, labels, LoadTask):
    """Return the loading section controller class bound to one dialog's inputs."""

    class LoadingController:
        """Durable task loading, status line and Resume readiness.

        State stays on the window.
        """

        def __init__(self, window):
            self.window = window

        def _set_status(self, message: str, kind: str = "error"):
            window = self.window
            window.status.setText(message)
            window.status.setProperty("kind", kind)
            window.status.style().unpolish(window.status)
            window.status.style().polish(window.status)
            window._sync_status_visibility()

        def _sync_status_visibility(self):
            """Errors show everywhere; resume hints belong to the summary."""
            window = self.window
            if not hasattr(window, "footer_next_button"):
                return
            # The narrow task view has no footer content to keep room for.
            policy = window.status.sizePolicy()
            policy.setRetainSizeWhenHidden(
                window._summary_visible() or not window._compact_mode
            )
            window.status.setSizePolicy(policy)
            window.status.setVisible(
                window.status.property("kind") == "error" or window._summary_visible()
            )

        def _set_resume_ready(self, ready: bool, *, allow_incomplete: bool = False):
            window = self.window
            window.resume_button.setEnabled(ready or allow_incomplete)
            window.resume_button.setProperty("ready", ready)
            window.resume_button.style().unpolish(window.resume_button)
            window.resume_button.style().polish(window.resume_button)
            window._theme_ctl.refresh_resume_icon()

        def _update_review_status(self):
            window = self.window
            window._refresh_progress()
            pending = [
                task for task in window._tasks
                if window._task_status(task) == "pending"
            ]
            if not pending:
                window._set_status(labels["ready_to_resume"], "success")
                window._set_resume_ready(True)
                return
            missing = 0
            for task in pending:
                draft = window._drafts.get(str(task.get("task_id") or ""))
                if (
                    draft is None
                    or draft.get("target_sha256") != task.get("target_sha256")
                    or window._draft_payload(task, draft) is None
                ):
                    missing += 1
            if missing:
                window._set_status(labels["choices_pending"].format(count=missing), "info")
                window._set_resume_ready(False, allow_incomplete=True)
            else:
                window._set_status(labels["choices_ready"], "success")
                window._set_resume_ready(True)

        def _pulse_loading(self):
            window = self.window
            window._pulse_frame = (window._pulse_frame + 1) % 4
            if window.task_tabs.count():
                window.task_tabs.setTabText(0, labels["loading"] + " ·" * window._pulse_frame)

        def _clear_tabs(self):
            window = self.window
            while window.task_tabs.count():
                window.task_tabs.removeTab(0)

        def _load(self):
            window = self.window
            window._generation += 1
            generation = window._generation
            window._tasks = []
            window._current = None
            window.overview_message.setText(labels["loading"])
            window.overview_message.show()
            window._rebuild_overview()
            if window.width() < 760:
                window._compact_detail_open = False
                window._compact_transition_target = False
                if window._compact_animation is not None:
                    window._stop_compact_animation()
            window._apply_workspace_mode()
            window._set_status("", "info")
            window.retry_button.hide()
            window._set_resume_ready(False)
            window._clear_detail()
            window._clear_tabs()
            window.task_tabs.addTab(labels["loading"])
            window._pulse.start()
            worker = LoadTask(generation)
            worker.signals.finished.connect(window._loaded)
            # Keep the QRunnable alive until its completion signal is handled.
            window._worker = worker
            QtCore.QThreadPool.globalInstance().start(worker)

        def _loaded(self, generation: int, tasks: Any, error: Any):
            window = self.window
            if generation != window._generation or not window._open:
                return
            window._pulse.stop()
            window._worker = None
            window._clear_tabs()
            if error is not None:
                key = "refresh_error" if window._refresh_after_answer else "load_error"
                message = labels[key].format(reason=error)
                window._set_status(message)
                window.overview_message.setText(message)
                window.overview_message.show()
                window.retry_button.show()
                window._sync_wide_view()
                return
            window._refresh_after_answer = False
            window._tasks = list(tasks)
            current_targets = {
                str(task["task_id"]): task.get("target_sha256")
                for task in window._tasks if window._task_status(task) == "pending"
            }
            window._drafts = {
                task_id: draft for task_id, draft in window._drafts.items()
                if task_id in current_targets
                and current_targets[task_id] == draft["target_sha256"]
            }
            if not window._tasks:
                window.task_tabs.addTab(labels["empty"])
                window._clear_detail()
                window.overview_message.setText(labels["empty"])
                window._rebuild_overview()
                window._update_review_status()
                window._show_status_after_load()
                window._sync_wide_view()
                window._update_compact_navigation()
                return
            for index, task in enumerate(window._tasks):
                window._refresh_tab(window.task_tabs.addTab(""))
            next_index = next((
                index for index, task in enumerate(window._tasks)
                if task.get("task_id") == window._next_task_id
            ), None)
            if next_index is not None:
                window.task_tabs.setCurrentIndex(next_index)
            else:
                window.task_tabs.setCurrentIndex(next((
                    index for index, task in enumerate(window._tasks)
                    if window._task_status(task) == "pending"
                ), 0))
            window._next_task_id = None
            window._rebuild_overview()
            window._refresh_overview_cards()
            window._update_review_status()
            window._sync_wide_view()
            window._update_compact_navigation()
            window._show_status_after_load()

        def _show_status_after_load(self):
            window = self.window
            if window._status_after_load is not None:
                message, kind = window._status_after_load
                window._status_after_load = None
                window._set_status(message, kind)

    return LoadingController
