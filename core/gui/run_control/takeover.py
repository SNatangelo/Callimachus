"""The question whether to close the program that already processes a run.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from core.gui.history.detail_data import format_history_timestamp


@lru_cache(maxsize=None)
def _runtakeovercontroller_class(QtCore, QtWidgets):
    class _Closing(QtCore.QThread):
        """Closing takes seconds: the window must keep painting meanwhile."""

        def __init__(self, parent, closer, run_dir, driver):
            super().__init__(parent)
            self._work = (closer, run_dir, driver)
            self.succeeded = False

        def run(self):
            closer, run_dir, driver = self._work
            try:
                self.succeeded = closer(run_dir, driver) is True
            except Exception:  # reported as a program that could not be closed
                self.succeeded = False

    class RunTakeoverController:
        def __init__(self, window, *, driver_loader, driver_closer, history_detail_loader, text):
            self.window = window
            self.driver_loader = driver_loader
            self.driver_closer = driver_closer
            self.history_detail_loader = history_detail_loader
            self.text = text

        def is_offered(self, row: Mapping[str, Any]) -> bool:
            """Whether Resume on this row asks about the program that has the run."""
            return bool(
                self.driver_loader is not None
                and self.driver_closer is not None
                and self.window._process is None
                and row.get("available", True) is True
                and row.get("run_status") == "active"
                and row.get("crash_recoverable") is not True
            )

        def offer(self, row: Mapping[str, Any]) -> None:
            """Resume a run shown as active, after the question if one is due."""
            run_dir = str(row["run_dir"])
            found = self._load(run_dir)
            if found is None or not found["free"] and found["driver"] is None:
                self._explain(found)
            elif found["free"] or self._close(run_dir, found):
                self._continue_here(run_dir)

        def offer_after_refusal(self, run_dir: str | None) -> None:
            """A start here was refused: ask only if another driver is the reason.

            The Library in use by another run ends a start in the same way.
            """
            if not run_dir or self.driver_loader is None or self.driver_closer is None:
                return
            if self.window._process is not None or self.window._run_dir != run_dir:
                return
            found = self._load(run_dir)
            if found is None:
                return
            if found["driver"] is not None and self._close(run_dir, found):
                self._continue_here(run_dir)

        def _load(self, run_dir: str) -> Mapping[str, Any] | None:
            try:
                return self.driver_loader(run_dir)
            except Exception:  # nothing is proven, so nothing may be closed
                return None

        def _close(self, run_dir: str, found: Mapping[str, Any]) -> bool:
            if not self._confirm(found):
                return False
            window = self.window
            text = self.text
            waiting = QtWidgets.QProgressDialog(
                text["run_takeover_closing"], None, 0, 0, window,
            )
            waiting.setObjectName("runTakeoverProgressDialog")
            QtWidgets.QWidget.setWindowTitle(waiting, text["run_takeover_title"])
            waiting.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
            waiting.setMinimumDuration(0)
            waiting.setStyleSheet(window.styleSheet())
            closing = _Closing(window, self.driver_closer, run_dir, found["driver"])
            closing.finished.connect(waiting.accept)
            closing.start()
            while closing.isRunning():  # Esc hides the dialog but stops nothing
                waiting.exec()
            closing.wait()
            waiting.deleteLater()
            closing.deleteLater()
            if not closing.succeeded:
                self._tell(text["run_takeover_failed"])
            return closing.succeeded

        def _confirm(self, found: Mapping[str, Any]) -> bool:
            window = self.window
            text = self.text
            dialog = QtWidgets.QMessageBox(window)
            dialog.setObjectName("runTakeoverDialog")
            dialog.setIcon(QtWidgets.QMessageBox.Icon.Question)
            QtWidgets.QWidget.setWindowTitle(dialog, text["run_takeover_title"])
            dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            dialog.setText(text["run_takeover_body"].format(
                program=found["program"], pid=found["pid"],
                since=format_history_timestamp(
                    found["since"], text, lambda month: QtCore.QLocale().monthName(
                        month, QtCore.QLocale.FormatType.ShortFormat,
                    ),
                ),
            ))
            close = dialog.addButton(
                text["run_takeover_yes"], QtWidgets.QMessageBox.ButtonRole.ActionRole,
            )
            leave = dialog.addButton(
                text["run_takeover_no"], QtWidgets.QMessageBox.ButtonRole.RejectRole,
            )
            dialog.setDefaultButton(leave)
            dialog.setEscapeButton(leave)
            window._prepare_confirmation_dialog(dialog)
            dialog.exec()
            confirmed = dialog.clickedButton() is close
            dialog.deleteLater()
            return confirmed

        def _explain(self, found: Mapping[str, Any] | None) -> None:
            """Say why the run cannot be continued here, with nothing to close."""
            text = self.text
            found = found or {}
            self._tell(text["run_takeover_unproven"].format(
                pid=found.get("pid") or text["unavailable"],
                host=found.get("host") or text["unavailable"],
            ))

        def _tell(self, message: str) -> None:
            QtWidgets.QMessageBox.information(
                self.window, self.text["run_takeover_title"], message,
            )

        def _continue_here(self, run_dir: str) -> None:
            """Start the run the normal way, from the state it has now."""
            window = self.window
            row = {"run_dir": run_dir, "run_status": "interrupted"}
            if self.history_detail_loader is not None:
                try:
                    row = {**row, **self.history_detail_loader(run_dir)}
                except Exception:  # the start itself reports a broken run
                    pass
            if row.get("run_status") == "active":
                row["run_status"] = "interrupted"  # nobody processes it any more
            if window._history_row_is_resumable(row):
                window._resume_run_row(row)
            else:  # the other program finished the run before it was closed
                window.set_run_dir(run_dir)
                window._refresh_static_tabs()

    return RunTakeoverController


def build_run_takeover_controller(window, QtCore, QtWidgets, **dependencies):
    return _runtakeovercontroller_class(QtCore, QtWidgets)(window, **dependencies)
