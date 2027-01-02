"""History page rendering, selection and action state for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from .detail_data import history_result_text
from .rows import (
    COL_CHECK, COL_MORE, COL_ACTION, COLUMN_COUNT,
    build_history_rows_view, history_parse_review_enabled, history_resume_enabled,
    history_state,
)


def history_row_is_selectable(row: Mapping[str, Any]) -> bool:
    return bool(
        str(row.get("run_dir") or "")
        and (
            row.get("run_status") != "active"
            or row.get("crash_recoverable") is True
        )
    )


def history_row_is_resumable(row: Mapping[str, Any]) -> bool:
    return (
        row.get("available", True) is True
        and (
            row.get("run_status") != "active"
            or row.get("crash_recoverable") is True
        )
        and row.get("run_status") != "completed"
        and not bool(row.get("completed"))
    )


def history_row_is_verify_forkable(row: Mapping[str, Any]) -> bool:
    return (
        row.get("available", True) is True
        and row.get("run_status") == "completed"
        and row.get("phase") == "done"
        and bool(row.get("completed", True))
    )


def history_row_is_exportable(row: Mapping[str, Any]) -> bool:
    path = row.get("report_html_path")
    return bool(
        row.get("report_html_present") is True
        and isinstance(path, str)
        and Path(path).name == "report.html"
        and str(row.get("run_dir") or "")
    )


def _qt_module(QtCore, name: str):
    """Bind a sibling Qt module lazily from the already-loaded QtCore."""
    import importlib

    return importlib.import_module(f"{QtCore.__name__.rsplit('.', 1)[0]}.{name}")


@lru_cache(maxsize=None)
def _historypagecontroller_class(QtCore, QtWidgets):
    class HistoryPageController:
        def __init__(self, window, *, export_report_callback, history_detail_loader, history_page_loader, text):
            self.window = window
            self.export_report_callback = export_report_callback
            self.history_detail_loader = history_detail_loader
            self.history_page_loader = history_page_loader
            self.text = text

        def _history_tab(self):
            window = self.window
            text = self.text
            QtGui = _qt_module(QtCore, "QtGui")
            tab = QtWidgets.QWidget()
            layout = QtWidgets.QVBoxLayout(tab)
            layout.setContentsMargins(24, 18, 24, 18)
            heading = QtWidgets.QLabel(text["tab_history"], tab)
            heading.setObjectName("pageTitle")
            layout.addWidget(heading)
            window.history_table = window._table(tab, ("",) * COLUMN_COUNT)
            window.history_table.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
            window.history_table.setSizeAdjustPolicy(QtWidgets.QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored)
            self.rows_view = build_history_rows_view(window, QtCore, QtGui, QtWidgets, text)
            window.history_select_all = self.rows_view.make_select_all(tab)
            self.rows_view.install(window.history_table)
            window.history_table.cellClicked.connect(self._history_cell_clicked)
            window.history_table.itemSelectionChanged.connect(self._clear_action_target)
            window.history_table.itemChanged.connect(window._history_item_changed)
            window.history_table.cellPressed.connect(window._remember_history_checkbox_state)
            window.history_table.cellClicked.connect(window._toggle_history_checkbox_cell)
            window.history_table.cellDoubleClicked.connect(window._open_history_row)
            window.history_stack = QtWidgets.QStackedWidget(tab)
            window.history_stack.addWidget(window.history_table)
            window.history_stack.addWidget(window._skeleton_widget(tab, kind="history"))
            from ..presentation.desktop_layout import empty_state
            window.history_stack.addWidget(empty_state(tab, QtCore, QtWidgets, text["atlas_empty_history"]))
            layout.addWidget(window.history_stack, 1)
            window.history_more_button = QtWidgets.QPushButton(text["show_more"], tab)
            window.history_more_button.setObjectName("loadMoreStrip")
            window.history_more_button.clicked.connect(window._show_more_history)
            window.history_more_button.hide()
            layout.addWidget(window.history_more_button)
            window.history_table.verticalScrollBar().valueChanged.connect(
                lambda _value: window._load_more_near_bottom("history")
            )
            actions_widget = QtWidgets.QWidget(tab)
            window.history_actions_widget = actions_widget
            actions_widget.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
            actions = QtWidgets.QGridLayout(actions_widget)
            actions.setContentsMargins(0, 0, 0, 0)
            window.history_select_all.checkStateChanged.connect(window._set_all_history_checked)
            resume = QtWidgets.QPushButton(text["resume"], tab)
            resume.setObjectName("historyResumeButton")
            resume.clicked.connect(window._resume_selected_history)
            window.history_resume_button = resume
            window.history_resume_button.setEnabled(False)
            parse_review = QtWidgets.QPushButton(text["open_parse_review"], tab)
            parse_review.setObjectName("historyParseReviewButton")
            parse_review.clicked.connect(window._open_selected_history_parse_review)
            parse_review.setVisible(False)
            window.history_parse_review_button = parse_review
            window.history_table.itemSelectionChanged.connect(
                window._update_history_actions
            )
            report = QtWidgets.QPushButton(text["regenerate_report"], tab)
            report.setObjectName("historyRegenerateReport")
            report.clicked.connect(window._regenerate_report)
            window.history_report_button = report
            window.history_report_button.setEnabled(False)
            open_report = QtWidgets.QPushButton(text["open_report"], tab)
            open_report.setObjectName("historyOpenReport")
            open_report.setProperty("primaryAction", True)
            open_report.clicked.connect(window._open_selected_history_report)
            window.history_open_report_button = open_report
            window.history_open_report_button.setEnabled(False)
            export_report = QtWidgets.QPushButton(text["export_report"], tab)
            export_report.setObjectName("historyExportReportButton")
            export_report.setToolTip(text["export_report_tip"])
            export_report.clicked.connect(window._export_selected_history_report)
            window.history_export_report_button = export_report
            export_report.setEnabled(False)
            verify_fork = QtWidgets.QPushButton(text["rerun_verify"], tab)
            verify_fork.setObjectName("historyVerifyForkButton")
            verify_fork.clicked.connect(window._fork_selected_history_verify)
            window.history_verify_fork_button = verify_fork
            window.history_verify_fork_button.setEnabled(False)
            delete = QtWidgets.QPushButton(text["history_delete_selected"], tab)
            delete.setToolTip(text["delete_selected_runs"])
            delete.setAccessibleName(text["delete_selected_runs"])
            delete.clicked.connect(window._delete_selected_history)
            window.history_delete_button = delete
            window.history_delete_button.setEnabled(False)
            delete_run = QtWidgets.QPushButton(text["delete_selected_run"], tab)
            delete_run.setObjectName("dangerButton")
            delete_run.clicked.connect(window._delete_selected_history_run)
            window.history_delete_run_button = delete_run
            window.history_delete_run_button.setEnabled(False)
            actions.setColumnStretch(2, 1)
            actions.addWidget(resume, 1, 0)
            actions.addWidget(parse_review, 1, 2)
            actions.addWidget(report, 1, 3)
            actions.addWidget(verify_fork, 1, 4)
            actions.addWidget(open_report, 1, 1)
            actions.addWidget(export_report, 1, 5)
            window.history_report_folder_button = QtWidgets.QPushButton(text["atlas_report_folder"], tab)
            window.history_report_folder_button.setObjectName("historyReportFolder")
            window.history_report_folder_button.setEnabled(False)
            window.history_report_folder_button.clicked.connect(window._open_selected_report_folder)
            actions.addWidget(window.history_report_folder_button, 2, 4, 1, 2)
            window.history_view_sources_button = QtWidgets.QPushButton(text["view_sources"], tab)
            window.history_view_sources_button.setObjectName("historyViewSources")
            window.history_view_sources_button.clicked.connect(window._view_selected_history_sources)
            window.history_view_sources_button.setEnabled(False)
            actions.addWidget(window.history_view_sources_button, 2, 0)
            window.history_stored_reports_button = QtWidgets.QPushButton(text["stored_reports"], tab)
            window.history_stored_reports_button.setObjectName("historyStoredReports")
            window.history_stored_reports_button.clicked.connect(window._open_selected_stored_report)
            window.history_stored_reports_button.setEnabled(False)
            actions.addWidget(window.history_stored_reports_button, 2, 1)
            actions.addWidget(
                delete_run, 3, 0, 1, 6,
                QtCore.Qt.AlignmentFlag.AlignRight,
            )
            actions_scroll = QtWidgets.QScrollArea(tab)
            window.history_actions_scroll = actions_scroll
            actions_scroll.setObjectName("historyActions")
            actions_scroll.setWidgetResizable(True)
            actions_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            actions_scroll.setWidget(actions_widget)
            # The per-run actions live on each row; this strip only keeps the
            # action widgets that own the enabled state and handlers.
            actions_scroll.hide()
            return tab

        def _reset_history_page(self):
            window = self.window
            window._invalidate_load("history_page")
            window._atlas_history_total = 0
            window._history_rows = []
            window._history_visible_count = 0
            window._history_requested_dirs.clear()
            window._history_checked_run_dirs.clear()
            window.history_table.setRowCount(0)
            window.history_more_button.hide()
            window.history_more_button.setEnabled(True)

        def _refresh_history_after_mutation(self):
            window = self.window
            history_page_loader = self.history_page_loader
            if window._background_loading and history_page_loader is not None:
                window._reset_history_page()
            window._refresh_static_tabs()

        def _show_more_history(self):
            window = self.window
            history_page_loader = self.history_page_loader
            if history_page_loader is not None:
                window._request_inventory_page("history")
                return
            window._history_visible_count += window._page_batch_size(window.history_table)
            window._apply_history_rows(window._history_rows)
            window._queue_history_details()

        def _queue_history_details(self):
            window = self.window
            history_detail_loader = self.history_detail_loader
            if (
                not window._background_loading
                or history_detail_loader is None
                or window._page_index != 1
                or "history_details" in window._loading_kinds
            ):
                return
            run_dirs = [
                str(row.get("run_dir") or "")
                for row in window._history_rows[:window._history_visible_count]
                if row.get("summary_pending")
                and str(row.get("run_dir") or "") not in window._history_requested_dirs
            ]
            if not run_dirs:
                return
            run_dir = run_dirs[0]
            window._history_requested_dirs.add(run_dir)

            def load_details():
                try:
                    detail = history_detail_loader(run_dir)
                    return {run_dir: {**dict(detail), "summary_pending": False}}
                except Exception as exc:
                    return {run_dir: {
                        "summary_pending": False,
                        "summary_error": f"{type(exc).__name__}: {exc}",
                    }}

            window._queue_load("history_details", load_details)

        def _apply_history_rows(self, rows):
            window = self.window
            history_page_loader = self.history_page_loader
            text = self.text
            window._history_rows = list(rows or ())
            available_run_dirs = {
                str(row.get("run_dir") or "") for row in window._history_rows
                if isinstance(row, Mapping) and window._history_row_is_selectable(row)
            }
            window._history_checked_run_dirs.intersection_update(available_run_dirs)
            self.rows_view.remove_details()
            window.history_table.blockSignals(True)
            if window._history_visible_count <= 0:
                window._history_visible_count = window._page_batch_size(window.history_table)
            window.history_more_button.setVisible(
                len(window._history_rows) < window._atlas_history_total if history_page_loader is not None
                else len(window._history_rows) > window._history_visible_count)
            window.history_table.setRowCount(min(len(window._history_rows), window._history_visible_count))
            window.history_stack.setCurrentIndex(0 if window.history_table.rowCount() else 2)
            for index, row in enumerate(window._history_rows[:window._history_visible_count]):
                result = history_result_text(row, text)
                if row.get("summary_error"):
                    result = text["load_failed"].format(reason=row["summary_error"])
                run_dir = str(row.get("run_dir") or "")
                checked = run_dir in window._history_checked_run_dirs
                select_item = QtWidgets.QTableWidgetItem()
                select_item.setData(QtCore.Qt.ItemDataRole.UserRole, dict(row))
                select_flags = QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable
                if window._history_row_is_selectable(row):
                    select_flags |= QtCore.Qt.ItemFlag.ItemIsUserCheckable
                select_item.setFlags(select_flags)
                select_item.setCheckState(
                    QtCore.Qt.CheckState.Checked if checked
                    else QtCore.Qt.CheckState.Unchecked
                )
                window.history_table.setItem(index, COL_CHECK, select_item)
                self.rows_view.populate(
                    index, row,
                    name=str(row.get("paper") or row.get("input") or text["unavailable"]),
                    result=result,
                )
            window.history_table.blockSignals(False)
            self.rows_view.apply_primary_width()
            self.rows_view.rebuild_details()
            self.rows_view.relayout()
            window._sync_history_select_all()
            window._update_history_actions()
            window._update_run_controls()
            window._refresh_collection_presentation()

        def _clear_action_target(self):
            history_state(self.window).target = None

        def _history_cell_clicked(self, table_row: int, column: int):
            """Clicking a run (not its box, button or menu) shows or hides its details."""
            window = self.window
            if column in (COL_CHECK, COL_ACTION, COL_MORE):
                return
            item = window.history_table.item(table_row, COL_CHECK)
            row = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None
            run_dir = str(row.get("run_dir") or "") if isinstance(row, Mapping) else ""
            if run_dir:
                self.rows_view.toggle(run_dir)

        def _selected_row(self, table):
            selected = table.selectedItems()
            return selected[0].data(QtCore.Qt.ItemDataRole.UserRole) if selected else None

        def _checked_history_rows(self) -> list[Mapping[str, Any]]:
            window = self.window
            return [
                row for row in window._history_rows
                if str(row.get("run_dir") or "") in window._history_checked_run_dirs
            ]

        def _single_history_action_row(self):
            """Prefer one checked run; otherwise use one highlighted table row."""
            window = self.window
            target = history_state(window).target
            if target:
                for row in window._history_rows:
                    if str(row.get("run_dir") or "") == target:
                        return row
                return None  # the targeted run is gone: never fall back to another
            checked_rows = window._checked_history_rows()
            if len(checked_rows) == 1:
                return checked_rows[0]
            if checked_rows:
                return None
            row = window._selected_row(window.history_table)
            return row if isinstance(row, Mapping) else None

        def _history_item_changed(self, item):
            window = self.window
            if item.column() != 0:
                return
            row = item.data(QtCore.Qt.ItemDataRole.UserRole)
            if not isinstance(row, Mapping):
                return
            run_dir = str(row.get("run_dir") or "")
            if not run_dir:
                return
            history_state(window).target = None
            if item.checkState() == QtCore.Qt.CheckState.Checked:
                window._history_checked_run_dirs.add(run_dir)
            else:
                window._history_checked_run_dirs.discard(run_dir)
            window._sync_history_select_all()
            window._update_history_actions()

        def _remember_history_checkbox_state(self, table_row: int, column: int):
            window = self.window
            item = window.history_table.item(table_row, column)
            window._history_checkbox_pressed_state = (
                table_row,
                item.checkState() if column == 0 and item is not None else None,
            )

        def _toggle_history_checkbox_cell(self, table_row: int, column: int):
            window = self.window
            if column != 0:
                return
            item = window.history_table.item(table_row, column)
            if (
                item is None
                or not item.flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable
            ):
                return
            pressed = window._history_checkbox_pressed_state
            window._history_checkbox_pressed_state = None
            if pressed == (table_row, item.checkState()):
                item.setCheckState(
                    QtCore.Qt.CheckState.Unchecked
                    if item.checkState() == QtCore.Qt.CheckState.Checked
                    else QtCore.Qt.CheckState.Checked
                )

        def _set_all_history_checked(self, state):
            window = self.window
            if state == QtCore.Qt.CheckState.PartiallyChecked:
                window._sync_history_select_all()
                return
            checked = state == QtCore.Qt.CheckState.Checked
            window.history_table.blockSignals(True)
            window._history_checked_run_dirs = {
                str(row.get("run_dir") or "") for row in window._history_rows
                if checked and window._history_row_is_selectable(row)
            }
            for index in range(window.history_table.rowCount()):
                item = window.history_table.item(index, 0)
                if (
                    item is not None
                    and item.flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable
                ):
                    item.setCheckState(QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked)
            window.history_table.blockSignals(False)
            window._update_history_actions()

        def _sync_history_select_all(self):
            window = self.window
            total = sum(
                1 for row in window._history_rows
                if window._history_row_is_selectable(row)
            )
            checked = len(window._history_checked_run_dirs)
            window.history_select_all.blockSignals(True)
            if total and checked == total:
                state = QtCore.Qt.CheckState.Checked
            elif checked:
                state = QtCore.Qt.CheckState.PartiallyChecked
            else:
                state = QtCore.Qt.CheckState.Unchecked
            window.history_select_all.setTristate(state == QtCore.Qt.CheckState.PartiallyChecked)
            window.history_select_all.setCheckState(state)
            window.history_select_all.blockSignals(False)
            window.history_select_all.update()

        def _history_row_is_deletable(self, row: Mapping[str, Any]) -> bool:
            window = self.window
            run_dir = str(row.get("run_dir") or "")
            guided_run_dir = str(getattr(window._guided_window, "_run_dir", "") or "")
            protected = (
                run_dir == str(window._run_dir or "")
                and (
                    window._process is not None
                    or window._console_controller.is_running
                    or window._guided_window is not None
                    or window._library_busy
                )
            ) or (
                run_dir == guided_run_dir
            ) or (
                window._parse_review_host.is_for(run_dir)
            )
            return bool(
                run_dir
                and row.get("run_status") != "active"
                and not protected
            )

        def _update_history_actions(self):
            window = self.window
            export_report_callback = self.export_report_callback
            text = self.text
            checked_rows = window._checked_history_rows()
            row = window._single_history_action_row()
            preview_selected = isinstance(row, Mapping) and bool(row.get("references_only"))
            window.history_resume_button.setText(
                text["resume"]
            )
            window.history_verify_fork_button.setText(
                text["continue_fetch_verify"] if preview_selected else text["rerun_verify"]
            )
            window.history_resume_button.setEnabled(history_resume_enabled(window, row))
            window.history_resume_button.setToolTip(
                "" if window._library_store_ready else text["library_legacy_blocked"]
            )
            window.history_resume_button.setAccessibleDescription(
                window.history_resume_button.toolTip()
            )
            show_parse_review = isinstance(row, Mapping) and window._history_row_has_parse_review(row)
            pending_parse_review = isinstance(row, Mapping) and bool(row.get("parse_review_pending"))
            window.history_parse_review_button.setVisible(show_parse_review)
            window.history_parse_review_button.setText(
                text["open_parse_review"]
                if pending_parse_review
                else text["resume"]
            )
            window.history_parse_review_button.setEnabled(
                show_parse_review and history_parse_review_enabled(window, row)
            )
            parse_resume_tip = (
                text["library_legacy_blocked"]
                if show_parse_review and not pending_parse_review and not window._library_store_ready
                else ""
            )
            window.history_parse_review_button.setToolTip(parse_resume_tip)
            window.history_parse_review_button.setAccessibleDescription(parse_resume_tip)
            window.history_report_button.setEnabled(
                isinstance(row, Mapping) and row.get("available", True) is True
            )
            window.history_open_report_button.setEnabled(
                isinstance(row, Mapping)
                and bool(row.get("report_html_present"))
                and isinstance(row.get("report_html_path"), str)
            )
            window.history_open_report_button.setToolTip(
                str(row.get("report_selection_error") or "") if isinstance(row, Mapping) else ""
            )
            has_run = isinstance(row, Mapping) and row.get("available", True) is True and bool(row.get("run_dir"))
            window.history_view_sources_button.setEnabled(bool(has_run and (window._process is None or row.get("run_dir") == window._run_dir)))
            window.history_stored_reports_button.setEnabled(bool(has_run))
            report_path = str(row.get("report_html_path") or "") if isinstance(row, Mapping) else ""
            run_directory = str(row.get("run_dir") or "") if isinstance(row, Mapping) else ""
            window.history_report_folder_button.setEnabled(
                (bool(report_path) and window.history_open_report_button.isEnabled()
                 and Path(report_path).is_file())
                or (bool(run_directory) and Path(run_directory).is_dir()))
            window.history_delete_run_button.setEnabled(
                isinstance(row, Mapping) and window._history_row_is_deletable(row)
            )
            window.history_export_report_button.setEnabled(
                export_report_callback is not None
                and isinstance(row, Mapping)
                and window._history_row_is_exportable(row)
            )
            historical_export = (
                isinstance(row, Mapping) and row.get("available", True) is False
            )
            window.history_export_report_button.setText(
                text["export_historical_report"] if historical_export
                else text["export_report"]
            )
            window.history_export_report_button.setToolTip(
                text["export_historical_report_tip"] if historical_export
                else text["export_report_tip"]
            )
            window.history_verify_fork_button.setEnabled(
                isinstance(row, Mapping)
                and window._history_row_is_verify_forkable(row)
                and window._library_store_ready
                and window._process is None
                and not window._console_controller.is_running
                and window._guided_window is None
                and not window._parse_review_host.is_kept
            )
            deletable = [
                candidate for candidate in checked_rows
                if window._history_row_is_deletable(candidate)
            ]
            window.history_delete_button.setEnabled(bool(checked_rows) and len(deletable) == len(checked_rows))
            bar = getattr(window, "_atlas_history_selection_bar", None)
            if bar is not None:
                bar.setVisible(bool(checked_rows))
                window._atlas_history_selection_label.setText(
                    text["history_selected_count"].format(count=len(checked_rows))
                )
                window.history_bar_export_button.setEnabled(
                    export_report_callback is not None
                    and len(checked_rows) == 1
                    and window._history_row_is_exportable(checked_rows[0])
                )
            self.rows_view.refresh_state()

            window._refresh_collection_presentation()

    return HistoryPageController


def build_history_page_controller(window, QtCore, QtWidgets, **dependencies):
    return _historypagecontroller_class(QtCore, QtWidgets)(window, **dependencies)
