# core/gui/guided/overview_report.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch overview and report summary (controller delegated to by the window)."""
from __future__ import annotations


from ..guided_fetch_viewmodel import _OVERVIEW_AVAILABILITY
from .theme import (
    _STATUS_FALLBACK_ICON as _CHIP_FALLBACK_ICON,
    _STATUS_ICONS as _CHIP_ICONS,
    _status_badge_surfaces,
    _status_color_tone,
    _status_foregrounds,
    _status_tone_role,
)
# Compact chip labels where the filter label is too long for a row.
_SHORT_CHIP_LABELS = {
    "amber": ("guided_fetch_overview_not_found_short", "Not found"),
}


def group_attention_entries(entries):
    """Group attention entries by tone, ordered by each tone's first row."""
    groups: dict[str, list] = {}
    for entry in entries:
        groups.setdefault(entry["tone"], []).append(entry)
    return list(groups.items())


# Not lru_cached: a per-window class parameter would pin each window in the cache.
def build_overview_report_controller(QtCore, QtGui, QtWidgets, ElidedLabel, OverviewActivateButton, badge_tone_role):
    class OverviewReportController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def refresh_overview_summary(self, data=None):
            window = self._window
            if not window._uses_overview:
                return
            from ..presentation.icons import icon as atlas_icon

            if data is None:
                data = window._model.overview(
                    staged_tiers=window._readable_staged_tiers()
                )
            window._overview_suspect_refs = set(data.get("suspect_refs", ()))
            window._overview_warning_refs = set(data.get("warning_refs", ()))
            suspect_count = len(window._overview_suspect_refs)
            warning_count = len(window._overview_warning_refs)
            has_alerts = bool(suspect_count or warning_count)
            alert_count = suspect_count + warning_count
            window.overview_heading.setVisible(has_alerts)
            window.overview_title.setText(window._overview_text(
                (
                    "guided_fetch_overview_alert_heading_one"
                    if alert_count == 1 else "guided_fetch_overview_alert_heading"
                ) if has_alerts
                else "guided_fetch_overview_title",
                "{count} sources to check" if has_alerts else "Fetch overview",
                count=alert_count,
            ))
            title_font = window.overview_title.font()
            title_font.setBold(True)
            title_font.setPixelSize(max(24, window._font_size_px + 11))
            window.overview_title.setFont(title_font)
            window.overview_title.setStyleSheet(
                f"font-size: {max(24, window._font_size_px + 11)}px; "
                "font-weight: 700; background: transparent;"
            )
            window.overview_alert_description.setText(window._overview_text(
                "guided_fetch_overview_alert_description",
                "Review the source alerts before continuing.",
            ))
            description_font = window.overview_alert_description.font()
            description_font.setBold(False)
            description_font.setPixelSize(window._font_size_px + 2)
            window.overview_alert_description.setFont(description_font)
            window.overview_alert_description.setStyleSheet(
                f"font-size: {max(14, window._font_size_px + 1)}px; "
                "font-weight: 400; background: transparent;"
            )
            colors = _status_foregrounds(dark=window._dark_theme)
            dark = window._dark_theme
            fs = window._font_size_px
            text_color = "#e6edf6" if dark else "#11183c"
            muted = "#9faec4" if dark else "#66769c"
            blue = "#7ab4ff" if dark else "#175fe6"
            active = "#175fe6"
            active_hover = "#3679ee" if dark else "#1351c4"
            focus_ring = "#a1cbff" if dark else "#0f419f"
            window.overview_suspects_card.setVisible(suspect_count > 0)
            window.overview_suspects_heading.setText(window._overview_text(
                "guided_fetch_overview_suspect_heading_one"
                if suspect_count == 1 else "guided_fetch_overview_suspect_heading",
                "{count} sources with suspected fabrication",
                count=suspect_count,
            ))
            window.overview_suspects_description.setText(window._overview_text(
                "guided_fetch_overview_suspect_description",
                "Evidence raises doubts about the identity of the cited works.",
            ))
            window.overview_suspects_button.setText(window._overview_text(
                "guided_fetch_overview_suspects_one"
                if suspect_count == 1 else "guided_fetch_overview_suspects",
                "View suspicious sources ({count})", count=suspect_count,
            ))
            window.overview_suspects_button.setAccessibleName(
                window.overview_suspects_button.text()
            )
            window.overview_suspects_button.setAccessibleDescription(
                window.overview_suspects_description.text()
            )
            window.overview_warnings_card.setVisible(warning_count > 0)
            window.overview_warnings_heading.setText(window._overview_text(
                "guided_fetch_overview_warning_heading_one"
                if warning_count == 1 else "guided_fetch_overview_warning_heading",
                "{count} sources with other warnings", count=warning_count,
            ))
            window.overview_warnings_description.setText(window._overview_text(
                "guided_fetch_overview_warning_description",
                "Conflicting data or details still need confirmation.",
            ))
            window.overview_warnings_button.setText(window._overview_text(
                "guided_fetch_overview_warnings_one"
                if warning_count == 1 else "guided_fetch_overview_warnings",
                "View warnings ({count})",
                count=warning_count,
            ))
            window.overview_warnings_button.setAccessibleName(
                window.overview_warnings_button.text()
            )
            window.overview_warnings_button.setAccessibleDescription(
                window.overview_warnings_description.text()
            )
            for card, heading, description, action, icon_label, tone, icon_key in (
                (
                    window.overview_suspects_card,
                    window.overview_suspects_heading,
                    window.overview_suspects_description,
                    window.overview_suspects_button,
                    window.overview_suspects_icon,
                    "red", "alert",
                ),
                (
                    window.overview_warnings_card,
                    window.overview_warnings_heading,
                    window.overview_warnings_description,
                    window.overview_warnings_button,
                    window.overview_warnings_icon,
                    "amber", "warning",
                ),
            ):
                background, border = _status_badge_surfaces(
                    tone, dark=window._dark_theme
                )
                card.setStyleSheet(
                    f"QFrame#{card.objectName()} {{ background: {background}; "
                    f"border: 1px solid {border}; border-radius: 9px; }}"
                    "QLabel { background: transparent; border: 0; }"
                )
                heading_font = heading.font()
                heading_font.setBold(True)
                heading_size = max(16, window._font_size_px + 3)
                heading_font.setPixelSize(heading_size)
                heading.setFont(heading_font)
                heading.setStyleSheet(
                    f"font-size: {heading_size}px; font-weight: 700; "
                    "background: transparent; border: 0;"
                )
                description_font = description.font()
                description_font.setBold(False)
                description_size = max(14, window._font_size_px + 1)
                description_font.setPixelSize(description_size)
                description.setFont(description_font)
                description.setStyleSheet(
                    f"font-size: {description_size}px; font-weight: 400; "
                    "background: transparent; border: 0;"
                )
                action_font = action.font()
                action_font.setBold(True)
                action_size = max(14, window._font_size_px + 1)
                action_font.setPixelSize(action_size)
                action.setFont(action_font)
                action.setStyleSheet(
                    f"QPushButton {{ color: {colors[tone]}; background: transparent; "
                    "border: 1px solid transparent; border-radius: 3px; "
                    f"font-size: {action_size}px; text-align: left; "
                    "padding: 1px 0; font-weight: 600; text-decoration: underline; }"
                    f"QPushButton:hover {{ color: {colors[tone]}; "
                    f"border-bottom: 1px solid {colors[tone]}; }}"
                    f"QPushButton:focus {{ border: 1px solid {colors[tone]}; "
                    "padding: 1px 4px; }"
                    "QPushButton:pressed { padding-top: 2px; }"
                )
                icon_label.setPixmap(
                    atlas_icon(
                        QtCore, QtGui, icon_key, color=colors[tone], size=26
                    ).pixmap(26, 26)
                )
                icon_label.setAccessibleName(heading.text())

            # Header, guidance and attention list ------------------------------
            title_size = max(17, fs + 4)
            body_size = max(13, fs)

            def plain(size: int, color: str, weight: int = 400) -> str:
                return (
                    f"background: transparent; border: 0; color: {color}; "
                    f"font-size: {size}px; font-weight: {weight};"
                )

            attention_cap = 6
            attention = []
            ready_count = 0
            for index in range(window.table.rowCount()):
                number_item = window.table.item(index, 0)
                ref_id = (
                    number_item.data(QtCore.Qt.ItemDataRole.UserRole)
                    if number_item is not None else None
                )
                if not isinstance(ref_id, str):
                    continue
                if window._source_needs_attention(ref_id):
                    attention.append(self._attention_entry(index, ref_id))
                else:
                    ready_count += 1
            window._overview_attention_refs = [entry["ref_id"] for entry in attention]
            while window.overview_attention_layout.count():
                stale = window.overview_attention_layout.takeAt(0).widget()
                if stale is not None:
                    stale.hide()
                    stale.setParent(None)
                    stale.deleteLater()
            groups = group_attention_entries(attention)
            shown = 0
            for tone, members in groups:
                if shown >= attention_cap:
                    break
                if len(groups) > 1:
                    header = QtWidgets.QLabel(
                        f"{members[0]['status']} \u00b7 {len(members)}",
                        window.overview_attention_list,
                    )
                    header.setObjectName("guidedFetchOverviewAttentionGroup")
                    header.setProperty("tone", tone)
                    header.setStyleSheet(plain(max(12, fs - 1), muted, 600))
                    window.overview_attention_layout.addWidget(header)
                for entry in members[:attention_cap - shown]:
                    window.overview_attention_layout.addWidget(
                        self._attention_row(entry, colors, dark=dark)
                    )
                    shown += 1
            attention_count = len(attention)
            has_attention = bool(attention)
            has_rows = window.table.rowCount() > 0
            window.overview_attention_head.setVisible(has_attention)
            window.overview_attention_list.setVisible(has_attention)
            window.overview_attention_more.setVisible(attention_count > attention_cap)
            window.overview_attention_more.setProperty("filterKey", "overview_attention")
            window.overview_attention_empty.setVisible(has_rows and not has_attention)
            window.overview_attention_empty.setText(window._overview_text(
                "guided_fetch_overview_attention_none", "Every source has full text.",
            ))
            window.overview_ready_summary.setVisible(has_attention and ready_count > 0)
            window.overview_ready_text.setText(window._overview_text(
                "guided_fetch_overview_ready_summary_one" if ready_count == 1
                else "guided_fetch_overview_ready_summary",
                "The other source already has full text." if ready_count == 1
                else "The other {count} sources already have full text.",
                count=ready_count,
            ))
            window.overview_ready_text.setStyleSheet(plain(max(13, fs), muted))
            window.overview_ready_dot.setStyleSheet(
                f"background: {colors['green']}; border: 0; border-radius: 4px;"
            )
            window.overview_start_button.setVisible(has_attention)
            window.overview_attention_title.setText(window._overview_text(
                "guided_fetch_overview_attention_heading_one" if attention_count == 1
                else "guided_fetch_overview_attention_heading",
                "1 source needs your attention" if attention_count == 1
                else "{count} sources need your attention",
                count=attention_count,
            ))
            window.overview_attention_title.setStyleSheet(
                plain(title_size, text_color, 700)
            )
            window.overview_attention_hint.setStyleSheet(plain(body_size, muted))
            window.overview_attention_empty.setStyleSheet(plain(body_size, muted))
            window.overview_attention_more.setText(window._overview_text(
                "guided_fetch_overview_attention_show_all",
                "Show all {count} in the list", count=attention_count,
            ))
            window.overview_attention_more.setStyleSheet(
                f"QPushButton {{ color: {blue}; background: transparent; "
                f"border: 1px solid transparent; font-size: {body_size}px; "
                "font-weight: 600; padding: 2px 0; text-align: left; }"
                "QPushButton:hover { text-decoration: underline; }"
                f"QPushButton:focus {{ border: 1px solid {blue}; padding: 2px 4px; }}"
            )
            window.overview_start_button.setStyleSheet(
                f"QPushButton {{ background: {active}; color: #ffffff; border: 0; "
                f"border-radius: 8px; padding: 10px 14px; "
                f"font-size: {max(15, fs + 2)}px; font-weight: 600; }}"
                f"QPushButton:hover {{ background: {active_hover}; }}"
                f"QPushButton:focus {{ border: 2px solid {focus_ring}; }}"
            )

            self._refresh_stop_box(attention_count, ready_count, colors, dark=dark)

            window._update_partial_report_button()
            window._update_overview_navigation()

        def _attention_entry(self, index: int, ref_id: str) -> dict:
            window = self._window
            labels = self._labels
            status_item = window.table.item(index, 2)
            status = status_item.text().split("\n", 1)[0]
            tone = status_item.data(_status_tone_role(QtCore)) or "neutral"
            if window._has_available_fulltext(ref_id):
                # Full text is not the reason for attention: the only one left
                # is the pending identity decision, so group and chip follow it.
                tone = "neutral"
            if tone in _SHORT_CHIP_LABELS:
                status = window._overview_text(*_SHORT_CHIP_LABELS[tone])
            elif tone in _OVERVIEW_AVAILABILITY:
                # Same localized label as the filter chip for this tone.
                status = str(labels.get(_OVERVIEW_AVAILABILITY[tone], status))
            return {
                "ref_id": ref_id,
                "number": window.table.item(index, 0).text().strip("[]"),
                "title": window.table.item(index, 1).text().replace("\n", " \u00b7 "),
                "status": status,
                "tone": tone,
            }

        def _attention_row(self, entry: dict, colors, *, dark: bool):
            from ..presentation.icons import icon as atlas_icon

            window = self._window
            fs = window._font_size_px
            text_color = "#e6edf6" if dark else "#11183c"
            muted = "#9faec4" if dark else "#66769c"
            accent = "#223b59" if dark else "#edf4ff"
            ui_border = "#34455b" if dark else "#d1def2"
            blue = "#7ab4ff" if dark else "#175fe6"
            ref_id, number, title, status, tone = (
                entry["ref_id"], entry["number"], entry["title"],
                entry["status"], entry["tone"],
            )
            color_tone = _status_color_tone(tone)
            pill_fg = colors.get(color_tone, colors["neutral"])
            pill_bg, pill_border = _status_badge_surfaces(color_tone, dark=dark)
            row = OverviewActivateButton(window.overview_attention_list)
            row.setObjectName("guidedFetchOverviewAttentionRow")
            row.setProperty("refId", ref_id)
            row.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            row.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
            row.setFixedHeight(max(42, fs + 29))
            row.setToolTip(title)
            row.setAccessibleName(window._overview_text(
                "guided_fetch_overview_attention_row",
                "Open source {number}: {title} ({status})",
                number=number, title=title, status=status,
            ))
            row.setStyleSheet(
                "QPushButton#guidedFetchOverviewAttentionRow { "
                "background: transparent; border: 0; "
                f"border-bottom: 1px solid {ui_border}; border-radius: 0; }}"
                "QPushButton#guidedFetchOverviewAttentionRow:hover { "
                f"background: {accent}; }}"
                "QPushButton#guidedFetchOverviewAttentionRow:focus { "
                f"background: {accent}; border: 2px solid {blue}; }}"
            )
            row_layout = QtWidgets.QHBoxLayout(row)
            row_layout.setContentsMargins(4, 0, 4, 0)
            row_layout.setSpacing(6)
            mouse_transparent = QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
            text_style = "background: transparent; border: 0; color: {}; font-size: {}px; font-weight: {};"
            number_label = QtWidgets.QLabel(number, row)
            number_label.setAttribute(mouse_transparent)
            number_label.setMinimumWidth(20)
            number_label.setStyleSheet(text_style.format(muted, max(14, fs + 1), 600))
            row_layout.addWidget(number_label)
            title_label = ElidedLabel(row)
            title_label.setAttribute(mouse_transparent)
            title_label.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Ignored,
                QtWidgets.QSizePolicy.Policy.Preferred,
            )
            title_label.setMinimumWidth(0)
            title_label.setStyleSheet(text_style.format(text_color, max(14, fs + 1), 500))
            title_label.set_full_text(title)
            row_layout.addWidget(title_label, 1)
            chip = QtWidgets.QFrame(row)
            chip.setObjectName("guidedFetchOverviewStatusChip")
            chip.setAttribute(mouse_transparent)
            chip.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Maximum,
                QtWidgets.QSizePolicy.Policy.Fixed,
            )
            chip.setFixedHeight(max(22, fs + 9))
            chip.setStyleSheet(
                f"QFrame#guidedFetchOverviewStatusChip {{ background: {pill_bg}; "
                f"border: 1px solid {pill_border}; border-radius: 10px; }}"
            )
            chip_layout = QtWidgets.QHBoxLayout(chip)
            chip_layout.setContentsMargins(6, 0, 7, 0)
            chip_layout.setSpacing(3)
            icon_key = _CHIP_ICONS.get(tone, _CHIP_FALLBACK_ICON)
            icon_size = max(12, fs - 1)
            icon_label = QtWidgets.QLabel(chip)
            icon_label.setObjectName("guidedFetchOverviewStatusChipIcon")
            icon_label.setProperty("iconKey", icon_key)
            icon_label.setAttribute(mouse_transparent)
            icon_label.setStyleSheet("background: transparent; border: 0;")
            icon_label.setFixedSize(icon_size, icon_size)
            icon_label.setPixmap(
                atlas_icon(
                    QtCore, QtGui, icon_key, color=pill_fg, size=icon_size
                ).pixmap(icon_size, icon_size)
            )
            chip_layout.addWidget(icon_label, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
            status_label = QtWidgets.QLabel(status, chip)
            status_label.setObjectName("guidedFetchOverviewStatusChipText")
            status_label.setAttribute(mouse_transparent)
            # Styled directly so its size hint is final before the chip is sized.
            status_label.setStyleSheet(text_style.format(pill_fg, max(12, fs - 1), 600))
            chip_layout.addWidget(status_label, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
            chip.setMinimumWidth(chip.sizeHint().width())
            row_layout.addWidget(chip, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
            row.clicked.connect(
                lambda _checked=False, target=ref_id:
                window._select_overview_source(target)
            )
            return row

        def _refresh_stop_box(self, attention_count: int, ready_count: int, colors, *, dark: bool):
            window = self._window
            fs = window._font_size_px
            text_color = "#e6edf6" if dark else "#11183c"
            muted = "#9faec4" if dark else "#66769c"
            ui_border = "#34455b" if dark else "#d1def2"
            window.overview_stop_box.setStyleSheet(
                "QFrame#guidedFetchOverviewStopBox { background: transparent; "
                f"border: 1px dashed {ui_border}; border-radius: 10px; }}"
                "QLabel { background: transparent; border: 0; }"
            )
            window.overview_stop_heading.setText(window._overview_text(
                "guided_fetch_overview_stop_heading", "Want to stop here?"
            ))
            window.overview_stop_heading.setStyleSheet(
                f"color: {text_color}; font-size: {max(14, fs + 1)}px; "
                "font-weight: 600;"
            )
            if ready_count == 0:
                stop_key, stop_fallback = (
                    "guided_fetch_overview_stop_text_none",
                    "The analysis is interrupted and the report includes no "
                    "source, because none is ready yet.",
                )
            elif ready_count == 1:
                stop_key, stop_fallback = (
                    "guided_fetch_overview_stop_text_one",
                    "The analysis is interrupted and the report includes only "
                    "the source that is already ready.",
                )
            else:
                stop_key, stop_fallback = (
                    "guided_fetch_overview_stop_text",
                    "The analysis is interrupted and the report includes only "
                    "the {ready} sources that are already ready.",
                )
            window.overview_stop_text.setText(window._overview_text(
                stop_key, stop_fallback, ready=ready_count,
            ))
            window.overview_stop_text.setStyleSheet(
                f"color: {muted}; font-size: {max(13, fs)}px;"
            )
            window.overview_report_button.setText(window._overview_text(
                "guided_fetch_overview_report",
                "Stop and create partial report",
            ))
            report_surface, report_border = _status_badge_surfaces("red", dark=dark)
            report_color = colors["red"]
            window.overview_report_button.setCursor(
                QtCore.Qt.CursorShape.PointingHandCursor
            )
            window.overview_report_button.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {report_color}; "
                f"border: 1px solid {report_border}; border-radius: 7px; "
                f"font-size: {max(14, fs + 1)}px; padding: 8px 10px; "
                "font-weight: 600; }"
                f"QPushButton:hover {{ background: {report_surface}; }}"
                f"QPushButton:focus {{ border: 2px solid {report_color}; }}"
                f"QPushButton:disabled {{ color: {colors['neutral']}; "
                f"border-color: {ui_border}; }}"
            )
            window.overview_stop_tip.setVisible(attention_count > 0)
            window.overview_stop_tip.setText(window._overview_text(
                "guided_fetch_overview_stop_tip_one" if attention_count == 1
                else "guided_fetch_overview_stop_tip",
                "To continue without the missing source, use \u201cContinue\u201d "
                "below." if attention_count == 1
                else "To continue without the missing sources, use "
                "\u201cContinue\u201d below.",
            ))
            window.overview_stop_tip.setStyleSheet(
                f"color: {muted}; font-size: {max(12, fs - 1)}px;"
            )

        def partial_report_busy(self) -> bool:
            window = self._window
            return bool(
                window._source_stage_busy()
                or window._browser_capture_completion_pending
                or window._ocr_thread is not None
                or window._pending_auto_ocr_jobs
                or window._preflight_busy()
                or window._identity_operation_busy()
                or window._proceed_preparing
                or window._proceed_thread is not None
            )

        def update_partial_report_button(self):
            window = self._window
            if not hasattr(window, "overview_report_button"):
                return
            window.overview_report_button.setEnabled(
                window._partial_report_callback is not None
                and not window._partial_report_busy()
            )

        def generate_partial_report(self):
            window = self._window
            if (
                window._partial_report_callback is None
                or window._partial_report_busy()
            ):
                window._update_partial_report_button()
                return
            window._partial_report_callback()

        def update_overview_navigation(self):
            window = self._window
            if not window._uses_overview or not hasattr(window, "detail_page_stack"):
                return
            showing_detail = (
                window.detail_page_stack.currentWidget() is window.detail_scroll
            )
            window.close_detail_button.setVisible(
                showing_detail and not window._compact_drawer_mode
            )
            window.compact_overview_button.setVisible(window._compact_drawer_mode)
            window.compact_next_button.setVisible(showing_detail)
            window.compact_navigation.setVisible(
                window._compact_drawer_mode
                and window._compact_drawer_open
            )

        def focus_overview_entry(self):
            window = self._window
            for widget in (
                window.overview_start_button, window.overview_report_button
            ):
                if not widget.isHidden() and widget.isEnabled():
                    widget.setFocus(QtCore.Qt.FocusReason.ShortcutFocusReason)
                    return

        def apply_overview_filter(self, key: str | None):
            window = self._window
            if key is None:
                window._guided_filter_keys.clear()
            else:
                window._guided_filter_keys = {key}
            for filter_key, checkbox in window.source_filter_checks.items():
                was_blocked = checkbox.blockSignals(True)
                checkbox.setChecked(filter_key in window._guided_filter_keys)
                checkbox.blockSignals(was_blocked)
            window._current_ref_id = None
            window._overview_filtering = True
            try:
                window._render_rows(select_ref_id=window._current_ref_id)
                window._selected()
            finally:
                window._overview_filtering = False
            if window._compact_drawer_mode and window._compact_drawer_open:
                window._animate_compact_drawer(opening=False, duration=0)

        def select_overview_source(self, ref_id: str):
            window = self._window
            row = window._table_row_for_ref(ref_id)
            if row is not None and window.table.isRowHidden(row):
                window._apply_overview_filter(None)
                row = window._table_row_for_ref(ref_id)
            if row is None:
                return
            window.table.selectRow(row)
            if window._compact_drawer_mode:
                window._show_source_detail_page()

        def start_overview_attention(self):
            window = self._window
            refs = getattr(window, "_overview_attention_refs", [])
            if refs:
                window._select_overview_source(refs[0])

    return OverviewReportController
