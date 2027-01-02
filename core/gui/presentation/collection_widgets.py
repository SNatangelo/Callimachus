# core/gui/presentation/collection_widgets.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Widget, layout and font helpers shared by the Library and History pages."""
from __future__ import annotations


def _localized(text, key: str, language: str, italian: str, english: str) -> str:
    value = text.get(key)
    if isinstance(value, str) and value.strip():
        return value
    return italian if language == "it" else english


def _fit_button_label(button, available_width: int) -> None:
    """Break an oversized action label across lines without losing its name."""
    original = button.property("_atlasOriginalText")
    if original is None or (
        button.text() != original and "\n" not in button.text()
    ):
        original = button.text()
        button.setProperty("_atlasOriginalText", original)
        button.setProperty("_atlasOriginalAccessibleName", button.accessibleName())
        button.setProperty("_atlasOriginalToolTip", button.toolTip())
    if not original:
        return

    original_accessible_name = button.property("_atlasOriginalAccessibleName") or ""
    original_tool_tip = button.property("_atlasOriginalToolTip") or ""
    button.setText(original)
    button.setAccessibleName(original_accessible_name)
    button.setToolTip(original_tool_tip)
    metrics = button.fontMetrics()
    text_width = metrics.horizontalAdvance(original)
    decoration_width = max(0, button.sizeHint().width() - text_width)
    available_text_width = max(1, available_width - decoration_width)
    if button.sizeHint().width() <= available_width:
        return

    words = original.split()
    if len(words) < 2:
        return
    lines = []
    line = words[0]
    for word in words[1:]:
        candidate = f"{line} {word}"
        if metrics.horizontalAdvance(candidate) <= available_text_width:
            line = candidate
        else:
            lines.append(line)
            line = word
    lines.append(line)
    wrapped = "\n".join(lines)
    if wrapped != original:
        button.setText(wrapped)
        button.setAccessibleName(original_accessible_name or original)


def _clear_layout(layout, QtCore) -> None:
    while layout.count():
        item = layout.takeAt(layout.count() - 1)
        widget = item.widget()
        if widget is not None:
            continue
        nested = item.layout()
        if nested is not None:
            _clear_layout(nested, QtCore)
            nested.deleteLater()


def _install_compact_page_reflow(
    window, tab, subtitle, layout, QtCore, *, attr_name, compact_insets,
    compact_callback=None, wide_callback=None, reflow_widgets=(),
    visibility_widgets=(),
) -> None:
    """Reclaim page chrome at small sizes while keeping every control present."""
    class Reflow(QtCore.QObject):
        def sync(self):
            compact = tab.height() < 480 or tab.width() < 640
            if compact:
                layout.setContentsMargins(*compact_insets)
                layout.setSpacing(2)
                subtitle.hide()
                if compact_callback is not None:
                    compact_callback()
            else:
                layout.setContentsMargins(30, 26, 30, 0)
                layout.setSpacing(12)
                subtitle.show()
                if wide_callback is not None:
                    wide_callback()

        def eventFilter(self, watched, event):
            if watched is tab and event.type() in (
                QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show,
            ):
                self.sync()
            elif (
                watched in visibility_widgets
                and event.type() in (
                    QtCore.QEvent.Type.Show, QtCore.QEvent.Type.Hide,
                )
            ):
                self.sync()
            elif (
                watched in reflow_widgets
                and event.type() in (
                    QtCore.QEvent.Type.FontChange,
                    QtCore.QEvent.Type.StyleChange,
                )
            ):
                QtCore.QTimer.singleShot(0, self, self.sync)
            return False

    reflow = Reflow(tab)
    tab.installEventFilter(reflow)
    for widget in (*reflow_widgets, *visibility_widgets):
        widget.installEventFilter(reflow)
    setattr(window, attr_name, reflow)


def _paint_loading(painter,option,QtCore,QtGui,window):
    import math
    painter.save()
    color=QtGui.QColor("#40516b" if getattr(window,"_dark",False) else "#d7e2f1")
    color.setAlphaF(.55+.2*math.sin(getattr(window,"_spinner_frame",0)*.5))
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(color)
    for offset,width in ((-11,.75),(9,.57)):
        rect=QtCore.QRectF(option.rect.x()+14,option.rect.center().y()+offset,max(20,(option.rect.width()-28)*width),10)
        painter.drawRoundedRect(rect,4,4)
    painter.restore()


def _style_table(table, QtWidgets, *, row_height: int) -> None:
    table.verticalHeader().setDefaultSectionSize(row_height)
    table.verticalHeader().setMinimumSectionSize(row_height)
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.setWordWrap(True)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.horizontalHeader().setMinimumHeight(42)
    table.horizontalHeader().setStretchLastSection(False)


def _adjust_font(font, QtGui, *, pixel_delta: int, min_pixel: int,
                 point_delta: float, min_point: float):
    adjusted = QtGui.QFont(font)
    if adjusted.pixelSize() > 0:
        adjusted.setPixelSize(max(min_pixel, adjusted.pixelSize() + pixel_delta))
    else:
        point_size = adjusted.pointSizeF()
        if point_size <= 0:
            point_size = 10.0
        adjusted.setPointSizeF(max(min_point, point_size + point_delta))
    return adjusted
