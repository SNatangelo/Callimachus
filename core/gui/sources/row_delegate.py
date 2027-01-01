# core/gui/sources/row_delegate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source-table row delegate, PDF icon and badge item-data roles.

Qt is never imported at import time: the Qt modules are passed to
:func:`build_source_row_delegate`, which builds the classes once per process.
"""
from __future__ import annotations

from functools import lru_cache

from ..guided.theme import _status_badge_surfaces


@lru_cache(maxsize=None)
def build_source_row_delegate(QtCore, QtGui, QtWidgets):
    def pdf_icon(color: str):
        pixmap = QtGui.QPixmap(17, 19)
        pixmap.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setPen(QtGui.QPen(QtGui.QColor(color), 1.3))
        paper = QtGui.QPainterPath()
        paper.moveTo(2, 1)
        paper.lineTo(11, 1)
        paper.lineTo(15, 5)
        paper.lineTo(15, 18)
        paper.lineTo(2, 18)
        paper.closeSubpath()
        painter.drawPath(paper)
        painter.drawLine(11, 1, 11, 5)
        painter.drawLine(11, 5, 15, 5)
        font = painter.font()
        font.setPixelSize(6)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QtCore.QRect(2, 8, 13, 8), QtCore.Qt.AlignmentFlag.AlignCenter, "PDF")
        painter.end()
        return QtGui.QIcon(pixmap)

    def clamp_title(title, font, width, lines=2):
        """Wrap ``title`` at ``width``; elide what does not fit in ``lines`` lines."""
        layout = QtGui.QTextLayout(title, font)
        layout.beginLayout()
        spans = []
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1, width))
            spans.append((line.textStart(), line.textLength()))
        layout.endLayout()
        if len(spans) <= lines:
            return title
        kept = "".join(title[start:start + length] for start, length in spans[:lines - 1])
        tail = title[spans[lines - 1][0]:]
        elided = QtGui.QFontMetrics(font).elidedText(
            tail, QtCore.Qt.TextElideMode.ElideRight, max(1, width))
        return kept + elided

    def title_font(font):
        bold = QtGui.QFont(font)
        bold.setWeight(QtGui.QFont.Weight.DemiBold)
        return bold

    badge_tone_role = int(QtCore.Qt.ItemDataRole.UserRole) + 3
    badge_dark_role = int(QtCore.Qt.ItemDataRole.UserRole) + 4

    class SourceRowDelegate(QtWidgets.QStyledItemDelegate):
        hover_row = -1

        def paint(self, painter, option, index):
            if (
                index.row() == self.hover_row
                and not option.state & QtWidgets.QStyle.StateFlag.State_Selected
            ):
                dark = bool(self.parent().property("darkTheme"))
                painter.fillRect(
                    option.rect, QtGui.QColor("#223b59" if dark else "#edf4ff")
                )
            self._paint_cell(painter, option, index)

        def initStyleOption(self, option, index):  # noqa: N802 - Qt API name
            super().initStyleOption(option, index)
            option.state &= ~QtWidgets.QStyle.StateFlag.State_MouseOver
            # Preserve the flagged item text/data while avoiding a raw warning
            # glyph that some platform fonts render as an empty square.
            if index.column() == 5 and option.text.startswith("⚠ "):
                option.text = option.text[2:]

        def _paint_cell(self, painter, option, index):
            if index.column() == 1:
                cell_option = QtWidgets.QStyleOptionViewItem(option)
                self.initStyleOption(cell_option, index)
                display_text = cell_option.text
                cell_option.text = ""
                style = option.widget.style() if option.widget else QtWidgets.QApplication.style()
                style.drawControl(QtWidgets.QStyle.ControlElement.CE_ItemViewItem,
                                  cell_option, painter, option.widget)
                self._paint_loading_pulse(painter, option, index)
                rect = style.subElementRect(QtWidgets.QStyle.SubElement.SE_ItemViewItemText,
                                            cell_option, option.widget).adjusted(3, 5, -4, -5)
                first, separator, rest = display_text.partition("\n")
                first = clamp_title(first, title_font(cell_option.font), rect.width())
                document = QtGui.QTextDocument()
                document.setDocumentMargin(0)
                document.setDefaultFont(cell_option.font)
                cursor = QtGui.QTextCursor(document)
                primary = QtGui.QTextCharFormat()
                primary.setFontWeight(QtGui.QFont.Weight.DemiBold)
                primary.setForeground(cell_option.palette.color(QtGui.QPalette.ColorRole.Text))
                cursor.insertText(first, primary)
                if separator:
                    cursor.insertBlock()
                    secondary = QtGui.QTextCharFormat()
                    secondary.setFontWeight(QtGui.QFont.Weight.Normal)
                    secondary.setForeground(QtGui.QColor("#afbed4" if self.parent().property("darkTheme") else "#64789f"))
                    cursor.insertText(rest, secondary)
                document.setTextWidth(max(1, rect.width()))
                painter.save()
                painter.setClipRect(rect)
                painter.translate(rect.left(), rect.top() + max(0, (rect.height() - document.size().height()) / 2))
                document.drawContents(painter)
                painter.restore()
                return
            tone = index.data(badge_tone_role)
            if tone and index.column() in (2, 5):
                cell_option = QtWidgets.QStyleOptionViewItem(option)
                self.initStyleOption(cell_option, index)
                display_text = cell_option.text
                cell_option.text = ""
                cell_option.icon = QtGui.QIcon()
                style = (
                    option.widget.style()
                    if option.widget is not None
                    else QtWidgets.QApplication.style()
                )
                style.drawControl(
                    QtWidgets.QStyle.ControlElement.CE_ItemViewItem,
                    cell_option,
                    painter,
                    option.widget,
                )
                self._paint_loading_pulse(painter, option, index)
                if display_text:
                    self._paint_badge(painter, option, index, display_text, str(tone))
                return

            super().paint(painter, option, index)
            self._paint_loading_pulse(painter, option, index)

        def sizeHint(self, option, index):  # noqa: N802 - Qt API name
            size = super().sizeHint(option, index)
            column = index.column()
            if column in (1, 2, 3, 5):
                width = option.rect.width()
                if width <= 0:
                    table = self.parent()
                    if table is not None and hasattr(table, "columnWidth"):
                        width = table.columnWidth(column)
                tone = index.data(badge_tone_role)
                metrics = QtGui.QFontMetrics(option.font)
                display_text = str(
                    index.data(QtCore.Qt.ItemDataRole.DisplayRole) or ""
                )
                if column in (2, 5) and tone:
                    # Badges are always one line of the same height.
                    text_height = metrics.lineSpacing() + 18
                else:
                    text_width = max(
                        24,
                        width - (
                            36 if column in (1, 2, 3) and index.data(
                                QtCore.Qt.ItemDataRole.DecorationRole
                            ) else 12
                        ),
                    )
                    if column == 1:
                        first, separator, rest = display_text.partition("\n")
                        display_text = clamp_title(
                            first, title_font(option.font), text_width) + separator + rest
                    bounds = metrics.boundingRect(
                        QtCore.QRect(0, 0, text_width, 10_000),
                        int(QtCore.Qt.TextFlag.TextWordWrap),
                        display_text,
                    )
                    text_height = bounds.height() + 16
                size.setHeight(max(size.height(), text_height))
            return size

        def _paint_loading_pulse(self, painter, option, index):
            # Selection normally hides item backgrounds. Keep its contrast while
            # allowing the loading cue to remain visible on the selected source.
            pulse = index.data(int(QtCore.Qt.ItemDataRole.UserRole) + 2)
            if pulse is not None and option.state & QtWidgets.QStyle.StateFlag.State_Selected:
                painter.save()
                painter.fillRect(option.rect, pulse)
                painter.restore()

        def _paint_badge(self, painter, option, index, text, tone):
            dark = bool(index.data(badge_dark_role))
            background, border = _status_badge_surfaces(tone, dark=dark)
            foreground = index.data(QtCore.Qt.ItemDataRole.ForegroundRole)
            foreground = (
                foreground.color()
                if isinstance(foreground, QtGui.QBrush)
                else QtGui.QColor("#4b5563")
            )
            metrics = QtGui.QFontMetrics(option.font)
            content = option.rect.adjusted(5, 4, -5, -4)
            max_text_width = max(24, content.width() - 16)
            # One line, one height for every badge; long labels elide (the
            # item tooltip carries the full status).
            fitted = metrics.elidedText(
                " ".join(str(text).split()),
                QtCore.Qt.TextElideMode.ElideRight, max_text_width,
            )
            badge_width = min(
                content.width(),
                max(34, metrics.horizontalAdvance(fitted) + 16),
            )
            badge_height = metrics.lineSpacing() + 8
            badge = QtCore.QRectF(
                content.center().x() - badge_width / 2,
                content.center().y() - badge_height / 2,
                badge_width,
                badge_height,
            )
            painter.save()
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QtGui.QPen(QtGui.QColor(border), 1))
            painter.setBrush(QtGui.QColor(background))
            painter.drawRoundedRect(badge, 8, 8)
            painter.setPen(QtGui.QColor(foreground))
            painter.setFont(option.font)
            text_rect = badge.adjusted(7, 3, -7, -3)
            painter.drawText(
                text_rect,
                int(QtCore.Qt.AlignmentFlag.AlignCenter)
                | int(QtCore.Qt.TextFlag.TextWordWrap),
                fitted,
            )
            painter.restore()

    return SourceRowDelegate, pdf_icon, badge_tone_role, badge_dark_role
