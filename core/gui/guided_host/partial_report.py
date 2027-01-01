"""Guided Fetch partial report request and completion for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from core.gui.analysis.commands import _command_spec


@lru_cache(maxsize=None)
def _guidedpartialreportcontroller_class(QtCore, QtWidgets):
    class GuidedPartialReportController:
        def __init__(self, window, *, report_callback, text):
            self.window = window
            self.report_callback = report_callback
            self.text = text

        def _finish_guided_fetch_partial_report(
            self, exit_code: int, exit_status, forced_stop: bool,
        ):
            window = self.window
            text = self.text
            report_run_dir = window._partial_report_run_dir
            window._partial_report_run_dir = None
            if report_run_dir is None:
                return
            if forced_stop:
                window._show_partial_report_error(text["process_stopped_unclean"])
            elif exit_status != QtCore.QProcess.ExitStatus.NormalExit:
                window._show_partial_report_error(text["process_crashed"])
            elif exit_code != 0:
                window._show_partial_report_error(
                    text["process_exit_detail"].format(exit_code=exit_code)
                )
            else:
                report_path = Path(report_run_dir) / "report.preview.html"
                try:
                    exists = report_path.is_file()
                    display_path = str(report_path.resolve())
                except OSError as exc:
                    exists = False
                    display_path = ""
                    reason = str(exc)
                else:
                    reason = text["open_path_unavailable"]
                if not exists:
                    window._show_partial_report_error(reason)
                elif window._open_path(display_path):
                    window._finish_partial_report_window(
                        close=True, run_dir=report_run_dir
                    )
                else:
                    window._finish_partial_report_window(close=False)

        def _show_partial_report_error(self, reason: str):
            window = self.window
            text = self.text
            message = text["guided_fetch_report_failed"].format(
                reason=str(reason or text["process_error"])
            )
            window._finish_partial_report_window(close=False)
            window._set_error_state(True)
            window.phase_label.setText(message)
            window._show_phase_activity()
            QtWidgets.QMessageBox.warning(window, text["phase_report"], message)

        def _finish_partial_report_window(
            self, *, close: bool, run_dir: str | None = None,
        ):
            desktop_window = self.window
            window = desktop_window._partial_report_window
            desktop_window._partial_report_window = None
            if window is None:
                return False
            same_run_window = (
                window is desktop_window._guided_window
                and (run_dir is None or desktop_window._run_dir == run_dir)
            )
            if close and same_run_window:
                try:
                    if window.close() is not False:
                        return True
                except RuntimeError:
                    return False
            set_enabled = getattr(window, "setEnabled", None)
            if callable(set_enabled):
                try:
                    set_enabled(True)
                except RuntimeError:
                    pass
            return False

        def _request_guided_fetch_partial_report(self, run_dir: str):
            window = self.window
            text = self.text
            if not run_dir or run_dir != window._run_dir:
                window._show_partial_report_error(text["process_error"])
                return
            if window._partial_report_run_dir is not None:
                return
            if (
                window._jury_readiness_request is not None
                or window._jury_startup_request is not None
            ):
                window._show_partial_report_error(text["commands_status_busy_commands"])
                return
            if window._process is not None:
                window._show_partial_report_error(text["commands_status_busy_commands"])
                return
            if window._console_controller.is_running or window._new_analysis_reset_pending:
                window._show_partial_report_error(text["commands_status_busy_commands"])
                return
            window._start_guided_fetch_partial_report(run_dir)

        def _start_guided_fetch_partial_report(self, run_dir: str):
            window = self.window
            report_callback = self.report_callback
            text = self.text
            if report_callback is None:
                window._show_partial_report_error(text["process_error"])
                return
            try:
                report_result = report_callback({
                    "run_dir": run_dir,
                    "preview_unverified": True,
                })
                command, _ignored_run_dir, environment = _command_spec(report_result)
            except Exception as exc:
                window._show_partial_report_error(str(exc))
                return
            if not command:
                window._show_partial_report_error(text["process_error"])
                return
            window._partial_report_run_dir = run_dir
            window._partial_report_window = (
                window._guided_window if window._run_dir == run_dir else None
            )
            try:
                if window._partial_report_window is not None:
                    set_enabled = getattr(
                        window._partial_report_window, "setEnabled", None
                    )
                    if callable(set_enabled):
                        set_enabled(False)
                window._start_process(
                    command,
                    environment=environment,
                    auto_open_report=False,
                    skip_jury_readiness=True,
                    preserve_run_environment=True,
                )
            except Exception as exc:
                window._partial_report_run_dir = None
                window._show_partial_report_error(str(exc))
                return
            if window._process is None and window._partial_report_run_dir is not None:
                window._partial_report_run_dir = None
                window._show_partial_report_error(text["commands_status_busy_commands"])

    return GuidedPartialReportController


def build_guided_partial_report_controller(window, QtCore, QtWidgets, **dependencies):
    return _guidedpartialreportcontroller_class(QtCore, QtWidgets)(window, **dependencies)
