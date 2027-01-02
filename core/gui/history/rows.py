"""History table rows: delegates, per-row actions, the select-all box and expansion.

The view holds no run data: every value comes from the row mapping the History
loaders supply, and the legacy action widgets on the window stay the single
place where an action is enabled, so a row action is always the same call the
window already makes for the selected run.  Qt is bound lazily.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from .detail import build_history_detail_panel
from .detail_data import (
    MISSING, format_history_timestamp, history_result_text, history_row_kind,
    history_status, history_status_colors,
)
from .row_delegate import row_classes
from .row_state import (
    COL_ACTION, COL_CHECK, COL_CHEVRON, COL_MORE, COL_NAME, COL_RESULT, COL_STATUS,
    COLUMN_COUNT, CHIP_ICON_ROOM, CHIP_PAD, history_state,
)

# The wide table is laid out only when it fits; at or below this viewport width
# (and whenever the fixed columns plus the minimum name/result do not fit) the
# single-card layout is used, so columns never overlap at any width.
COMPACT_WIDTH = 860
STATUS_WIDTH = 200
RESULT_MIN, RESULT_MAX = 120, 220
NAME_MIN = 180
WIDE_ROW_HEIGHT = 64
COMPACT_ROW_HEIGHT = 96
LINK_BUTTONS = {
    "sources": "history_view_sources_button",
    "stored": "history_stored_reports_button",
    "folder": "history_report_folder_button",
}
MENU_ICONS = {
    "report": "hist-file-text", "regenerate": "history", "verify": "check",
    "export": "download", "delete": "trash",
}
PRIMARY_BUTTONS = {
    "resume": "history_resume_button",
    "parse": "history_parse_review_button",
    "report": "history_open_report_button",
}


def _tasks_idle(window) -> bool:
    return (
        not window._console_controller.is_running
        and window._guided_window is None
    )


def history_resume_enabled(window, row) -> bool:
    from .page import history_row_is_resumable

    return bool(
        isinstance(row, Mapping)
        and (history_row_is_resumable(row) or window._run_takeover_controller.is_offered(row))
        and window._library_store_ready
        and _tasks_idle(window)
        and not window._parse_review_host.is_kept
    )


def history_parse_review_enabled(window, row) -> bool:
    if not isinstance(row, Mapping) or not window._history_row_has_parse_review(row):
        return False
    pending = bool(row.get("parse_review_pending"))
    reopenable = window._parse_review_host.can_open(str(row.get("run_dir") or ""))
    return bool(
        window._process is None
        and _tasks_idle(window)
        and reopenable
        and (pending or window._library_store_ready)
    )


def history_primary_action(window, row) -> tuple[str, bool] | None:
    """Return ``(kind, enabled)`` for the row's single primary action, if any."""
    if not isinstance(row, Mapping) or row.get("available", True) is not True:
        return None
    if window._history_row_has_parse_review(row):
        return "parse", history_parse_review_enabled(window, row)
    if window._history_row_is_resumable(row) or window._run_takeover_controller.is_offered(row):
        return "resume", history_resume_enabled(window, row)
    if (
        row.get("report_html_present")
        and isinstance(row.get("report_html_path"), str)
    ):
        return "report", True
    return None


def history_link_enabled(window, row, kind: str) -> bool:
    if not isinstance(row, Mapping) or row.get("available", True) is not True:
        return False
    run_dir = str(row.get("run_dir") or "")
    if not run_dir:
        return False
    if kind == "sources":
        return window._process is None or run_dir == window._run_dir
    if kind == "folder":
        report_path = str(row.get("report_html_path") or "")
        return Path(run_dir).is_dir() or (bool(report_path) and Path(report_path).is_file())
    return True


def build_history_rows_view(window, QtCore, QtGui, QtWidgets, text):
    return _rows_view_class(QtCore, QtGui, QtWidgets)(window, text)


@lru_cache(maxsize=None)
def _rows_view_class(QtCore, QtGui, QtWidgets):
    from shiboken6 import isValid

    HeaderCheckBox, RowDelegate = row_classes(QtCore, QtGui, QtWidgets)

    class HistoryRowsView:
        def __init__(self, window, text):
            self.window = window
            self.text = text
            self.table = None
            self.select_all = None

        # -- construction ---------------------------------------------------
        def make_select_all(self, parent):
            self.select_all = HeaderCheckBox(parent)
            self.select_all.setAccessibleName(self.text["select_all"])
            self.select_all.setToolTip(self.text["select_all"])
            return self.select_all

        def install(self, table):
            """Give the table its columns, header, delegate and resize handling."""
            self.table = table
            text = self.text
            header = table.horizontalHeader()
            table.setHorizontalHeaderLabels((
                "", "", text["history_paper"], text["history_col_status"],
                text["history_col_result"], "", "",
            ))
            header.setStretchLastSection(False)
            header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
            for column, width in ((COL_CHECK, 44), (COL_CHEVRON, 28), (COL_STATUS, STATUS_WIDTH), (COL_RESULT, RESULT_MIN), (COL_MORE, 48)):
                header.setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.Fixed)
                table.setColumnWidth(column, width)
            header.setSectionResizeMode(COL_ACTION, QtWidgets.QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(COL_NAME, QtWidgets.QHeaderView.ResizeMode.Stretch)
            header.setMinimumSectionSize(24)
            table.setAlternatingRowColors(False)
            table.setShowGrid(False)
            table.setWordWrap(False)
            table.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
            table.verticalHeader().setDefaultSectionSize(WIDE_ROW_HEIGHT)
            table.verticalHeader().setMinimumSectionSize(WIDE_ROW_HEIGHT)
            self.delegate = RowDelegate(self.window, text, table)
            for column in range(COLUMN_COUNT):
                table.setItemDelegateForColumn(column, self.delegate)
            select_all = self.select_all
            select_all.setParent(header.viewport())
            view = self

            class Filter(QtCore.QObject):
                def eventFilter(self, watched, event):
                    kind = event.type()
                    try:
                        if watched is table.viewport() and kind == QtCore.QEvent.Type.Resize:
                            QtCore.QTimer.singleShot(0, table, view.relayout)
                        elif watched is table.viewport() and kind in (
                            QtCore.QEvent.Type.MouseMove, QtCore.QEvent.Type.Leave,
                        ):
                            view.track_hover(event, kind)
                        elif watched is header.viewport() and kind in (
                            QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show,
                        ):
                            view.place_select_all()
                    except RuntimeError:
                        pass  # the table is being destroyed
                    return False

            table.setMouseTracking(True)
            self._filter = Filter(table)
            table.viewport().installEventFilter(self._filter)
            header.viewport().installEventFilter(self._filter)
            header.sectionResized.connect(lambda *_args: self.place_select_all())
            header.geometriesChanged.connect(self.place_select_all)
            select_all.show()
            self.place_select_all()

        def track_hover(self, event, kind):
            """Remember the hovered run so its whole row, not one cell, is highlighted."""
            viewport = self.table.viewport()
            if kind == QtCore.QEvent.Type.Leave:
                # Entering a cell widget (button) also leaves the viewport.
                inside = viewport.rect().contains(viewport.mapFromGlobal(QtGui.QCursor.pos()))
                row = history_state(self.window).hover_row if inside else -1
            else:
                row = self.table.rowAt(int(event.position().y()))
            state = history_state(self.window)
            if row != state.hover_row:
                state.hover_row = row
                viewport.update()

        def place_select_all(self):
            try:
                header = self.table.horizontalHeader()
                header.viewport()
            except RuntimeError:
                return  # the window is being destroyed

            width = header.sectionSize(COL_CHECK)
            x = header.sectionViewportPosition(COL_CHECK) + (width - self.select_all.width()) // 2
            y = max(0, (header.height() - self.select_all.height()) // 2)
            self.select_all.move(x, y)
            self.select_all.raise_()

        # -- sizing ---------------------------------------------------------
        def primary_width(self) -> int:
            """Width of the widest primary label (Resume / Open report) in this language."""
            probe = QtWidgets.QPushButton(self.table)
            probe.setProperty("historyPrimary", True)
            probe.setStyleSheet(self._primary_style())
            probe.setIcon(self._icon("play", self._accent()))
            width = 0
            for key in ("resume", "open_report"):
                probe.setText(self.text[key])
                probe.ensurePolished()
                width = max(width, probe.sizeHint().width())
            probe.deleteLater()
            return width

        def status_width(self) -> int:
            """Column width that leaves every listed status label its full text."""
            table = self.table
            font = QtGui.QFont(table.font())
            font.setBold(True)
            metrics = QtGui.QFontMetrics(font)
            widest = max(
                (
                    metrics.horizontalAdvance(item.text())
                    for index in range(table.rowCount())
                    if (item := table.item(index, COL_STATUS)) is not None
                ),
                default=0,
            )
            # 12 = the delegate's 6 px margin on each side of the cell.
            return max(STATUS_WIDTH, widest + CHIP_PAD + CHIP_ICON_ROOM + 12 + 2)

        def relayout(self):
            """Apply the compact/wide column set and re-fit every expanded panel."""
            table = self.table
            if table is None:
                return
            state = history_state(self.window)
            width = table.viewport().width()
            if width <= 0:
                width = table.width()
            # Wide layout only when the name column keeps a usable width.
            action_width = (state.primary_width or self.primary_width()) + 24
            status_width = self.status_width()
            fixed = 44 + 28 + status_width + action_width + 48
            compact = width <= COMPACT_WIDTH or width < fixed + RESULT_MIN + NAME_MIN
            changed = compact != state.compact
            state.compact = compact
            for column in (COL_STATUS, COL_RESULT):
                table.setColumnHidden(column, compact)
            item = table.horizontalHeaderItem(COL_NAME)
            if item is not None:
                item.setText(
                    self.text["select_all"] if compact
                    else self.text["history_paper"]
                )
            row_height = COMPACT_ROW_HEIGHT if compact else WIDE_ROW_HEIGHT
            # Tighter fixed columns on small screens leave the chip its full text.
            for column, wide, narrow in (
                (COL_CHECK, 44, 32), (COL_CHEVRON, 28, 20), (COL_MORE, 48, 32),
            ):
                table.setColumnWidth(column, narrow if compact else wide)
            table.setColumnWidth(
                COL_ACTION, (state.primary_width or self.primary_width()) + (8 if compact else 24),
            )
            if not compact:
                table.setColumnWidth(COL_STATUS, status_width)
                table.setColumnWidth(
                    COL_RESULT, max(RESULT_MIN, min(RESULT_MAX, int((width - fixed) * 0.38))),
                )
            table.verticalHeader().setDefaultSectionSize(row_height)
            table.verticalHeader().setMinimumSectionSize(min(row_height, 24))
            align = QtCore.Qt.AlignmentFlag
            for index in range(table.rowCount()):
                panel = table.cellWidget(index, COL_CHECK)
                if panel is not None and panel.objectName() == "historyDetail":
                    table.setRowHeight(index, panel.reflow(table.viewport().width()))
                else:
                    table.setRowHeight(index, row_height)
                    # Small screens: the menu stays top-right, the action bottom-right.
                    for column, placed, margins in (
                        (COL_ACTION, align.AlignRight | align.AlignBottom, (0, 0, 0, 12)),
                        (COL_MORE, align.AlignHCenter | align.AlignTop, (0, 10, 0, 0)),
                    ):
                        host = table.cellWidget(index, column)
                        if host is not None and column == COL_ACTION:
                            # Small screens print the name over this column too.
                            name_item = table.item(index, COL_NAME)
                            status_item = table.item(index, COL_STATUS)
                            host.setToolTip(
                                f"{name_item.text()}\n{status_item.text()}"
                                if compact and name_item and status_item else ""
                            )
                        if host is not None and host.layout() is not None:
                            host.layout().setAlignment(placed if compact else align.AlignCenter)
                            host.layout().setContentsMargins(*(margins if compact else (0, 0, 0, 0)))
            if changed:
                table.viewport().update()
            self.place_select_all()

        # -- styling helpers ------------------------------------------------
        def _dark(self):
            return bool(getattr(self.window, "_dark", False))

        def _accent(self):
            return "#7ab4ff" if self._dark() else "#175fe6"

        def _icon(self, key, color):
            from ..presentation.library_history import _atlas_icon

            return _atlas_icon(QtCore, QtGui, key, self.window, color=color)

        def _primary_style(self):
            dark = self._dark()
            surface, line, ink, hover = (
                ("#182330", "#5d718c", "#e6edf6", "#223b59") if dark
                else ("#ffffff", "#9fb1cf", "#11183c", "#edf4ff")
            )
            return (
                f"QPushButton {{ background: {surface}; color: {ink}; border: 1px solid {line};"
                " border-radius: 6px; padding: 0 12px; font-weight: 600; text-align: left; }"
                f"QPushButton:hover {{ background: {hover}; }}"
                f"QPushButton:disabled {{ color: {'#7d8ca3' if dark else '#8795a8'}; }}"
            )

        def _more_style(self):
            dark = self._dark()
            return (
                f"QPushButton {{ background: transparent; border: 0; border-radius: 6px; padding: 0;"
                f" font-size: 22px; font-weight: 700; color: {'#e6edf6' if dark else '#11183c'}; }}"
                f"QPushButton:hover {{ background: {'#223b59' if dark else '#e3efff'}; }}"
            )

        def month_abbrev(self, month: int) -> str:
            language = getattr(self.window, "_language", "en")
            return QtCore.QLocale(language).monthName(month, QtCore.QLocale.FormatType.ShortFormat).rstrip(".")

        # -- row population ---------------------------------------------------
        def populate(self, table_row: int, row: Mapping[str, Any], *, name: str, result: str):
            table = self.table
            text = self.text
            status_label, kind = history_status(row, text)
            fg, _bg = history_status_colors(kind, self._dark())
            when = format_history_timestamp(row.get("updated_at"), text, self.month_abbrev)
            specs = (
                (COL_CHEVRON, ""), (COL_NAME, name), (COL_STATUS, status_label), (COL_RESULT, result),
            )
            for column, value in specs:
                item = QtWidgets.QTableWidgetItem(str(value))
                item.setData(QtCore.Qt.ItemDataRole.UserRole, dict(row))
                item.setData(QtCore.Qt.ItemDataRole.UserRole + 2, when)
                item.setData(QtCore.Qt.ItemDataRole.UserRole + 3, kind)
                item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                if column == COL_STATUS:
                    item.setForeground(QtGui.QBrush(QtGui.QColor(fg)))
                if column in (COL_NAME, COL_STATUS, COL_RESULT):
                    item.setToolTip(str(value))
                if column == COL_CHEVRON:
                    item.setToolTip(text["history_expand_row"])
                table.setItem(table_row, column, item)
            for column in (COL_ACTION, COL_MORE):
                item = QtWidgets.QTableWidgetItem()
                item.setData(QtCore.Qt.ItemDataRole.UserRole, dict(row))
                item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable)
                table.setItem(table_row, column, item)
            self._install_action_widgets(table_row, row)

        def _install_action_widgets(self, table_row, row):
            table = self.table
            text = self.text
            primary = history_primary_action(self.window, row)
            host = QtWidgets.QWidget()
            # Scoped to the host: an unscoped rule also reaches the row menu
            # popup (a descendant), which then paints no background.
            host.setObjectName("historyActionHost")
            host.setStyleSheet("QWidget#historyActionHost { background: transparent; }")
            layout = QtWidgets.QHBoxLayout(host)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            if primary is not None:
                kind, enabled = primary
                label_key = "open_report" if kind == "report" else "resume"
                button = QtWidgets.QPushButton(text[label_key], host)
                button.setProperty("historyPrimary", True)
                button.setProperty("historyPrimaryKind", kind)
                button.setObjectName("historyRowPrimary")
                button.setFixedHeight(32)
                button.setStyleSheet(self._primary_style())
                button.setIcon(self._icon("hist-file-text" if kind == "report" else "play", self._accent()))
                button.setIconSize(QtCore.QSize(16, 16))
                button.setEnabled(enabled)
                run_dir = str(row.get("run_dir") or "")
                button.clicked.connect(lambda _checked=False, run_dir=run_dir, kind=kind: self.activate(run_dir, kind))
                layout.addWidget(button)
            table.setCellWidget(table_row, COL_ACTION, host)
            more_host = QtWidgets.QWidget()
            more_host.setObjectName("historyActionHost")
            more_host.setStyleSheet("QWidget#historyActionHost { background: transparent; }")
            more_layout = QtWidgets.QHBoxLayout(more_host)
            more_layout.setContentsMargins(0, 0, 0, 0)
            more_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            if row.get("available", True) is True or row.get("run_dir"):
                more = QtWidgets.QPushButton("⋯", more_host)
                more.setObjectName("historyRowMore")
                more.setFixedSize(32, 32)
                more.setStyleSheet(self._more_style())
                more.setToolTip(text["history_more_actions"])
                more.setAccessibleName(text["history_more_actions"])
                run_dir = str(row.get("run_dir") or "")
                more.clicked.connect(lambda _checked=False, run_dir=run_dir, more=more: self.open_menu(run_dir, more))
                more_layout.addWidget(more)
            table.setCellWidget(table_row, COL_MORE, more_host)

        def apply_style(self):
            """Cells draw their own padding; keep only the separator between runs."""
            line = "#34455b" if self._dark() else "#d1def2"
            sheet = (
                "QTableWidget#historyTable::item { padding: 0px; border: 0;"
                f" border-bottom: 1px solid {line}; }}"
            )
            if self.table.styleSheet() != sheet:
                self.table.setStyleSheet(sheet)

        def apply_primary_width(self):
            self.apply_style()
            state = history_state(self.window)
            width = self.primary_width()
            state.primary_width = width
            self.table.setColumnWidth(COL_ACTION, width + (8 if history_state(self.window).compact else 24))
            for index in range(self.table.rowCount()):
                host = self.table.cellWidget(index, COL_ACTION)
                if host is None:
                    continue
                for button in host.findChildren(QtWidgets.QPushButton):
                    button.setFixedWidth(width)

        # -- actions ------------------------------------------------------------
        def _row_by_run_dir(self, run_dir):
            for row in self.window._history_rows:
                if str(row.get("run_dir") or "") == run_dir:
                    return row
            return None

        def target(self, run_dir: str):
            """Make ``run_dir`` the one run every History action applies to."""
            window = self.window
            state = history_state(window)
            state.target = None
            for index in range(self.table.rowCount()):
                item = self.table.item(index, COL_CHECK)
                payload = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None
                if isinstance(payload, Mapping) and str(payload.get("run_dir") or "") == run_dir:
                    self.table.selectRow(index)
                    break
            state.target = run_dir
            window._update_history_actions()

        def activate(self, run_dir: str, kind: str):
            window = self.window
            self.target(run_dir)
            button = getattr(window, PRIMARY_BUTTONS.get(kind) or LINK_BUTTONS[kind])
            if button.isEnabled():
                button.click()
            self.release_target(run_dir)

        def release_target(self, run_dir: str):
            """Stop targeting ``run_dir`` once its action ran, so the bar follows the checks."""
            window = self.window
            state = history_state(window)
            if state.target == run_dir:
                state.target = None
                window._update_history_actions()

        def open_menu(self, run_dir: str, anchor):
            window = self.window
            text = self.text
            row = self._row_by_run_dir(run_dir)
            self.target(run_dir)
            primary = history_primary_action(window, row)
            entries = []
            if primary is None or primary[0] != "report":
                entries.append(("report", window.history_open_report_button, False))
            entries += [
                ("regenerate", window.history_report_button, False),
                ("verify", window.history_verify_fork_button, False),
                ("export", window.history_export_report_button, False),
                ("delete", window.history_delete_run_button, True),
            ]
            previous = history_state(window).menu
            if previous is not None and isValid(previous):
                previous.deleteLater()  # A closed popup would stay until the table is rebuilt.
            menu = QtWidgets.QMenu(anchor)
            menu.setObjectName("historyRowMenu")
            chosen = []
            menu.triggered.connect(lambda _action: chosen.append(True))

            def release_target():
                # Closed without an action: the run must not stay the action target.
                state = history_state(window)
                if not chosen and state.target == run_dir:
                    state.target = None
                    window._update_history_actions()

            menu.aboutToHide.connect(lambda: QtCore.QTimer.singleShot(0, window, release_target))
            danger_added = False
            for key, button, danger in entries:
                if not button.isEnabled():
                    continue
                if danger and menu.actions():
                    menu.addSeparator()
                label = text["open_report"] if key == "report" else button.text()
                dark = self._dark()
                color = (
                    ("#ff9e99" if dark else "#cf3030") if danger
                    else ("#c4d0e2" if dark else "#2f3b57")
                )
                action = menu.addAction(self._icon(MENU_ICONS[key], color), label)
                action.setData(key)
                action.triggered.connect(
                    lambda _checked=False, button=button: (button.click(), self.release_target(run_dir))
                )
                if danger:
                    danger_added = True
                    action.setProperty("danger", True)
            if danger_added:
                dark = self._dark()
                menu.setStyleSheet(
                    "QMenu::item[danger=\"true\"] { color: %s; }" % ("#ff9e99" if dark else "#cf3030")
                )
            history_state(window).menu = menu
            if not menu.actions():
                return
            menu.popup(anchor.mapToGlobal(QtCore.QPoint(0, anchor.height())))

        def toggle(self, run_dir: str):
            expanded = history_state(self.window).expanded
            if run_dir in expanded:
                expanded.discard(run_dir)
            else:
                expanded.add(run_dir)
            self.rebuild_details()

        # -- expansion ------------------------------------------------------------
        def remove_details(self):
            table = self.table
            for index in range(table.rowCount() - 1, -1, -1):
                widget = table.cellWidget(index, COL_CHECK)
                if widget is not None and widget.objectName() == "historyDetail":
                    table.removeCellWidget(index, COL_CHECK)
                    table.setSpan(index, COL_CHECK, 1, 1)
                    table.removeRow(index)

        def rebuild_details(self):
            """Insert a detail row under every expanded run (and drop stale ones)."""
            table = self.table
            window = self.window
            state = history_state(window)
            blocked = table.blockSignals(True)
            try:
                self.remove_details()
                live = set()
                index = 0
                while index < table.rowCount():
                    item = table.item(index, COL_CHECK)
                    payload = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None
                    run_dir = str(payload.get("run_dir") or "") if isinstance(payload, Mapping) else ""
                    if run_dir and run_dir in state.expanded:
                        live.add(run_dir)
                        table.insertRow(index + 1)
                        panel = build_history_detail_panel(
                            window, QtCore, QtGui, QtWidgets, payload, self.text,
                            dark=self._dark(),
                            on_link=lambda kind, run_dir=run_dir: self.activate(run_dir, kind),
                            icon_factory=lambda key, color: self._icon(key, color),
                        )
                        panel.setAutoFillBackground(True)
                        for kind, button in panel._links:
                            button.setEnabled(history_link_enabled(window, payload, kind))
                        table.setSpan(index + 1, COL_CHECK, 1, COLUMN_COUNT)
                        table.setCellWidget(index + 1, COL_CHECK, panel)
                        table.setRowHeight(index + 1, panel.reflow(table.viewport().width()))
                        index += 1
                    index += 1
            finally:
                table.blockSignals(blocked)
            table.viewport().update()
            # A fresh panel reports its margins only until Qt has processed its show and
            # layout events: measure again once they ran so the row is not left clipped.
            QtCore.QTimer.singleShot(0, table, self.relayout)

        def refresh_state(self):
            """Re-evaluate enabled state of row buttons and links after a state change."""
            table = self.table
            window = self.window
            if table is None:
                return
            for index in range(table.rowCount()):
                item = table.item(index, COL_CHECK)
                payload = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None
                if isinstance(payload, Mapping):
                    host = table.cellWidget(index, COL_ACTION)
                    primary = history_primary_action(window, payload)
                    if host is not None and primary is not None:
                        for button in host.findChildren(QtWidgets.QPushButton):
                            button.setEnabled(primary[1])
                    continue
                panel = table.cellWidget(index, COL_CHECK)
                if panel is not None and panel.objectName() == "historyDetail":
                    for kind, button in panel._links:
                        button.setEnabled(history_link_enabled(window, panel.row, kind))

    return HistoryRowsView
