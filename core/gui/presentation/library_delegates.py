# core/gui/presentation/library_delegates.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Item delegates and cell metadata for the Library table."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .collection_icons import _atlas_icon
from .collection_widgets import _adjust_font
from .library_rows import MISSING, format_library_date, library_meta_line


def _hide_library_last_separator(table, QtCore, QtWidgets):
    """The footer owns the final boundary; keep separators between entries."""
    class FinalRowDelegate(QtWidgets.QStyledItemDelegate):
        def __init__(self, delegate):
            super().__init__(table)
            self.delegate = delegate

        def paint(self, painter, option, index):
            painter.save()
            try:
                if index.row() == index.model().rowCount() - 1:
                    painter.setClipRect(option.rect.adjusted(0, 0, 0, -1),
                                        QtCore.Qt.ClipOperation.IntersectClip)
                self.delegate.paint(painter, option, index)
            finally:
                painter.restore()

        def sizeHint(self, option, index):
            return self.delegate.sizeHint(option, index)

        def editorEvent(self, event, model, option, index):
            return self.delegate.editorEvent(event, model, option, index)

        def helpEvent(self, event, view, option, index):
            return self.delegate.helpEvent(event, view, option, index)

    for column in range(table.columnCount()):
        existing = table.itemDelegateForColumn(column) or table.itemDelegate()
        table.setItemDelegateForColumn(column, FinalRowDelegate(existing))


def _title_delegate(QtCore, QtGui, QtWidgets, window, text):
    class LibraryTitleDelegate(QtWidgets.QStyledItemDelegate):
        def paint(self, painter, option, index):
            row = index.data(QtCore.Qt.ItemDataRole.UserRole)
            if not isinstance(row, Mapping):
                painter.save()
                _paint_row_frame(painter, option, index, window, QtCore, QtGui, QtWidgets)
                painter.restore()
                return super().paint(painter, option, index)

            title = str(row.get("title") or row.get("paper") or row.get("ref_id") or "")
            metadata = library_meta_line(row)
            styled = _neutral_item_option(option, QtWidgets)
            self.initStyleOption(styled, index)
            _clear_row_state(styled, QtWidgets)
            styled.text = ""
            style = styled.widget.style() if styled.widget is not None else QtWidgets.QApplication.style()
            painter.save()
            _paint_row_frame(painter, option, index, window, QtCore, QtGui, QtWidgets)
            painter.restore()
            style.drawControl(
                QtWidgets.QStyle.ControlElement.CE_ItemViewItem, styled, painter, styled.widget)

            palette = _library_palette(window)
            is_open = _library_row_is_open(window, index)
            chevron = _atlas_icon(
                QtCore, QtGui, "chevron" if is_open else "chevron-right", window, color=palette["muted"])
            compact = bool(getattr(window, "_library_compact", False))
            rect = option.rect.adjusted(34, 6, -10, -6)
            chevron.paint(painter, QtCore.QRect(option.rect.x() + 10, option.rect.center().y() - 8, 16, 16))
            selected = bool(option.state & QtWidgets.QStyle.StateFlag.State_Selected)
            title_color = option.palette.color(QtGui.QPalette.ColorRole.Text)
            meta_color = QtGui.QColor(palette["muted"])
            title_font = QtGui.QFont(option.font)
            title_font.setBold(True)
            title_font = _adjust_font(title_font, QtGui, pixel_delta=0, min_pixel=14,
                                      point_delta=0.0, min_point=10.0)
            meta_font = _adjust_font(option.font, QtGui, pixel_delta=-1, min_pixel=12,
                                     point_delta=-0.5, min_point=9.0)
            fm = QtGui.QFontMetrics(title_font)
            meta_fm = QtGui.QFontMetrics(meta_font)
            lines = [(title, title_font, title_color, fm)]
            lines.append((metadata, meta_font, meta_color, meta_fm))
            line_height = max(fm.height(), meta_fm.height()) + 2
            chip_height = 28 if compact else 0
            block = line_height * 2 + chip_height
            top = rect.y() + max(0, (rect.height() - block) // 2)
            painter.save()
            painter.setClipRect(option.rect)
            for number, (value, font, color, metrics) in enumerate(lines):
                painter.setFont(font)
                painter.setPen(color)
                line_rect = QtCore.QRect(rect.x(), top + number * line_height, rect.width(), line_height)
                painter.drawText(
                    line_rect, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                    metrics.elidedText(value, QtCore.Qt.TextElideMode.ElideRight, line_rect.width()))
            if compact:
                chip_rect = QtCore.QRect(rect.x(), top + line_height * 2 + 4, rect.width(), 24)
                used = _paint_text_chip(painter, chip_rect, row, window, text, QtCore, QtGui)
                stamp = row.get("updated_at") or row.get("updated")
                date = format_library_date(stamp, text)
                painter.setFont(meta_font)
                painter.setPen(QtGui.QColor(palette["faint"] if date == MISSING else palette["muted"]))
                date_rect = QtCore.QRect(rect.x() + used + 10, chip_rect.y(),
                                         max(0, rect.width() - used - 10), chip_rect.height())
                painter.drawText(date_rect, QtCore.Qt.AlignmentFlag.AlignRight
                                 | QtCore.Qt.AlignmentFlag.AlignVCenter,
                                 meta_fm.elidedText(date, QtCore.Qt.TextElideMode.ElideLeft, date_rect.width()))
            painter.restore()

    return LibraryTitleDelegate(window.cache_table)


def _availability_delegate(QtCore, QtGui, QtWidgets, text, window):
    class AvailabilityDelegate(QtWidgets.QStyledItemDelegate):
        def paint(self, painter, option, index):
            row = index.data(QtCore.Qt.ItemDataRole.UserRole)
            painter.save()
            _paint_row_frame(painter, option, index, window, QtCore, QtGui, QtWidgets)
            painter.restore()
            if not isinstance(row, Mapping):
                return super().paint(painter, option, index)
            _paint_text_chip(painter, option.rect.adjusted(6, 0, -6, 0), row, window, text, QtCore, QtGui)

    return AvailabilityDelegate(window.cache_table)


def _library_palette(window) -> dict[str, str]:
    dark = bool(getattr(window, "_dark", False))
    return {
        "open": "#223b59" if dark else "#edf4ff",
        "line": "#34455b" if dark else "#d1def2",
        "muted": "#b6c4d8" if dark else "#2f3b57",
        "faint": "#9faec4" if dark else "#66769c",
        "accent": "#7ab4ff" if dark else "#175fe6",
    }


def _library_row_is_open(window, index) -> bool:
    key = getattr(window, "_library_open_key", None)
    if key is None:
        return False
    row = index.siblingAtColumn(1).data(256)  # Qt.UserRole
    return isinstance(row, Mapping) and window._cache_row_key(row) == key


def _clear_row_state(styled, QtWidgets) -> None:
    """Selection and hover tint belong to the row frame, never to the style per cell."""
    flags = QtWidgets.QStyle.StateFlag
    styled.state &= ~(flags.State_Selected | flags.State_MouseOver)


def _neutral_item_option(option, QtWidgets):
    styled = QtWidgets.QStyleOptionViewItem(option)
    _clear_row_state(styled, QtWidgets)
    return styled


def _paint_row_frame(painter, option, index, window, QtCore, QtGui, QtWidgets) -> None:
    """One background for the whole row, then a single 1px separator on its bottom edge.

    The opened row is joined to its detail panel and draws no separator of its own;
    the panel's row draws the boundary below the pair.  The pen is cosmetic so the line
    is exactly one device pixel at any display scaling.
    """
    palette = _library_palette(window)
    is_open = _library_row_is_open(window, index)
    selected = bool(option.state & QtWidgets.QStyle.StateFlag.State_Selected)
    if is_open or selected:
        painter.fillRect(option.rect, QtGui.QColor(palette["open"]))
    if not is_open:
        painter.setPen(QtGui.QPen(QtGui.QColor(palette["line"]), 0))
        y = option.rect.bottom()
        painter.drawLine(option.rect.left(), y, option.rect.right(), y)


def _chip_colors(tier: str, dark: bool) -> tuple[str, str, str]:
    """Background, foreground and glyph key for a text-availability chip."""
    table = {
        "fulltext": (("#174d35", "#a6ebca") if dark else ("#dcf0e3", "#145e34"), "file-text"),
        "abstract": (("#1e3a5c", "#9cc6ff") if dark else ("#dce8f6", "#12508f"), "align-left"),
    }
    (background, foreground), glyph = table.get(
        tier, (("#253447", "#b8c4d7") if dark else ("#e4ebf5", "#3c4866"), "file-off"))
    return background, foreground, glyph


def _paint_text_chip(painter, rect, row, window, text, QtCore, QtGui, *, with_pdf=True) -> int:
    """Draw "<icon> Full text" plus the PDF glyph when an original is stored."""
    tier = str(row.get("tier") or row.get("availability") or "none").lower()
    label = {"fulltext": text.get("fulltext", "Full text"),
             "abstract": text.get("abstract", "Abstract only"),
             "none": text.get("no_text", "No text")}.get(tier, tier)
    dark = bool(getattr(window, "_dark", False))
    background, foreground, glyph = _chip_colors(tier, dark)
    font = QtGui.QFont(painter.font())
    font.setBold(True)
    font = _adjust_font(font, QtGui, pixel_delta=-1, min_pixel=12, point_delta=-0.5, min_point=9.0)
    metrics = QtGui.QFontMetrics(font)
    height = 24
    pdf_room = 24 if with_pdf and row.get("original_available") else 0
    width = min(max(0, rect.width() - pdf_room), metrics.horizontalAdvance(label) + 36)
    if width <= 24:
        return 0
    chip = QtCore.QRect(rect.x(), rect.y() + (rect.height() - height) // 2, width, height)
    painter.save()
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QColor(background))
    painter.drawRoundedRect(chip, 12, 12)
    cache = window.__dict__.setdefault("_library_chip_icons", {})
    chip_icon = cache.get((glyph, foreground))
    if chip_icon is None:
        chip_icon = cache[(glyph, foreground)] = _atlas_icon(QtCore, QtGui, glyph, window, color=foreground)
    chip_icon.paint(painter, QtCore.QRect(chip.x() + 9, chip.center().y() - 6, 13, 13))
    painter.setFont(font)
    painter.setPen(QtGui.QColor(foreground))
    inner = chip.adjusted(26, 0, -8, 0)
    painter.drawText(inner, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                     metrics.elidedText(label, QtCore.Qt.TextElideMode.ElideRight, inner.width()))
    used = chip.width()
    if pdf_room and rect.width() >= chip.width() + pdf_room:
        accent = _library_palette(window)["accent"]
        pdf_icon = cache.get(("file-pdf", accent))
        if pdf_icon is None:
            pdf_icon = cache[("file-pdf", accent)] = _atlas_icon(QtCore, QtGui, "file-pdf", window, color=accent)
        pdf_icon.paint(painter, QtCore.QRect(chip.right() + 5, chip.center().y() - 10, 20, 20))
        used += pdf_room
    painter.restore()
    return used


def _cell_delegate(QtCore, QtGui, QtWidgets, window):
    class LibraryCellDelegate(QtWidgets.QStyledItemDelegate):
        def paint(self, painter, option, index):
            painter.save()
            _paint_row_frame(painter, option, index, window, QtCore, QtGui, QtWidgets)
            painter.restore()
            styled = _neutral_item_option(option, QtWidgets)
            self.initStyleOption(styled, index)
            _clear_row_state(styled, QtWidgets)
            label = styled.text
            checkable = bool(styled.features & QtWidgets.QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator)
            checked = styled.checkState
            styled.text = ""
            styled.features &= ~QtWidgets.QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
            style = styled.widget.style() if styled.widget is not None else QtWidgets.QApplication.style()
            style.drawControl(QtWidgets.QStyle.ControlElement.CE_ItemViewItem, styled, painter, styled.widget)
            if checkable:
                box = QtWidgets.QStyleOptionViewItem(styled)
                box.rect = QtCore.QRect(option.rect.center().x() - 8, option.rect.center().y() - 8, 16, 16)
                box.state = (box.state & ~QtWidgets.QStyle.StateFlag.State_HasFocus) | (
                    QtWidgets.QStyle.StateFlag.State_On if checked == QtCore.Qt.CheckState.Checked
                    else QtWidgets.QStyle.StateFlag.State_Off)
                style.drawPrimitive(
                    QtWidgets.QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck,
                    box, painter, styled.widget)
            elif label:
                foreground = index.data(QtCore.Qt.ItemDataRole.ForegroundRole)
                painter.save()
                painter.setClipRect(option.rect)
                painter.setPen(
                    foreground.color() if isinstance(foreground, QtGui.QBrush)
                    else option.palette.color(QtGui.QPalette.ColorRole.Text))
                rect = option.rect.adjusted(10, 0, -6, 0)
                painter.drawText(
                    rect, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                    QtGui.QFontMetrics(option.font).elidedText(
                        label, QtCore.Qt.TextElideMode.ElideRight, rect.width()))
                painter.restore()

    return LibraryCellDelegate(window.cache_table)
