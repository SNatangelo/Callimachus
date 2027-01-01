"""Report export progress and completion for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from typing import Any


@lru_cache(maxsize=None)
def _reportexportcontroller_class(QtCore, QtWidgets):
    class ReportExportController:
        def __init__(self, window, *, QtGui, ReportExportProgressDialog, export_report_callback, text):
            self.window = window
            self.QtGui = QtGui
            self.ReportExportProgressDialog = ReportExportProgressDialog
            self.export_report_callback = export_report_callback
            self.text = text

        def _export_current_report(self):
            window = self.window
            if window._current_run_exportable() and window._run_dir:
                window._export_report_for_run(window._run_dir)

        def _export_report_for_run(self, run_dir: str, *, historical: bool = False):
            window = self.window
            export_report_callback = self.export_report_callback
            text = self.text
            if export_report_callback is None or window._report_export_cancel_event is not None:
                return
            default_path = str(Path(run_dir).parent / f"{Path(run_dir).name}.public.html")
            title = (
                text["export_historical_report"] if historical
                else text["export_report"]
            )
            output, _filter = QtWidgets.QFileDialog.getSaveFileName(
                window, title, default_path, "HTML (*.html)"
            )
            if not output:
                return
            window.statusBar().clearMessage()
            cancel_event = threading.Event()
            window._report_export_cancel_event = cancel_event
            window._report_export_close_pending = False
            window._show_report_export_progress(title=title)

            from core.report.human.public_export import PublicExportCancelled

            def export():
                try:
                    return {
                        "path": export_report_callback(
                            run_dir, output, cancel_check=cancel_event.is_set,
                            overwrite=True, historical=historical,
                        ),
                        "historical": historical,
                    }
                except PublicExportCancelled:
                    return {"cancelled": True}

            window._queue_load(
                "report_export",
                export,
            )

        def _show_report_export_progress(self, *, title: str | None = None):
            window = self.window
            QtGui = self.QtGui
            ReportExportProgressDialog = self.ReportExportProgressDialog
            text = self.text
            _spinner_icon = import_module("core.gui.desktop")._spinner_icon
            dialog = ReportExportProgressDialog(window, window._cancel_report_export)
            dialog.setObjectName("reportExportProgressDialog")
            dialog.setWindowTitle(title or text["export_report"])
            dialog.setWindowFlag(QtCore.Qt.WindowType.WindowCloseButtonHint, True)
            dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
            dialog.setStyleSheet(window.styleSheet())
            dialog.setMinimumWidth(360)

            layout = QtWidgets.QVBoxLayout(dialog)
            row = QtWidgets.QHBoxLayout()
            spinner = QtWidgets.QLabel(dialog)
            spinner.setObjectName("reportExportProgressSpinner")
            spinner.setFixedSize(24, 24)
            message = QtWidgets.QLabel(text["export_report_progress"], dialog)
            message.setObjectName("reportExportProgressMessage")
            message.setWordWrap(True)
            row.addWidget(spinner)
            row.addWidget(message, 1)
            layout.addLayout(row)

            buttons = QtWidgets.QHBoxLayout()
            buttons.addStretch(1)
            cancel_button = QtWidgets.QPushButton(text["export_report_cancel"], dialog)
            cancel_button.setObjectName("dangerButton")
            cancel_button.clicked.connect(window._cancel_report_export)
            buttons.addWidget(cancel_button)
            layout.addLayout(buttons)

            window._report_export_dialog = dialog
            window._report_export_spinner = spinner
            window._report_export_message = message
            window._report_export_cancel_button = cancel_button
            color = "#7ab4ff" if window._dark else "#175fe6"
            spinner.setPixmap(
                _spinner_icon(QtCore, QtGui, window._spinner_frame, color=color).pixmap(24, 24)
            )
            dialog.show()

        def _cancel_report_export(self):
            window = self.window
            text = self.text
            cancel_event = window._report_export_cancel_event
            if cancel_event is None:
                return
            future = window._load_futures.get("report_export")
            if future is not None and future.cancel():
                # A queued export has not entered its callback, so it cannot
                # emit the normal worker completion signal. Invalidate its
                # token and finish the dialog here; running exports keep using
                # the cooperative event above.
                window._load_tokens["report_export"] = (
                    window._load_tokens.get("report_export", 0) + 1
                )
                window._loading_kinds.discard("report_export")
                window._load_futures.pop("report_export", None)
                window._report_export_completed({"cancelled": True}, None)
                return
            if future is not None and future.done():
                return
            cancel_event.set()
            if window._report_export_message is not None:
                window._report_export_message.setText(text["export_report_cancelling"])
            if window._report_export_cancel_button is not None:
                window._report_export_cancel_button.setEnabled(False)

        def _report_export_completed(self, path: Any, error: Any):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            cancelled = isinstance(path, Mapping) and path.get("cancelled") is True
            exported_path = path.get("path") if isinstance(path, Mapping) else path
            dialog = window._report_export_dialog
            if dialog is not None:
                dialog.accept()
                dialog.deleteLater()
            window._report_export_dialog = None
            window._report_export_spinner = None
            window._report_export_message = None
            window._report_export_cancel_button = None
            window._report_export_cancel_event = None
            close_pending = window._report_export_close_pending
            window._report_export_close_pending = False
            if close_pending and (cancelled or not error):
                QtCore.QTimer.singleShot(0, window.close)
                return
            if cancelled:
                window.statusBar().showMessage(text["export_report_cancelled"], 8000)
                return
            if error:
                QtWidgets.QMessageBox.warning(
                    window, text["export_report"],
                    text["export_report_failed"].format(reason=error),
                )
                return
            historical = isinstance(path, Mapping) and path.get("historical") is True
            title = text["export_historical_report"] if historical else text["export_report"]
            from ..shell.messages import compact_message_dialog
            box = compact_message_dialog(
                window, QtCore, QtGui, QtWidgets, title=title,
                message=text["export_historical_report_saved"] if historical else text["export_report_saved"],
                path=str(exported_path), dark=window._dark,
                confirm_label=text["ok_action"] if "ok_action" in text else "OK",
                object_name="reportExportSuccessDialog", icon_name="check",
            )
            box.exec()
            box.deleteLater()

    return ReportExportController


def build_report_export_controller(window, QtCore, QtWidgets, **dependencies):
    return _reportexportcontroller_class(QtCore, QtWidgets)(window, **dependencies)
