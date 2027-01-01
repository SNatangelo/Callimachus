"""Painting of the History rows: the select-all box and the row delegate.

Qt is bound lazily, so importing this module does not load PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache

from .detail_data import MISSING, STATUS_ICONS, history_status_colors
from .row_state import COL_ACTION, COL_CHECK, COL_CHEVRON, COL_MORE, COL_NAME, COL_RESULT, COL_STATUS, CHIP_ICON_ROOM, CHIP_PAD, history_state


@lru_cache(maxsize=None)
def row_classes(QtCore, QtGui, QtWidgets):
    class HeaderCheckBox(QtWidgets.QCheckBox):
        """Select-all box that shows a dash for a partial selection."""

        def __init__(self, parent=None):
            super().__init__("", parent)
            self.setFixedSize(20, 20)
            self.setProperty("historyHeaderCheck", True)

        def nextCheckState(self):
            self.setCheckState(
                QtCore.Qt.CheckState.Unchecked
                if self.checkState() == QtCore.Qt.CheckState.Checked
                else QtCore.Qt.CheckState.Checked
            )

        def paintEvent(self, _event):
            window = self.window()
            dark = bool(getattr(window, "_dark", False))
            accent = QtGui.QColor("#7ab4ff" if dark else "#175fe6")
            line = QtGui.QColor("#6f80a0" if not dark else "#5d718c")
            state = self.checkState()
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            box = QtCore.QRectF(1.5, 1.5, self.width() - 3, self.height() - 3)
            filled = state != QtCore.Qt.CheckState.Unchecked
            painter.setPen(QtGui.QPen(accent if filled else line, 1.5))
            painter.setBrush(accent if filled else QtGui.QColor("#182330" if dark else "#ffffff"))
            painter.drawRoundedRect(box, 4, 4)
            if filled:
                painter.setPen(QtGui.QPen(
                    QtGui.QColor("#102034" if dark else "#ffffff"), 2,
                    QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap,
                    QtCore.Qt.PenJoinStyle.RoundJoin,
                ))
                if state == QtCore.Qt.CheckState.PartiallyChecked:
                    painter.drawLine(QtCore.QPointF(5.5, 10), QtCore.QPointF(14.5, 10))
                else:
                    painter.drawPolyline([
                        QtCore.QPointF(5, 10.5), QtCore.QPointF(8.5, 14), QtCore.QPointF(15, 6.5),
                    ])
            if self.hasFocus():
                painter.setPen(QtGui.QPen(accent, 1, QtCore.Qt.PenStyle.DotLine))
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(QtCore.QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 4, 4)
            painter.end()

    class RowDelegate(QtWidgets.QStyledItemDelegate):
        """Paints chevron, name with date, status chip and result for a run row."""

        def __init__(self, window, text, parent):
            super().__init__(parent)
            self._window = window
            self._text = text

        def _colors(self):
            dark = bool(getattr(self._window, "_dark", False))
            return (
                QtGui.QColor("#e6edf6" if dark else "#11183c"),
                QtGui.QColor("#9faec4" if dark else "#3d4b6b"),
                QtGui.QColor("#223b59" if dark else "#edf4ff"),
                dark,
            )

        def paint(self, painter, option, index):
            window = self._window
            payload = index.siblingAtColumn(COL_CHECK).data(QtCore.Qt.ItemDataRole.UserRole)
            if not isinstance(payload, Mapping):
                return super().paint(painter, option, index)
            ink, muted, panel, dark = self._colors()
            state = history_state(window)
            expanded = str(payload.get("run_dir") or "") in state.expanded
            if expanded or (
                index.row() == state.hover_row
                and not option.state & QtWidgets.QStyle.StateFlag.State_Selected
            ):
                painter.fillRect(option.rect, panel)
            if index.column() == COL_ACTION and state.compact:
                super().paint(painter, option, index)
                return self._paint_compact_name(painter, option, index, payload, ink, muted, dark)
            if index.column() in (COL_CHECK, COL_ACTION, COL_MORE):
                return super().paint(painter, option, index)
            opt = QtWidgets.QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            opt.text = ""
            opt.icon = QtGui.QIcon()
            opt.features &= ~QtWidgets.QStyleOptionViewItem.ViewItemFeature.HasDecoration
            widget = option.widget
            style = widget.style() if widget is not None else QtWidgets.QApplication.style()
            style.drawControl(QtWidgets.QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
            column = index.column()
            rect = QtCore.QRect(option.rect).adjusted(6, 0, -6, 0)
            painter.save()
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            painter.setClipRect(option.rect)
            if column == COL_CHEVRON:
                self._chevron(painter, rect, expanded, muted)
            elif column == COL_NAME and not state.compact:
                self._name(painter, rect, index, payload, ink, muted, False, dark)
            elif column == COL_STATUS:
                self._chip(painter, rect, index, dark, align_center=True)
            elif column == COL_RESULT:
                if payload.get("summary_pending"):
                    from ..presentation.library_history import _paint_loading
                    _paint_loading(painter, option, QtCore, QtGui, window)
                else:
                    painter.setPen(ink)
                    painter.setFont(option.font)
                    elided = QtGui.QFontMetrics(option.font).elidedText(
                        str(index.data() or ""), QtCore.Qt.TextElideMode.ElideRight, rect.width(),
                    )
                    painter.drawText(
                        rect, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                        elided,
                    )
            painter.restore()

        def _paint_compact_name(self, painter, option, index, payload, ink, muted, dark):
            """Small screens: name and "date · result" run under the action column too.

            The action button sits bottom-right, so the text lines keep the room the
            name column alone would not have; the status chip stays in the name column.
            """
            table = option.widget
            name_left = table.columnViewportPosition(COL_NAME)
            name_width = table.columnWidth(COL_NAME)
            union = QtCore.QRect(
                name_left, option.rect.top(), name_width + option.rect.width(), option.rect.height(),
            )
            painter.save()
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            painter.setClipRect(union)
            self._name(
                painter, union.adjusted(6, 0, -6, 0), index.siblingAtColumn(COL_NAME), payload,
                ink, muted, True, dark,
                chip_limit=union.width() - 12 - 8 - (history_state(self._window).primary_width or 0),
            )
            painter.restore()

        def _chevron(self, painter, rect, expanded, color):
            center = rect.center()
            painter.setPen(QtGui.QPen(
                color, 2, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap,
                QtCore.Qt.PenJoinStyle.RoundJoin,
            ))
            x, y = center.x(), center.y()
            if expanded:
                painter.drawPolyline([QtCore.QPointF(x - 4, y - 2), QtCore.QPointF(x, y + 2), QtCore.QPointF(x + 4, y - 2)])
            else:
                painter.drawPolyline([QtCore.QPointF(x - 2, y - 4), QtCore.QPointF(x + 2, y), QtCore.QPointF(x - 2, y + 4)])

        def _name(self, painter, rect, index, payload, ink, muted, compact, dark, chip_limit=None):
            bold = QtGui.QFont(index.data(QtCore.Qt.ItemDataRole.FontRole) or painter.font())
            bold.setBold(True)
            small = QtGui.QFont(painter.font())
            if small.pixelSize() > 0:
                small.setPixelSize(max(11, small.pixelSize() - 1))
            else:
                small.setPointSizeF(max(8.0, small.pointSizeF() - 1))
            name_height = QtGui.QFontMetrics(bold).height()
            small_height = QtGui.QFontMetrics(small).height()
            chip_height = small_height + 8
            total = name_height + small_height + (chip_height + 4 if compact else 0) + 2
            top = rect.top() + max(0, (rect.height() - total) // 2)
            painter.setFont(bold)
            painter.setPen(ink)
            painter.drawText(
                QtCore.QRect(rect.left(), top, rect.width(), name_height),
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                QtGui.QFontMetrics(bold).elidedText(
                    str(index.data() or ""), QtCore.Qt.TextElideMode.ElideRight, rect.width(),
                ),
            )
            when = str(index.data(QtCore.Qt.ItemDataRole.UserRole + 2) or MISSING)
            if compact:
                # Small screens: "date · result" under the name, status chip below.
                result = str(index.siblingAtColumn(COL_RESULT).data() or MISSING)
                if result != MISSING:
                    when = f"{when} · {result}"
            painter.setFont(small)
            painter.setPen(muted)
            painter.drawText(
                QtCore.QRect(rect.left(), top + name_height + 2, rect.width(), small_height),
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                QtGui.QFontMetrics(small).elidedText(when, QtCore.Qt.TextElideMode.ElideRight, rect.width()),
            )
            if compact:
                chip_rect = QtCore.QRect(
                    rect.left(), top + name_height + small_height + 6, rect.width(), chip_height,
                )
                tight = QtGui.QFont(small)
                if tight.pixelSize() > 0:
                    tight.setPixelSize(max(10, tight.pixelSize() - 1))
                else:
                    tight.setPointSizeF(max(7.5, tight.pointSizeF() - 1))
                if chip_limit is not None:
                    chip_rect.setWidth(chip_limit)
                self._chip(
                    painter, chip_rect, index.siblingAtColumn(COL_STATUS), dark,
                    align_center=False, font=tight, pad=8,
                )

        def _chip(self, painter, rect, index, dark, *, align_center, font=None, pad=CHIP_PAD):
            from ..presentation.library_history import _atlas_icon

            label = str(index.data() or "")
            kind = str(index.data(QtCore.Qt.ItemDataRole.UserRole + 3) or "unavailable")
            fg, bg = history_status_colors(kind, dark)
            chip_font = QtGui.QFont(font or painter.font())
            chip_font.setBold(True)
            metrics = QtGui.QFontMetrics(chip_font)
            icon_size = 14
            icon_room = CHIP_ICON_ROOM
            width = min(rect.width(), metrics.horizontalAdvance(label) + pad + icon_room)
            height = metrics.height() + 6
            chip = QtCore.QRect(
                rect.left(), rect.top() + (rect.height() - height) // 2, width, height,
            )
            red, green, blue, alpha = bg[5:-1].split(",")
            color = QtGui.QColor(int(red), int(green), int(blue))
            color.setAlphaF(float(alpha))
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(chip, 10, 10)
            ratio = max(1.0, float(self._window.devicePixelRatioF()))
            pixmap = _atlas_icon(
                QtCore, QtGui, STATUS_ICONS.get(kind, "alert"), self._window, color=fg,
            ).pixmap(QtCore.QSize(icon_size, icon_size), ratio)
            painter.drawPixmap(
                QtCore.QPointF(chip.left() + pad // 2, chip.top() + (height - icon_size) / 2), pixmap,
            )
            painter.setFont(chip_font)
            painter.setPen(QtGui.QColor(fg))
            painter.drawText(
                chip.adjusted(pad // 2 + icon_room, 0, -(pad // 2), 0),
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                metrics.elidedText(
                    label, QtCore.Qt.TextElideMode.ElideRight, max(1, width - pad - icon_room),
                ),
            )
            return width

    return HeaderCheckBox, RowDelegate
