# core/gui/guided/source_table_filters.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch source table and filters (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from ..sources.filter_menu import refresh_checkbox_source_menu, set_source_filter_count
from .theme import (
    _STATUS_FALLBACK_ICON,
    _STATUS_ICONS,
    _identity_review_colors,
    _muted_foreground,
    _status_color_tone,
    _status_foregrounds,
    _status_tone_role,
)


@lru_cache(maxsize=None)
def build_source_table_filters_controller(QtCore, QtGui, QtWidgets, badge_tone_role, badge_dark_role, pdf_icon):
    class SourceTableFiltersController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def set_source_hover_row(self, row: int):
            window = self._window
            delegate = window._source_row_delegate
            if delegate.hover_row != row:
                delegate.hover_row = row
                window.table.viewport().update()

        def render_rows(self, select_ref_id: str | None = None):
            window = self._window
            labels = self._labels
            staged_tiers = window._readable_staged_tiers()
            overview_data = (
                window._model.overview(staged_tiers=staged_tiers)
                if window._uses_overview else None
            )
            if overview_data is not None:
                window._overview_suspect_refs = set(
                    overview_data.get("suspect_refs", ())
                )
                window._overview_warning_refs = set(
                    overview_data.get("warning_refs", ())
                )
            rows = window._model.rows(staged_tiers=staged_tiers)
            window._update_guided_filter_counts(rows)
            window.source_count_label.setText(
                labels["guided_fetch_source_count"].format(count=len(rows))
            )
            queued_ocr = window._model.ocr_entries()
            ocr_by_ref: dict[str, list[dict[str, Any]]] = {}
            for scan in queued_ocr:
                if scan["ref_id"] not in window._queued_sources:
                    ocr_by_ref.setdefault(scan["ref_id"], []).append(scan)
            colors = _status_foregrounds(dark=window._dark_theme)
            warning_background, warning_text, _ = _identity_review_colors(dark=window._dark_theme)
            window._source_selection_refresh = window._uses_overview
            window.table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                pending_identity = window._model.identity_review(row.ref_id) is not None
                ocr_state = window._ocr_row_status.get(row.ref_id, {})
                ocr_status = ocr_state.get("status")
                if not ocr_status and row.ref_id in window._staged_ocr_refs:
                    ocr_status = "pending"
                if not ocr_status and ocr_by_ref.get(row.ref_id):
                    statuses = {scan["status"] for scan in ocr_by_ref[row.ref_id]}
                    ocr_status = next(
                        status for status in ("done", "failed", "pending")
                        if status in statuses
                    )
                ocr_label = {
                    "pending": labels["ocr_pending"],
                    "queued": labels["ocr_queued"],
                    "running": labels["ocr_running"],
                    "done": labels["ocr_done"],
                    "failed": labels["ocr_failed"],
                }.get(ocr_status, "")
                ocr_tooltip = str(ocr_state.get("reason") or "")
                if not ocr_tooltip and ocr_by_ref.get(row.ref_id):
                    ocr_tooltip = ocr_by_ref[row.ref_id][0]["reason"]
                source_mutation = window._source_mutation_for_ref(row.ref_id)
                source_mutation_label = ""
                if source_mutation is not None:
                    source_mutation_label = labels[
                        "guided_fetch_withdrawing_answer"
                        if source_mutation.get("action") == "withdraw"
                        else "guided_fetch_source_saving"
                        if source_mutation.get("action") == "stage"
                        and source_mutation is window._source_mutation_active_request
                        else "guided_fetch_source_save_queued"
                        if source_mutation.get("action") == "stage"
                        else "guided_fetch_source_discarding"
                        if source_mutation is window._source_mutation_active_request
                        else "guided_fetch_source_discard_queued"
                    ]
                status_text = (
                    labels.get(row.status, row.status_label)
                    if row.status in {"fulltext", "abstract"}
                    else row.status_label.replace(" · ", "\n", 1)
                )
                if row.status == "none" and row.status_color == "blue":
                    status_text = labels["guided_fetch_status_known_no_text"]
                elif row.status == "none" and row.status_color == "neutral":
                    status_text = labels["guided_fetch_status_identity_uncertain"]
                if source_mutation_label:
                    status_text += f"\n{source_mutation_label}"
                staged_tier = staged_tiers.get(row.ref_id)
                status_tooltip = (
                    labels["guided_fetch_staged_tier_detail"].format(tier=labels[staged_tier])
                    if staged_tier else row.status_tooltip
                )
                visible_warning = "; ".join(
                    warning for warning in (row.risk_label, row.review_label) if warning
                )
                values = [
                    str(row.ref_number) if row.ref_number is not None else row.ref_id,
                    (row.title or labels["guided_fetch_title_unavailable"]).replace(" · ", "\n", 1),
                    status_text,
                    ocr_label,
                    f"⚠ {row.risk_label}" if row.risk_label else "",
                    f"⚠ {visible_warning}" if visible_warning else "",
                ]
                for column, value in enumerate(values):
                    item = QtWidgets.QTableWidgetItem(value)
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, row.ref_id)
                    item.setTextAlignment(
                        QtCore.Qt.AlignmentFlag.AlignRight
                        | QtCore.Qt.AlignmentFlag.AlignVCenter
                        if column == 0
                        else QtCore.Qt.AlignmentFlag.AlignLeft
                        | QtCore.Qt.AlignmentFlag.AlignVCenter
                    )
                    if column == 0 and row.ref_number is None:
                        item.setToolTip(row.ref_id)
                    if column == 0:
                        item.setForeground(QtGui.QColor(
                            _muted_foreground(dark=window._dark_theme)
                        ))
                    item.setData(
                        int(QtCore.Qt.ItemDataRole.UserRole) + 1, item.background()
                    )
                    if pending_identity:
                        item.setBackground(QtGui.QColor(warning_background))
                        if column < 2:
                            item.setForeground(QtGui.QColor(warning_text))
                    if column == 1:
                        from ..presentation.icons import icon as atlas_icon
                        item.setIcon(atlas_icon(
                            QtCore, QtGui, "file",
                            color="#7ab4ff" if window._dark_theme else "#175fe6", size=18,
                        ))
                        title_tooltip = row.title_tooltip
                        if row.risk_tooltip:
                            title_tooltip = (
                                f"{title_tooltip}\n{labels['risk_signal']}: {row.risk_tooltip}"
                            )
                        item.setToolTip(title_tooltip)
                    if column == 2:
                        # Coloured text after a status glyph, not a filled pill.
                        from ..presentation.icons import icon as atlas_icon
                        status_color = colors[_status_color_tone(row.status_color)]
                        item.setForeground(QtGui.QColor(status_color))
                        item.setIcon(atlas_icon(
                            QtCore, QtGui,
                            _STATUS_ICONS.get(row.status_color, _STATUS_FALLBACK_ICON),
                            color=status_color, size=18,
                        ))
                        item.setData(_status_tone_role(QtCore), row.status_color)
                        item.setToolTip(
                            f"{status_tooltip}\n{source_mutation_label}"
                            if source_mutation_label else status_tooltip
                        )
                    if column == 3 and ocr_status:
                        ocr_color = (
                            colors["red"] if ocr_status == "failed" else
                            colors["green"] if ocr_status == "done" else colors["amber"]
                        )
                        item.setForeground(QtGui.QColor(ocr_color))
                        item.setIcon(pdf_icon(ocr_color))
                        item.setToolTip(ocr_tooltip or ocr_label)
                    if column == 4 and row.risk_label:
                        item.setForeground(QtGui.QColor(colors["red"]))
                        item.setToolTip(row.risk_tooltip)
                    if column == 5 and (row.risk_label or row.review_label):
                        tone = "red" if row.risk_label else "amber"
                        item.setForeground(QtGui.QColor(colors[tone]))
                        item.setData(badge_tone_role, tone)
                        item.setData(badge_dark_role, window._dark_theme)
                        item.setToolTip("\n".join(filter(
                            None, (row.risk_tooltip, row.review_tooltip)
                        )))
                    window.table.setItem(index, column, item)
                if ocr_status == "running":
                    progress = QtWidgets.QProgressBar(window.table)
                    progress.setObjectName("ocrRowProgress")
                    progress.setRange(0, 0)
                    progress.setTextVisible(False)
                    progress.setAccessibleName(labels["ocr_progress_accessible"].format(
                        source=row.ref_number or row.ref_id
                    ))
                    window.table.setCellWidget(index, 3, progress)
                else:
                    window.table.removeCellWidget(index, 3)
                window.table.setRowHidden(index, not window._source_matches_filter(row))
            # OCR and Review only take room while at least one row has content.
            for column in (3, 5):
                populated = any(
                    (window.table.item(index, column) is not None
                     and window.table.item(index, column).text())
                    or window.table.cellWidget(index, column) is not None
                    for index in range(len(rows))
                )
                window.table.setColumnHidden(column, not populated)
            window.table.resizeRowsToContents()
            visible_rows = [
                (index, row) for index, row in enumerate(rows)
                if not window.table.isRowHidden(index)
            ]
            window.source_table_stack.setCurrentWidget(
                window.source_empty_state
                if rows and not visible_rows else window.table
            )
            if visible_rows:
                target_ref_id = select_ref_id or window._current_ref_id
                target_index = next((
                    index for index, row in visible_rows
                    if row.ref_id == target_ref_id
                ), None)
                if target_index is None and not (
                    window._uses_overview and target_ref_id is None
                ):
                    target_index = visible_rows[0][0]
                if target_index is None:
                    window.table.clearSelection()
                else:
                    window.table.selectRow(target_index)
            else:
                window.table.clearSelection()
            window._source_selection_refresh = False
            if (
                window._uses_overview
                and window.detail_page_stack.currentWidget() is window.detail_scroll
                and not window.table.selectionModel().hasSelection()
            ):
                window._close_source_detail()
            window._refresh_overview_summary(overview_data)
            window._update_ocr_button()
            window._sync_source_row_pulse_timer()
            window._update_source_session_summary()
            window._update_next_unresolved_button()

        def update_source_session_summary(self):
            window = self._window
            labels = self._labels
            summary = []
            pending_pdf_count = len(window._pending_source_pdf_refs())
            identity_count = len(window._pending_identity_reviews())
            ocr_count = len(window._ocr_jobs())
            if pending_pdf_count:
                summary.append(labels["guided_fetch_summary_pdf_pending"].format(
                    count=pending_pdf_count
                ))
            if identity_count:
                summary.append(labels["guided_fetch_summary_identity_pending"].format(
                    count=identity_count
                ))
            if ocr_count:
                summary.append(labels["guided_fetch_summary_ocr_pending"].format(
                    count=ocr_count
                ))
            window.source_session_summary.setText("  ·  ".join(summary))
            window.source_session_summary.setVisible(bool(summary))

        def pending_source_pdf_refs(self) -> set[str]:
            window = self._window
            pending: set[str] = set()
            for request in (
                ([window._source_mutation_active_request]
                 if window._source_mutation_active_request is not None else [])
                + window._source_mutation_queue
            ):
                path = request.get("path")
                ref_id = request.get("ref_id")
                if (
                    request.get("action") == "stage"
                    and isinstance(path, str)
                    and path.lower().endswith(".pdf")
                    and isinstance(ref_id, str)
                ):
                    pending.add(ref_id)
            requests = [window._preflight_active_request, *window._preflight_pending.values()]
            for request in requests:
                if (
                    request is not None
                    and request.get("kind") == "extension_capture"
                    and str(request.get("path", "")).lower().endswith(".pdf")
                    and isinstance(request.get("ref_id"), str)
                ):
                    pending.add(request["ref_id"])
            return pending

        def sync_source_row_pulse_timer(self):
            window = self._window
            if window._pending_source_pdf_refs():
                if not window._source_pulse_timer.isActive():
                    window._source_pulse_phase = 0
                    window._source_pulse_timer.start()
                window._advance_source_row_pulse()
            else:
                if window._source_pulse_timer.isActive():
                    window._source_pulse_timer.stop()
                window._restore_source_row_backgrounds()

        def advance_source_row_pulse(self):
            window = self._window
            pending = window._pending_source_pdf_refs()
            if not pending:
                window._sync_source_row_pulse_timer()
                return
            window._source_pulse_phase = (window._source_pulse_phase + 1) % 20
            # A slow, low-contrast triangular wave keeps the cue visible without
            # competing with selection and status text.
            step = window._source_pulse_phase if window._source_pulse_phase <= 10 else 20 - window._source_pulse_phase
            strength = step / 10
            accent = QtGui.QColor("#4b8bd8" if window._dark_theme else "#9fc5f3")
            base_colors = (
                ("#101722", "#1f2b3d") if window._dark_theme
                else ("#ffffff", "#eaf2ff")
            )
            role = int(QtCore.Qt.ItemDataRole.UserRole) + 1
            for index, row in enumerate(window._model.rows()):
                if row.ref_id not in pending or window._model.identity_review(row.ref_id) is not None:
                    for column in range(window.table.columnCount()):
                        item = window.table.item(index, column)
                        if item is not None and item.data(role + 1) is not None:
                            item.setBackground(item.data(role) or QtGui.QBrush())
                            item.setData(role + 1, None)
                    continue
                base = QtGui.QColor(base_colors[index % 2])
                for column in range(window.table.columnCount()):
                    item = window.table.item(index, column)
                    if item is None:
                        continue
                    overlay = QtGui.QColor(accent)
                    overlay.setAlpha(round(24 * strength))
                    item.setData(role + 1, overlay)
                    if step == 0:
                        item.setBackground(item.data(role) or QtGui.QBrush())
                        continue
                    background = QtGui.QColor(base)
                    tint = (.10 if window._dark_theme else .20) * strength
                    background.setRed(round(base.red() * (1 - tint) + accent.red() * tint))
                    background.setGreen(round(base.green() * (1 - tint) + accent.green() * tint))
                    background.setBlue(round(base.blue() * (1 - tint) + accent.blue() * tint))
                    item.setBackground(background)

        def restore_source_row_backgrounds(self):
            window = self._window
            role = int(QtCore.Qt.ItemDataRole.UserRole) + 1
            for index, row in enumerate(window._model.rows()):
                if window._model.identity_review(row.ref_id) is not None:
                    continue
                for column in range(window.table.columnCount()):
                    item = window.table.item(index, column)
                    if item is not None:
                        item.setBackground(item.data(role) or QtGui.QBrush())
                        item.setData(role + 1, None)

        def update_source_filter_header_layout(self):
            window = self._window
            layout = getattr(window, "source_filter_header_layout", None)
            header = getattr(window, "source_filter_header", None)
            if layout is None or header is None:
                return
            margins = layout.contentsMargins()
            available = max(0, header.width() - margins.left() - margins.right())
            # Stacking moves only the search and dropdown row under the title;
            # the two controls always stay side by side at the same height.
            required = (
                window._source_filter_identity_layout.sizeHint().width()
                + window.source_search.minimumWidth()
                + window.source_filter.sizeHint().width()
                + max(0, window._source_filter_controls_layout.spacing())
                + max(0, layout.spacing())
            )
            direction = (
                QtWidgets.QBoxLayout.Direction.TopToBottom
                if available < required
                else QtWidgets.QBoxLayout.Direction.LeftToRight
            )
            if layout.direction() != direction:
                layout.setDirection(direction)
                header.updateGeometry()

        def readable_staged_tiers(self) -> dict[str, str]:
            window = self._window
            if not window._staged_source_tiers:
                return {}
            pending_ocr = window._staged_ocr_refs.union(
                scan["ref_id"] for scan in window._model.ocr_queue()
            )
            return {
                ref_id: tier for ref_id, tier in window._staged_source_tiers.items()
                if ref_id not in pending_ocr
            }

        def update_guided_filter_counts(self, rows=None):
            window = self._window
            if rows is None:
                rows = window._model.rows(staged_tiers=window._readable_staged_tiers())
            for key, checkbox in window.source_filter_checks.items():
                count = sum(
                    window._source_matches_filter_key(row, key) for row in rows
                )
                set_source_filter_count(checkbox, count)
            refresh_checkbox_source_menu(window.source_filter_menu)

        def source_filter_toggled(self, key: str, checked: bool):
            window = self._window
            window._guided_filter_keys = {
                existing for existing in window._guided_filter_keys
                if not existing.startswith("overview_")
            }
            if checked:
                window._guided_filter_keys.add(key)
            else:
                window._guided_filter_keys.discard(key)
            window._filter_sources()

        def clear_source_filter_selection(self, _checked=False):
            window = self._window
            for checkbox in window.source_filter_checks.values():
                was_blocked = checkbox.blockSignals(True)
                checkbox.setChecked(False)
                checkbox.blockSignals(was_blocked)
            window._guided_filter_keys.clear()
            window.source_search.clear()
            window._filter_sources()

        def source_matches_filter_key(self, row, key: str) -> bool:
            window = self._window
            if key == "fulltext":
                return row.status == "fulltext"
            if key == "abstract":
                return row.status == "abstract"
            if key == "none":
                return row.status == "none"
            if key == "identity_required":
                return window._model.identity_review(row.ref_id) is not None
            if key == "overview_attention":
                return window._source_needs_attention(row.ref_id)
            if key.startswith("overview_tone_"):
                return row.status_color == key[len("overview_tone_"):]
            if key == "overview_suspects":
                return row.ref_id in window._overview_suspect_refs
            if key == "overview_warnings":
                return row.ref_id in window._overview_warning_refs
            return False

        def source_matches_filter(self, row) -> bool:
            window = self._window
            query = " ".join(window.source_search.text().split()).casefold()
            if query and not any(
                query in str(value).casefold()
                for value in (row.title, row.ref_number, row.ref_id)
                if value is not None
            ):
                return False
            return not window._guided_filter_keys or any(
                window._source_matches_filter_key(row, key)
                for key in window._guided_filter_keys
            )

        def has_available_fulltext(self, ref_id: str) -> bool:
            window = self._window
            inventory = window._model.inventory
            references = inventory.get("references") if isinstance(inventory, dict) else None
            if not isinstance(references, list):
                return False
            reference = next((
                entry for entry in references
                if isinstance(entry, dict) and entry.get("ref_id") == ref_id
            ), None)
            fetch = reference.get("fetch") if isinstance(reference, dict) else None
            sources = fetch.get("sources") if isinstance(fetch, dict) else None
            return isinstance(sources, list) and any(
                isinstance(source, dict)
                and source.get("available")
                and source.get("tier") == "fulltext"
                for source in sources
            )

        def next_visible_unresolved_row(self) -> int | None:
            window = self._window
            selected_rows = window.table.selectionModel().selectedRows()
            if not selected_rows:
                return None
            current_row = min(index.row() for index in selected_rows)
            for row in range(current_row + 1, window.table.rowCount()):
                if window.table.isRowHidden(row):
                    continue
                item = window.table.item(row, 0)
                ref_id = (
                    item.data(QtCore.Qt.ItemDataRole.UserRole)
                    if item is not None else None
                )
                if isinstance(ref_id, str) and window._source_needs_attention(ref_id):
                    return row
            return None

        def source_needs_attention(self, ref_id: str) -> bool:
            """Shared by Next, the overview attention list and its Start button."""
            window = self._window
            return (
                not window._has_available_fulltext(ref_id)
                or window._model.identity_review(ref_id) is not None
            )

        def table_row_for_ref(self, ref_id: str) -> int | None:
            window = self._window
            for row in range(window.table.rowCount()):
                item = window.table.item(row, 0)
                if (
                    item is not None
                    and item.data(QtCore.Qt.ItemDataRole.UserRole) == ref_id
                ):
                    return row
            return None

        def select_source(self, ref_id: str):
            window = self._window
            window._select_overview_source(ref_id)

        def update_next_unresolved_button(self):
            window = self._window
            button = getattr(window, "compact_next_button", None)
            if button is not None:
                button.setEnabled(window._next_visible_unresolved_row() is not None)

        def next_unresolved(self):
            window = self._window
            row = window._next_visible_unresolved_row()
            if row is not None:
                window.table.selectRow(row)
            else:
                window._update_next_unresolved_button()

        def filter_sources(self):
            window = self._window
            window._render_rows(select_ref_id=window._current_ref_id)
            window._selected()

        def table_selection_changed(self):
            window = self._window
            if window._source_selection_refresh:
                return
            window._selected()
            if (
                not window._uses_overview
                or window._overview_filtering
            ):
                return
            if window.table.selectionModel().selectedRows():
                if not window._compact_drawer_mode:
                    window._show_source_detail_page()
            elif window.detail_page_stack.currentWidget() is window.detail_scroll:
                window._close_source_detail()

    return SourceTableFiltersController
