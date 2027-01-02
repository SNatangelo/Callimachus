"""Library cache page rendering, filtering and row selection for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.infra.platforms.paths.windows import physical_path

from core.app.desktop import cache_row_matches_query
from core.gui.presentation.library_rows import (
    MISSING, build_library_detail, format_library_date, library_meta_line,
)


def cache_row_key(row: Mapping[str, Any]) -> str:
    return str(
        row.get("work_id") or row.get("parsed_text_id")
        or row.get("ref_id") or row.get("title")
        or row.get("paper") or id(row)
    )


@lru_cache(maxsize=None)
def _librarypagecontroller_class(QtCore, QtWidgets):
    from PySide6 import QtGui

    class LibraryPageController:
        def __init__(self, window, *, cache_page_loader, text):
            self.window = window
            self.cache_page_loader = cache_page_loader
            self.text = text

        def _reset_cache_page(self, *_args):
            window = self.window
            cache_page_loader = self.cache_page_loader
            if cache_page_loader is not None:
                window._invalidate_load("cache_page")
                window._cache_rows = []
                window._cache_visible_count = 0
                window._atlas_cache_total = 0
                window._request_inventory_page("cache")
                return
            window._cache_visible_count = window._page_batch_size(window.cache_table)
            window._render_cache()

        def _refresh_cache_after_mutation(self):
            window = self.window
            cache_page_loader = self.cache_page_loader
            if window._background_loading and cache_page_loader is not None:
                window._reset_cache_page()
            window._refresh_static_tabs()

        def _show_more_cache(self):
            window = self.window
            cache_page_loader = self.cache_page_loader
            if cache_page_loader is not None:
                window._request_inventory_page("cache")
                return
            window._cache_visible_count += window._page_batch_size(window.cache_table)
            window._render_cache()

        def _apply_cache_rows(self, cache_payload):
            window = self.window
            text = self.text
            if isinstance(cache_payload, Mapping):
                window._cache_rows = list(cache_payload.get("items") or ())
            else:
                window._cache_rows = list(cache_payload)
            current_cache_keys = {
                window._cache_row_key(row) for row in window._cache_rows
                if isinstance(row, Mapping)
            }
            window._cache_checked_keys.intersection_update(current_cache_keys)
            fulltext_count = sum(
                1 for row in window._cache_rows
                if (row.get("tier") or row.get("availability")) == "fulltext"
            )
            abstract_count = sum(
                1 for row in window._cache_rows
                if (row.get("tier") or row.get("availability")) == "abstract"
            )
            total_chars = sum(
                int(content.get("char_count") or 0)
                for row in window._cache_rows
                for content in row.get("contents") or ()
            )
            window.cache_summary.setText(
                f"{len(window._cache_rows)} · {text['fulltext']} {fulltext_count} · "
                f"{text['abstract']} {abstract_count} · "
                f"{total_chars:,} {text['characters']}"
            )
            window._render_cache()

        def _render_cache(self):
            window = self.window
            cache_page_loader = self.cache_page_loader
            text = self.text
            query = window.cache_search.text().casefold().strip()
            selected = window.cache_filter.currentText()
            selected_key = {
                text["all"]: "",
                text["fulltext"]: "fulltext",
                text["abstract"]: "abstract",
                text["no_text"]: "none",
            }.get(selected, "")
            rows = [
                row
                for row in getattr(window, "_cache_rows", [])
                if cache_row_matches_query(row, query)
                and (
                    not selected_key
                    or str(row.get("tier") or row.get("availability") or "").lower()
                    == selected_key
                )
            ]
            window._cache_filtered_rows = rows
            if window._cache_visible_count <= 0:
                window._cache_visible_count = window._page_batch_size(window.cache_table)
            pending = window._library_import_rows
            if cache_page_loader is not None and not pending:
                # Selection acts on loaded rows, so each one must be shown, also
                # after an import has shrunk the count for its placeholders.
                window._cache_visible_count = max(window._cache_visible_count, len(rows))
            window.cache_more_button.setVisible(
                len(window._cache_rows) < window._atlas_cache_total if cache_page_loader is not None
                else len(pending) + len(rows) > window._cache_visible_count)
            window.cache_table.blockSignals(True)
            window.cache_table.clearSelection()
            window._library_skeleton_effects.clear()
            for index in range(window.cache_table.rowCount()):
                for column in (0, 3, 4):
                    self._drop_cell_widget(index, column)
            window.cache_table.clearSpans()
            window._library_detail_row = None
            window.cache_table.setRowCount(min(len(pending) + len(rows), window._cache_visible_count))
            dark = bool(getattr(window, "_dark", False))
            muted = QtGui.QColor("#9faec4" if dark else "#66769c")
            for index, row in enumerate(pending[:window._cache_visible_count]):
                filename = Path(row["file"]).name
                stage = row["stage"]
                for column, value in enumerate(("", filename, text[f"library_activity_{stage}"], "", "")):
                    item = QtWidgets.QTableWidgetItem(value)
                    item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
                    item.setToolTip(value if column == 2 else row["file"])
                    window.cache_table.setItem(index, column, item)
                if stage != "processed":
                    holder = QtWidgets.QWidget(window.cache_table)
                    holder.setObjectName("libraryLoadingCell")
                    holder_layout = QtWidgets.QHBoxLayout(holder)
                    holder_layout.setContentsMargins(8, 0, 8, 0)
                    bar = QtWidgets.QFrame(holder)
                    bar.setObjectName("libraryImportSkeletonBar")
                    bar.setFixedSize(100, 8)
                    holder_layout.addWidget(bar)
                    holder_layout.addStretch()
                    effect = QtWidgets.QGraphicsOpacityEffect(holder)
                    holder.setGraphicsEffect(effect)
                    window._library_skeleton_effects.append(effect)
                    window.cache_table.setCellWidget(index, 3, holder)
            for index, row in enumerate(rows[:max(0, window._cache_visible_count - len(pending))], len(pending)):
                raw_availability = str(
                    row.get("tier") or row.get("availability") or "none"
                ).lower()
                availability = {
                    "fulltext": text["fulltext"],
                    "abstract": text["abstract"],
                    "none": text["no_text"],
                }.get(raw_availability, raw_availability)
                key = window._cache_row_key(row)
                select_item = QtWidgets.QTableWidgetItem()
                select_item.setData(QtCore.Qt.ItemDataRole.UserRole, dict(row))
                select_item.setFlags(
                    QtCore.Qt.ItemFlag.ItemIsEnabled
                    | QtCore.Qt.ItemFlag.ItemIsUserCheckable
                )
                select_item.setCheckState(
                    QtCore.Qt.CheckState.Checked if key in window._cache_checked_keys
                    else QtCore.Qt.CheckState.Unchecked
                )
                window.cache_table.setItem(index, 0, select_item)
                stamp = row.get("updated_at") or row.get("updated")
                values = (
                    row.get("title") or row.get("paper") or row.get("raw_entry") or text["unavailable"],
                    availability + (" · " + text["library_original"] if row.get("original_available") else ""),
                    format_library_date(stamp, text),
                    "",
                )
                for column, value in enumerate(values, 1):
                    item = QtWidgets.QTableWidgetItem(str(value))
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, dict(row))
                    if column == 1:
                        title_tip = str(value)
                        meta = library_meta_line(row)
                        item.setToolTip(title_tip + ("\n" + meta if meta else ""))
                    if column == 2 and raw_availability == "abstract":
                        item.setToolTip(text["abstract_retry_tip"])
                    elif column == 3:
                        item.setToolTip(str(stamp) if stamp else "")
                        if value == MISSING:
                            item.setForeground(muted)
                    window.cache_table.setItem(index, column, item)
                self._install_row_more_button(index, row)
            window.cache_table.blockSignals(False)
            self._reopen_library_detail()
            window._sync_cache_select_all()
            if "cache_page" not in window._loading_kinds or window.cache_table.rowCount():
                window.cache_stack.setCurrentIndex(0 if window.cache_table.rowCount() else 2)
            window._refresh_collection_presentation()

        def _drop_cell_widget(self, table_row: int, column: int):
            """Remove a cell widget now; Qt only deletes it later, so hide it first."""
            table = self.window.cache_table
            widget = table.cellWidget(table_row, column)
            if widget is not None:
                widget.hide()
                table.removeCellWidget(table_row, column)

        def _install_row_more_button(self, table_row: int, row):
            window = self.window
            text = self.text
            from ..presentation.library_history import _atlas_icon
            button = QtWidgets.QToolButton(window.cache_table)
            button.setObjectName("libraryRowMore")
            button.setProperty("atlasIcon", "dots")
            button.setAutoRaise(True)
            button.setFixedSize(32, 32)
            button.setIconSize(QtCore.QSize(22, 22))
            button.setIcon(_atlas_icon(
                QtCore, QtGui, "dots", window,
                color="#9faec4" if getattr(window, "_dark", False) else "#2f3b57",
            ))
            button.setToolTip(text.get("library_row_more", "More actions"))
            button.setAccessibleName(text.get("library_row_more", "More actions"))
            button.clicked.connect(
                lambda _checked=False, target=dict(row), anchor=button:
                window._library_operations_controller._library_show_row_menu(target, anchor)
            )
            holder = QtWidgets.QWidget(window.cache_table)
            holder.setObjectName("libraryRowMoreCell")
            holder_layout = QtWidgets.QHBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 4, 0)
            holder_layout.addWidget(button, 0, QtCore.Qt.AlignmentFlag.AlignCenter)
            window.cache_table.setCellWidget(table_row, 4, holder)

        def _open_url(self, target: str, *, local: bool = False):
            if local:
                url = QtCore.QUrl.fromLocalFile(str(physical_path(Path(target))))
            else:
                url = QtCore.QUrl(target)
            return QtGui.QDesktopServices.openUrl(url)

        def _library_detail_marker(self, table_row: int) -> bool:
            item = self.window.cache_table.item(table_row, 0)
            return bool(item is not None and item.data(QtCore.Qt.ItemDataRole.UserRole + 2))

        def _library_row_clicked(self, table_row: int, column: int):
            """A click on the paper, text or date opens (or closes) the row."""
            if column not in (1, 2, 3) or self._library_detail_marker(table_row):
                return
            item = self.window.cache_table.item(table_row, 1)
            row = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None
            if isinstance(row, Mapping):
                self._toggle_library_row(self.window._cache_row_key(row))

        def _toggle_library_row(self, key: str):
            window = self.window
            was_open = getattr(window, "_library_open_key", None) == key
            self._close_library_detail()
            if not was_open:
                self._open_library_detail(key)
            window.cache_table.viewport().update()

        def _close_library_detail(self):
            window = self.window
            table = window.cache_table
            detail_row = getattr(window, "_library_detail_row", None)
            if detail_row is not None and detail_row < table.rowCount():
                self._drop_cell_widget(detail_row, 0)
                table.setSpan(detail_row, 0, 1, 1)
                table.removeRow(detail_row)
            window._library_detail_row = None
            window._library_open_key = None

        def _open_library_detail(self, key: str) -> bool:
            """Build the detail for a row that is still on the page; else discard."""
            window = self.window
            table = window.cache_table
            row = next(
                (candidate for candidate in getattr(window, "_cache_filtered_rows", ())
                 if window._cache_row_key(candidate) == key),
                None,
            )
            table_row = None
            for index in range(table.rowCount()):
                item = table.item(index, 1)
                payload = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None
                if isinstance(payload, Mapping) and window._cache_row_key(payload) == key \
                        and not self._library_detail_marker(index):
                    table_row = index
                    break
            if row is None or table_row is None:
                window._library_open_key = None
                return False
            detail = build_library_detail(
                window, row, self.text, QtCore, QtGui, QtWidgets,
                open_url=self._open_url, parent=table,
            )
            table.blockSignals(True)
            table.insertRow(table_row + 1)
            marker = QtWidgets.QTableWidgetItem("")
            marker.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
            marker.setData(QtCore.Qt.ItemDataRole.UserRole + 2, True)
            table.setItem(table_row + 1, 0, marker)
            table.setSpan(table_row + 1, 0, 1, table.columnCount())
            table.setCellWidget(table_row + 1, 0, detail)
            table.blockSignals(False)
            window._library_open_key = key
            window._library_detail_row = table_row + 1
            self._sync_library_detail_height()
            return True

        def _reopen_library_detail(self):
            key = getattr(self.window, "_library_open_key", None)
            if key is not None:
                self._open_library_detail(key)

        def _sync_library_detail_height(self):
            window = self.window
            table = window.cache_table
            detail_row = getattr(window, "_library_detail_row", None)
            if detail_row is None or detail_row >= table.rowCount():
                return
            detail = table.cellWidget(detail_row, 0)
            if detail is None:
                return
            width = max(1, table.viewport().width())
            table.setRowHeight(detail_row, detail.height_for_width(width) + 4)

        def _checked_cache_rows(self) -> list[Mapping[str, Any]]:
            window = self.window
            return [
                row for row in getattr(window, "_cache_filtered_rows", [])
                if window._cache_row_key(row) in window._cache_checked_keys
            ]

        def _cache_delete_targets(self) -> list[Mapping[str, Any]]:
            window = self.window
            checked = window._checked_cache_rows()
            if checked:
                return checked
            selected = window.cache_table.selectionModel().selectedRows(1)
            if len(selected) != 1:
                return []
            row = selected[0].data(QtCore.Qt.ItemDataRole.UserRole)
            return [row] if isinstance(row, Mapping) else []

        def _cache_item_changed(self, item):
            window = self.window
            if item.column() != 0:
                return
            row = item.data(QtCore.Qt.ItemDataRole.UserRole)
            if not isinstance(row, Mapping):
                return
            key = window._cache_row_key(row)
            if item.checkState() == QtCore.Qt.CheckState.Checked:
                window._cache_checked_keys.add(key)
            else:
                window._cache_checked_keys.discard(key)
            window._sync_cache_select_all()

        def _remember_cache_checkbox_state(self, table_row: int, column: int):
            window = self.window
            item = window.cache_table.item(table_row, column)
            window._cache_checkbox_pressed_state = (
                table_row,
                item.checkState() if column == 0 and item is not None else None,
            )

        def _toggle_cache_checkbox_cell(self, table_row: int, column: int):
            window = self.window
            if column != 0:
                return
            item = window.cache_table.item(table_row, column)
            if (
                item is None
                or not item.flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable
            ):
                return
            pressed = window._cache_checkbox_pressed_state
            window._cache_checkbox_pressed_state = None
            if pressed == (table_row, item.checkState()):
                item.setCheckState(
                    QtCore.Qt.CheckState.Unchecked
                    if item.checkState() == QtCore.Qt.CheckState.Checked
                    else QtCore.Qt.CheckState.Checked
                )

        def _set_all_cache_checked(self, state):
            window = self.window
            if state == QtCore.Qt.CheckState.PartiallyChecked:
                # A tri-state click from "none" lands here: it means select all.
                if window._checked_cache_rows():
                    window._sync_cache_select_all()
                    return
                state = QtCore.Qt.CheckState.Checked
            checked = state == QtCore.Qt.CheckState.Checked
            window.cache_table.blockSignals(True)
            for row in window._cache_filtered_rows:
                key = window._cache_row_key(row)
                if checked:
                    window._cache_checked_keys.add(key)
                else:
                    window._cache_checked_keys.discard(key)
            for index in range(window.cache_table.rowCount()):
                item = window.cache_table.item(index, 0)
                if item is not None and item.flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable:
                    item.setCheckState(QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked)
            window.cache_table.blockSignals(False)
            window._sync_cache_select_all()

        def _sync_cache_select_all(self):
            window = self.window
            text = self.text
            filtered = getattr(window, "_cache_filtered_rows", [])
            total = len(filtered)
            checked = sum(1 for row in filtered if window._cache_row_key(row) in window._cache_checked_keys)
            window.cache_select_all.blockSignals(True)
            window.cache_select_all.setTristate(False)
            window.cache_select_all.setCheckState(
                QtCore.Qt.CheckState.Checked if total and checked == total
                else QtCore.Qt.CheckState.PartiallyChecked if checked
                else QtCore.Qt.CheckState.Unchecked
            )
            window.cache_select_all.blockSignals(False)
            bar = getattr(window, "_atlas_library_selection_bar", None)
            if bar is not None:
                window._atlas_library_selected_label.setText(
                    text["library_selected_count"].format(count=checked)
                )
                from ..presentation.library_history import refresh_selection_box
                refresh_selection_box(window, QtCore, QtGui, full=bool(total and checked == total))
                bar.setVisible(checked > 0)
                window._atlas_library_selection_export.setEnabled(checked > 0)
            targets = window._cache_delete_targets()
            window.cache_delete_button.setEnabled(bool(targets))
            window.cache_delete_button.setToolTip(
                text["delete_selected"] if targets else text["library_select_for_delete"]
            )

    return LibraryPageController


def build_library_page_controller(window, QtCore, QtWidgets, **dependencies):
    return _librarypagecontroller_class(QtCore, QtWidgets)(window, **dependencies)
