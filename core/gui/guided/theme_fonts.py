# core/gui/guided/theme_fonts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch theme, fonts and icons (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache

from .theme import (
    _STATUS_FALLBACK_ICON,
    _STATUS_ICONS,
    _identity_review_colors,
    _muted_foreground,
    _status_color_tone,
    _status_foregrounds,
    _status_tone_role,
    _theme_stylesheet,
)


@lru_cache(maxsize=None)
def build_theme_fonts_controller(QtCore, QtGui, QtWidgets, badge_tone_role, badge_dark_role, pdf_icon, _callimachus_wordmark):
    class ThemeFontsController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def change_font_size(self, delta: int):
            window = self._window
            window._font_size_px = min(17, max(11, window._font_size_px + delta))
            window.font_smaller.setEnabled(window._font_size_px > 11)
            window.font_larger.setEnabled(window._font_size_px < 17)
            window._set_dark_theme(window._dark_theme)

        def set_dark_theme(self, dark: bool):
            window = self._window
            window._dark_theme = dark
            window.table.setProperty("darkTheme", dark)
            window.theme_toggle.setText(
                self._labels["theme_light"] if dark else self._labels["theme_dark"]
            )
            if dark:
                window.setStyleSheet(_theme_stylesheet(dark=True, font_size=window._font_size_px))
            else:
                window.setStyleSheet(_theme_stylesheet(dark=False, font_size=window._font_size_px))
            link_color = "#7ab4ff" if dark else "#175fe6"
            for view in window._detail_views.values():
                view["fields"].apply_link_color(link_color)
                if view.get("evidence_fields") is not None:
                    view["evidence_fields"].apply_link_color(link_color)
            window.brand_logo.setPixmap(_callimachus_wordmark(
                QtCore, QtGui, 215, 46, window.devicePixelRatioF(), dark=dark
            ))
            window._set_action_icons()
            window._apply_status_colors()
            window._advance_source_row_pulse()
            QtCore.QTimer.singleShot(0, window, window._update_action_layouts)
            selected = window.table.selectedItems()
            window._set_identity_selection_style(
                selected[0].data(QtCore.Qt.ItemDataRole.UserRole) if selected else None
            )
            if window.tabs.isTabEnabled(window._identity_review_tab):
                window.tabs.tabBar().setTabTextColor(
                    window._identity_review_tab,
                    QtGui.QColor(_status_foregrounds(dark=dark)["amber"]),
                )
            window._refresh_overview_summary()

        def tab_scroll_icon(self, direction: str):
            window = self._window
            from ..presentation.icons import icon as atlas_icon

            color = "#7ab4ff" if getattr(window, "_dark_theme", False) else "#175fe6"
            return atlas_icon(
                QtCore, QtGui, f"arrow-{direction}", color=color, size=20
            )

        def set_action_icons(self):
            window = self._window
            labels = self._labels
            from ..presentation.icons import icon as atlas_icon

            color = "#7ab4ff" if window._dark_theme else "#175fe6"
            icon_size = QtCore.QSize(18, 18)
            controls = (
                (window.upload_source_button, "paper-add"),
                (window.open_in_browser_button, "chrome"),
                (window.open_in_system_browser_button, "external"),
                (window.install_extension_button, "chrome"),
                (window.ocr_button, "settings"),
                (window.proceed_button, "play"),
                (window.discard_source_button, "trash"),
                (window.replace_source_button, "resume"),
                (window.withdraw_answer_button, "resume"),
            )
            for button, key in controls:
                button_color = (
                    "#ff8797" if window._dark_theme else "#bd3447"
                ) if button is window.discard_source_button else color
                button.setIcon(atlas_icon(QtCore, QtGui, key, color=button_color, size=18))
                button.setIconSize(icon_size)
            window.supplied_source_icon.setPixmap(
                atlas_icon(QtCore, QtGui, "file", color=color, size=22).pixmap(22, 22)
            )
            close_color = "#e6edf6" if window._dark_theme else "#11183c"
            window.close_detail_button.setIcon(
                atlas_icon(QtCore, QtGui, "close", color=close_color, size=20)
            )
            window.close_detail_button.setIconSize(QtCore.QSize(20, 20))
            if not window.stop_button.icon().isNull():
                # The desktop host gives the embedded Stop its red glyph.
                window.stop_button.setIcon(atlas_icon(
                    QtCore, QtGui, "stop",
                    color="#ff9e99" if window._dark_theme else "#d53030", size=20,
                ))
            from core.gui.shell.navigation import set_back_button_presentation
            back_label = labels["guided_fetch_back_to_sources"]
            set_back_button_presentation(
                window.compact_back_button, QtCore, QtGui, dark=window._dark_theme,
                label=back_label,
                text=back_label,
            )
            window.compact_next_button.setIcon(
                atlas_icon(QtCore, QtGui, "arrow-right", color=color, size=20)
            )
            window.compact_next_button.setIconSize(QtCore.QSize(20, 20))
            for view in window._detail_views.values():
                view["button"].setIcon(
                    atlas_icon(QtCore, QtGui, "file", color=color, size=16)
                )
                view["button"].setIconSize(QtCore.QSize(16, 16))
            preview_icon = window._preview_tab_widget.findChild(QtWidgets.QLabel, "previewDocumentIcon")
            preview_icon.setPixmap(atlas_icon(QtCore, QtGui, "file", color=color, size=20).pixmap(20, 20))
            window.source_empty_icon.setPixmap(
                atlas_icon(QtCore, QtGui, "search-group", color=color, size=44)
                .pixmap(44, 44)
            )
            window._tab_scroller.refresh()
            for row in range(window.table.rowCount()):
                item = window.table.item(row, 1)
                if item is not None:
                    item.setIcon(atlas_icon(QtCore, QtGui, "file", color=color, size=18))
            for index in range(window.tabs.count()):
                panel = window.tabs.widget(index)
                for button in panel.findChildren(QtWidgets.QPushButton, "instructionsButton"):
                    button.setIcon(
                        atlas_icon(QtCore, QtGui, "help", color=color, size=16)
                    )
                    button.setIconSize(QtCore.QSize(16, 16))
            window._apply_extension_status_appearance()

        def update_tab_remainder_divider(self):
            window = self._window
            tab_bar = window.tabs.tabBar()
            divider = window._tab_remainder_divider
            if tab_bar.width() <= 0 or tab_bar.height() <= 0:
                divider.hide()
                return
            visible_right = max(
                (
                    tab_bar.tabRect(index).right()
                    for index in range(tab_bar.count())
                    if tab_bar.tabRect(index).intersects(tab_bar.rect())
                ),
                default=-1,
            )
            bar_rect = tab_bar.geometry()
            start = max(0, bar_rect.x() + visible_right + 1)
            width = max(0, window.tabs.width() - start)
            divider.setGeometry(
                start, bar_rect.y() + tab_bar.height() - 1, width, 1,
            )
            divider.setVisible(width > 0)
            divider.raise_()

        def apply_status_colors(self):
            window = self._window
            colors = _status_foregrounds(dark=window._dark_theme)
            warning_background, warning_text, _ = _identity_review_colors(dark=window._dark_theme)
            for index, row in enumerate(window._model.rows()):
                if window._model.identity_review(row.ref_id) is not None:
                    for column in range(window.table.columnCount()):
                        item = window.table.item(index, column)
                        if item is not None:
                            item.setBackground(QtGui.QColor(warning_background))
                            if column < 2:
                                item.setForeground(QtGui.QColor(warning_text))
                number = window.table.item(index, 0)
                if number is not None and window._model.identity_review(row.ref_id) is None:
                    number.setForeground(QtGui.QColor(
                        _muted_foreground(dark=window._dark_theme)
                    ))
                availability = window.table.item(index, 2)
                if availability is not None:
                    from ..presentation.icons import icon as atlas_icon
                    tone = availability.data(_status_tone_role(QtCore))
                    status_color = colors[_status_color_tone(tone)]
                    availability.setForeground(QtGui.QColor(status_color))
                    availability.setIcon(atlas_icon(
                        QtCore, QtGui, _STATUS_ICONS.get(tone, _STATUS_FALLBACK_ICON),
                        color=status_color, size=18,
                    ))
                ocr = window.table.item(index, 3)
                ocr_status = window._ocr_row_status.get(row.ref_id, {}).get("status")
                if not ocr_status and row.ref_id in window._staged_ocr_refs:
                    ocr_status = "pending"
                if not ocr_status and row.ref_id not in window._queued_sources:
                    statuses = {
                        scan["status"] for scan in window._model.ocr_entries()
                        if scan["ref_id"] == row.ref_id
                    }
                    ocr_status = next(
                        (status for status in ("done", "failed", "pending") if status in statuses),
                        None,
                    )
                if ocr is not None and ocr_status:
                    ocr_color = (
                        colors["red"] if ocr_status == "failed" else
                        colors["green"] if ocr_status == "done" else colors["amber"]
                    )
                    ocr.setForeground(QtGui.QColor(ocr_color))
                    ocr.setIcon(pdf_icon(ocr_color))
                risk = window.table.item(index, 4)
                if risk is not None and row.risk_label:
                    risk.setForeground(QtGui.QColor(colors["red"]))
                review = window.table.item(index, 5)
                if review is not None and (row.risk_label or row.review_label):
                    tone = "red" if row.risk_label else "amber"
                    review.setForeground(QtGui.QColor(colors[tone]))
                    review.setData(badge_tone_role, tone)
                    review.setData(badge_dark_role, window._dark_theme)

    return ThemeFontsController
