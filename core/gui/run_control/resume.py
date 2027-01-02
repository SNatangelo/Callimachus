"""Run stop escalation and resume for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from functools import lru_cache
from importlib import import_module
from typing import Any

from core.gui.analysis.commands import _command_spec


@lru_cache(maxsize=None)
def _runresumecontroller_class(QtCore, QtWidgets):
    class RunResumeController:
        def __init__(self, window, *, history_loader, latest_resume_loader, ocr_pending_count_loader, resume_callback, resume_command_builder, skip_manual_callback, stop_session_capture, text):
            self.window = window
            self.history_loader = history_loader
            self.latest_resume_loader = latest_resume_loader
            self.ocr_pending_count_loader = ocr_pending_count_loader
            self.resume_callback = resume_callback
            self.resume_command_builder = resume_command_builder
            self.skip_manual_callback = skip_manual_callback
            self.stop_session_capture = stop_session_capture
            self.text = text

        def _cancel_stop_escalation(self):
            window = self.window
            timer = window._stop_escalation_timer
            window._stop_escalation_timer = None
            if timer is not None:
                timer.stop()
                timer.deleteLater()

        def _schedule_stop_escalation(self, process):
            window = self.window
            desktop = import_module("core.gui.desktop")
            grace = (
                desktop._REPORT_STOP_ESCALATION_GRACE_MS if window._summary_in_progress()
                else desktop._STOP_ESCALATION_GRACE_MS
            )
            window._cancel_stop_escalation()
            timer = QtCore.QTimer(window)
            timer.setSingleShot(True)
            timer.setInterval(grace)
            timer.timeout.connect(
                lambda process=process, timer=timer: window._escalate_stop(
                    process, timer
                )
            )
            window._stop_escalation_timer = timer
            timer.start()

        def _request_process_stop(self) -> bool:
            window = self.window
            stop_session_capture = self.stop_session_capture
            if (
                window._process is None
                or window._console_controller.is_running
                or window._stopping
            ):
                return False
            process = window._process
            window._stopped_session_identity = None
            if stop_session_capture is not None and window._run_dir:
                try:
                    identity = stop_session_capture(window._run_dir, process.processId())
                    if identity is not None:
                        window._stopped_session_identity = (process, window._run_dir, identity)
                except Exception as exc:
                    # Failure to prove ownership must never authorize deletion.
                    window._console_controller.append_output(
                        f"[Stop] Could not capture the running session ({type(exc).__name__}).\n"
                    )
            window._stopping = True
            process.write(b"STOP\n")
            window._schedule_stop_escalation(process)
            window._update_run_controls()
            return True

        def _escalate_stop(self, process, timer):
            window = self.window
            if timer is not window._stop_escalation_timer:
                return
            window._stop_escalation_timer = None
            timer.deleteLater()
            if process is not window._process or not window._stopping:
                return
            if process.state() == QtCore.QProcess.ProcessState.NotRunning:
                return
            window._forced_stop_process = process
            process.kill()

        def _resume_environment(
            self, run_dir: str, environment: Mapping[str, str],
        ) -> dict[str, str]:
            window = self.window
            values = {
                **window._run_environment_by_dir.get(run_dir, {}),
                **environment,
            }
            backends_key = "CITATION_VERIFIER_VERIFY_BACKENDS"
            level_key = "CITATION_VERIFIER_VERIFY_JURY2_LEVEL"
            if backends_key not in values or level_key not in values:
                preview = window._selected_llm_preview(level=values.get(level_key))
                # A reopened window has no per-run launch settings. Restore
                # the saved Jury selection together so its model lists and
                # role selectors accompany the enabled backends.
                if backends_key not in values and preview.get("available"):
                    values = {**(preview.get("overlay") or {}), **values}
                if level_key not in values:
                    selected = preview.get("jury2_level")
                    if selected is None:
                        selected = window._selected_jury_level()
                    values[level_key] = str(selected)
            return values

        def _resume_after_manual_skip(self, run_dir: str | None):
            window = self.window
            resume_command_builder = self.resume_command_builder
            text = self.text
            if not run_dir:
                return
            try:
                command, _child_dir, environment = _command_spec(
                    resume_command_builder(run_dir)
                )
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError) as exc:
                window._set_error_state(True)
                window.phase_label.setText(text["skip_manual_failed"].format(reason=exc))
                window._show_phase_activity()
                return
            if command:
                window._start_process(
                    command,
                    environment=window._resume_environment(run_dir, environment),
                )

        def _resume_latest_or_stop(self):
            window = self.window
            latest_resume_loader = self.latest_resume_loader
            if window._console_controller.is_running or window._guided_window is not None:
                return
            if window._process is not None:
                window._request_process_stop()
                return
            row, _tooltip = window._latest_resume_state()
            if isinstance(row, Mapping) and row.get("latest_lookup_pending") and latest_resume_loader is not None:
                if "latest_resume" not in window._loading_kinds:
                    window._atlas_latest_resume_context = (window._run_dir, getattr(window, "_paper_path", ""))
                    window._queue_load("latest_resume", latest_resume_loader)
                    window._update_run_controls()
                return
            if not isinstance(row, Mapping):
                return
            run_dir = row.get("run_dir")
            if not isinstance(run_dir, str):
                return
            window._resume_run_row(row)

        def _resume_run_row(self, row: Mapping[str, Any]):
            window = self.window
            resume_callback = self.resume_callback
            resume_command_builder = self.resume_command_builder
            text = self.text
            if not window._ensure_library_store_ready(allow_recovered=False):
                return
            if (
                window._console_controller.is_running
                or window._guided_window is not None
                or window._new_analysis_reset_pending
            ):
                return
            if window._parse_review_host.is_kept:
                window._parse_review_host.bring_to_front()
                return
            run_dir = row.get("run_dir")
            if not isinstance(run_dir, str) or not run_dir:
                return
            if run_dir == window._pending_new_analysis_run_dir:
                window._start_analysis()
                return
            if window._run_takeover_controller.is_offered(row):
                window._run_takeover_controller.offer(row)
                return
            try:
                command, child_dir, environment = _command_spec(
                    resume_command_builder(run_dir)
                )
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError) as exc:
                QtWidgets.QMessageBox.warning(window, text["tab_history"], str(exc))
                return
            if not command:
                return
            target_dir = child_dir or run_dir
            environment = window._resume_environment(target_dir, environment)
            if resume_callback is not None:
                resume_callback(row)
            if environment:
                window._run_environment_by_dir[target_dir] = dict(environment)
            if target_dir != run_dir:
                # Keep the parent's durable source labels visible while the
                # new child database is being created by the subprocess.
                window.set_run_dir(run_dir)
            window._pending_child_source_dir = target_dir if target_dir != run_dir else None
            window.set_run_dir(target_dir)
            window.navigation.setCurrentRow(0)
            if target_dir == run_dir and window._history_row_has_parse_review(row):
                window._open_parse_review(run_dir)
                return
            if target_dir == run_dir and window._guided_fetch_available and not window.skip_manual_checks.isChecked():
                window._open_guided_fetch(run_dir)
                return
            skip_pending = window.skip_manual_checks.isChecked() and (
                window._guided_fetch_available
                or (row.get("run_status") == "paused" and row.get("action_required"))
            )
            if target_dir == run_dir and skip_pending and not window._skip_pending_manual_tasks(run_dir):
                return
            window._start_process(
                command,
                environment=environment,
                skip_jury_startup=row.get("references_only") is True,
            )

        def _latest_resumable_row(self):
            window = self.window
            history_loader = self.history_loader
            try:
                rows = list(history_loader() or ())
            except (OSError, ValueError):
                return None
            return next((row for row in rows if isinstance(row, Mapping) and window._history_row_is_resumable(row)), None)

        def _latest_resume_state(self):
            window = self.window
            history_loader = self.history_loader
            text = self.text
            if window._background_loading:
                rows = [window._latest_run_row] if isinstance(window._latest_run_row, Mapping) else []
                if window._latest_load_error:
                    return None, text["load_failed"].format(reason=window._latest_load_error)
                if not rows and "latest" in window._loading_kinds:
                    return None, text["loading_run"]
            else:
                try:
                    rows = [row for row in (history_loader() or ()) if isinstance(row, Mapping)]
                except (OSError, ValueError):
                    return None, text["resume_latest_unavailable"]
            candidate = rows[0] if rows else None
            if candidate is not None and candidate.get("latest_lookup_pending"):
                return candidate, text["atlas_find_latest"]
            if candidate is not None and window._history_row_is_resumable(candidate):
                label = str(candidate.get("paper") or candidate.get("input") or candidate.get("run_dir") or text["unavailable"])
                if candidate.get("crash_recoverable"):
                    return candidate, text["resume_latest_crash"].format(paper=label)
                return candidate, text["resume_latest_target"].format(paper=label)
            if not rows:
                return None, text["resume_latest_no_history"]
            latest = rows[0]
            if latest.get("available", True) is not True:
                return None, text["resume_latest_unavailable"]
            if latest.get("run_status") == "active":
                if window._run_takeover_controller.is_offered(latest):
                    return latest, text["resume_latest_elsewhere"]
                return None, text["resume_latest_active"]
            return None, text["resume_latest_completed"]

        def _skip_pending_manual_tasks(self, run_dir: str | None) -> bool:
            window = self.window
            ocr_pending_count_loader = self.ocr_pending_count_loader
            skip_manual_callback = self.skip_manual_callback
            text = self.text
            try:
                if not run_dir or skip_manual_callback is None:
                    raise ValueError("automatic task handling is unavailable")
                if ocr_pending_count_loader is not None:
                    ocr_count = ocr_pending_count_loader(run_dir)
                    if not isinstance(ocr_count, int) or isinstance(ocr_count, bool) or ocr_count < 0:
                        raise ValueError("pending OCR count is unavailable")
                    if ocr_count and (
                        QtWidgets.QMessageBox.question(
                            window,
                            text["skip_ocr_title"],
                            text["skip_ocr_question"].format(count=ocr_count),
                        ) != QtWidgets.QMessageBox.StandardButton.Yes
                    ):
                        return False
                count = skip_manual_callback(run_dir)
                if not isinstance(count, int) or count <= 0:
                    raise ValueError("no supported pending manual task was found")
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError) as exc:
                window._set_error_state(True)
                window.phase_label.setText(text["skip_manual_failed"].format(reason=exc))
                window._show_phase_activity()
                return False
            return True

    return RunResumeController


def build_run_resume_controller(window, QtCore, QtWidgets, **dependencies):
    return _runresumecontroller_class(QtCore, QtWidgets)(window, **dependencies)
