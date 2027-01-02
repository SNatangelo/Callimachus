"""History row actions: open, report, resume, regenerate and delete for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.gui.analysis.commands import _command_spec


@lru_cache(maxsize=None)
def _historyactionscontroller_class(QtCore, QtWidgets):
    class HistoryActionsController:
        def __init__(self, window, *, delete_history_callback, history_detail_loader, history_loader, history_page_loader, report_callback, text):
            self.window = window
            self.delete_history_callback = delete_history_callback
            self.history_detail_loader = history_detail_loader
            self.history_loader = history_loader
            self.history_page_loader = history_page_loader
            self.report_callback = report_callback
            self.text = text

        def _open_history_row(self, table_row: int, _column: int):
            window = self.window
            if _column == 0:
                return
            item = window.history_table.item(table_row, 0)
            row = (
                item.data(QtCore.Qt.ItemDataRole.UserRole)
                if item is not None else None
            )
            if isinstance(row, Mapping):
                window._open_history_report(row, fallback_to_run=True)

        def _open_selected_history_report(self):
            window = self.window
            row = window._single_history_action_row()
            if isinstance(row, Mapping):
                window._open_history_report(row, fallback_to_run=False)

        def _view_selected_history_sources(self):
            window = self.window
            row = window._single_history_action_row()
            if not isinstance(row, Mapping) or not isinstance(row.get("run_dir"), str):
                return
            if window._process is not None and window._run_dir != row["run_dir"]:
                return
            window.set_run_dir(row["run_dir"])
            window.navigation.setCurrentRow(0)

        def _open_selected_stored_report(self):
            window = self.window
            text = self.text
            row = window._single_history_action_row()
            if not isinstance(row, Mapping) or not isinstance(row.get("run_dir"), str):
                return
            try:
                from ..reviews.source_correction_history import stored_reports
                reports = stored_reports(row["run_dir"])
                if not reports:
                    raise ValueError(text["unavailable"])
                labels = [text["stored_report_" + report["kind"]]
                          + (" · " + report["identity"] if report["identity"] else "")
                          for report in reports]
                selected, accepted = QtWidgets.QInputDialog.getItem(
                    window, text["stored_reports"], text["stored_reports_notice"],
                    labels, 0, False,
                )
                if accepted:
                    window._open_path(reports[labels.index(selected)]["path"])
            except (OSError, RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(window, text["stored_reports"], str(exc))

        def _open_selected_report_folder(self):
            window = self.window
            row = window._single_history_action_row()
            if not isinstance(row, Mapping):
                return
            if row.get("report_html_present"):
                report = Path(str(row.get("report_html_path") or ""))
                if report.is_file():
                    window._open_path(str(report.resolve().parent))
                    return
            run_directory = str(row.get("run_dir") or "")
            if run_directory and Path(run_directory).is_dir():
                window._open_path(str(Path(run_directory).resolve()))

        def _export_selected_history_report(self):
            window = self.window
            row = window._single_history_action_row()
            if isinstance(row, Mapping) and window._history_row_is_exportable(row):
                window._export_report_for_run(
                    str(row["run_dir"]),
                    historical=row.get("available", True) is False,
                )

        def _open_history_report(self, row: Mapping[str, Any], *, fallback_to_run: bool):
            window = self.window
            text = self.text
            report_path = row.get("report_html_path")
            run_dir = row.get("run_dir")
            if row.get("available", True) is False:
                window.statusBar().showMessage(
                    text.get(
                        "historical_report_open_context",
                        "Opening a stored historical report; the run database is unavailable, so it was not revalidated.",
                    ),
                    12000,
                )
                if row.get("report_html_present") and isinstance(report_path, str):
                    window._open_path(report_path)
                elif fallback_to_run and isinstance(run_dir, str) and run_dir:
                    window._open_path(run_dir)
                return
            if (
                row.get("report_html_present")
                and isinstance(report_path, str)
                and isinstance(run_dir, str) and run_dir
            ):
                window._open_report_path(run_dir, report_path)
                return
            if fallback_to_run and isinstance(run_dir, str) and run_dir:
                window._open_path(run_dir)

        def _resume_selected_history(self):
            window = self.window
            history_detail_loader = self.history_detail_loader
            history_loader = self.history_loader
            history_page_loader = self.history_page_loader
            if window._guided_window is not None:
                return
            row = window._single_history_action_row()
            if not isinstance(row, Mapping):
                return
            run_dir = row.get("run_dir")
            if not isinstance(run_dir, str):
                return
            try:
                current_rows = ([history_detail_loader(run_dir)]
                                if history_page_loader is not None and history_detail_loader is not None
                                else list(history_loader() or ()))
            except (OSError, ValueError):
                return
            matches = [
                current_row
                for current_row in current_rows
                if isinstance(current_row, Mapping) and current_row.get("run_dir") == run_dir
            ]
            if len(matches) != 1:
                return
            current_row = matches[0]
            if not (
                window._history_row_is_resumable(current_row)
                or window._run_takeover_controller.is_offered(current_row)
            ):
                return
            window._resume_run_row(current_row)

        def _regenerate_report(self):
            window = self.window
            report_callback = self.report_callback
            row = window._single_history_action_row()
            if isinstance(row, Mapping) and report_callback is not None:
                result = report_callback(row)
                if result:
                    command, _ignored, environment = _command_spec(result)
                    if command:
                        window._start_process(
                            command, environment=environment, auto_open_report=False
                        )

        def _delete_selected_history(self):
            window = self.window
            rows = window._checked_history_rows()
            if not rows or any(
                not window._history_row_is_deletable(row)
                for row in rows
            ):
                return
            window._delete_history_rows(rows)

        def _delete_selected_history_run(self):
            window = self.window
            row = window._single_history_action_row()
            if not isinstance(row, Mapping) or not window._history_row_is_deletable(row):
                return
            window._delete_history_rows([row])

        def _delete_history_rows(self, rows: list[Mapping[str, Any]]):
            window = self.window
            delete_history_callback = self.delete_history_callback
            text = self.text
            if not rows or any(
                not window._history_row_is_deletable(row) for row in rows
            ):
                return
            current_run_deleted = any(
                str(row.get("run_dir") or "") == str(window._run_dir or "")
                for row in rows
            )
            confirmed = window._confirm_library_action(
                text["confirm_delete_runs"],
                title=text["tab_history"],
                icon_name="trash",
            )
            if not confirmed:
                return
            if any(not window._history_row_is_deletable(row) for row in rows):
                return
            try:
                delete_history_callback(rows)
            except (OSError, RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(window, text["tab_history"], str(exc))
            else:
                window._history_checked_run_dirs.clear()
                if (
                    current_run_deleted
                    and window._process is None
                    and not window._console_controller.is_running
                    and window._guided_window is None
                    and not window._parse_review_host.is_kept
                ):
                    window._clear_analysis()
                window._refresh_history_after_mutation()

    return HistoryActionsController


def build_history_actions_controller(window, QtCore, QtWidgets, **dependencies):
    return _historyactionscontroller_class(QtCore, QtWidgets)(window, **dependencies)
