# core/gui/reviews/parse_widgets.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Qt widget classes for the Parse review dialog.

Qt is supplied by the caller; no Qt module is imported at module level.
"""
from __future__ import annotations


def make_review_widgets(QtCore, QtGui, QtWidgets):
    """Return the Parse review widget classes bound to the caller's Qt modules."""

    class OverviewTaskCard(QtWidgets.QPushButton):
        """Button card with explicit keyboard activation outside dialog defaults."""
        def __init__(self, parent=None):
            super().__init__(parent)
            policy = QtWidgets.QSizePolicy(
                QtWidgets.QSizePolicy.Policy.Preferred,
                QtWidgets.QSizePolicy.Policy.Maximum,
            )
            policy.setHeightForWidth(True)
            self.setSizePolicy(policy)
            self._content_fit_pending = False

        def _schedule_content_fit(self):
            if self._content_fit_pending:
                return
            self._content_fit_pending = True
            QtCore.QTimer.singleShot(0, self, self._fit_wrapped_text)

        def _fit_wrapped_text(self):
            self._content_fit_pending = False
            layout = self.layout()
            content = self.contentsRect()
            if layout is None or content.width() <= 0:
                return
            margins = layout.contentsMargins()
            label_width = max(0, content.width() - margins.left() - margins.right())
            heights = []
            for index in range(layout.count()):
                widget = layout.itemAt(index).widget()
                if widget is None:
                    continue
                required = (
                    widget.heightForWidth(label_width)
                    if widget.hasHeightForWidth() else widget.sizeHint().height()
                )
                heights.append(max(widget.minimumSizeHint().height(), required))
            if not heights:
                return
            outer_insets = max(0, self.height() - content.height())
            needed = (
                margins.top() + margins.bottom() + sum(heights)
                + max(0, layout.spacing()) * (len(heights) - 1)
                + outer_insets + 2
            )
            needed = max(self.minimumSizeHint().height(), needed)
            if self.minimumHeight() != needed:
                self.setMinimumHeight(needed)

        def resizeEvent(self, event):  # noqa: N802 - Qt API name
            super().resizeEvent(event)
            self._schedule_content_fit()

        def changeEvent(self, event):  # noqa: N802 - Qt API name
            super().changeEvent(event)
            if event.type() in {
                QtCore.QEvent.Type.FontChange, QtCore.QEvent.Type.StyleChange,
            }:
                self._schedule_content_fit()

        def hasHeightForWidth(self):  # noqa: N802 - Qt API name
            layout = self.layout()
            return layout is not None and layout.hasHeightForWidth()

        def heightForWidth(self, width):  # noqa: N802 - Qt API name
            layout = self.layout()
            if layout is None or not layout.hasHeightForWidth():
                return super().sizeHint().height()
            content_rect = self.contentsRect()
            horizontal_insets = max(0, self.width() - content_rect.width())
            vertical_insets = max(0, self.height() - content_rect.height())
            content_width = max(0, width - horizontal_insets)
            layout_height = layout.heightForWidth(content_width)
            return max(
                super().sizeHint().height(),
                layout_height + vertical_insets,
            )

        def keyPressEvent(self, event):  # noqa: N802 - Qt API name
            if event.key() in {
                QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter,
            } and not event.isAutoRepeat():
                self.click()
                event.accept()
                return
            super().keyPressEvent(event)

    class CandidateRow(QtWidgets.QWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._base_minimum_height = 120
            self._content_fit_pending = False

        def _schedule_content_fit(self):
            if self._content_fit_pending:
                return
            self._content_fit_pending = True
            QtCore.QTimer.singleShot(0, self, self._fit_wrapped_text)

        def _fit_wrapped_text(self):
            self._content_fit_pending = False
            layout = self.layout()
            description = self.findChild(QtWidgets.QLabel, "parseCandidateDescription")
            if layout is None or description is None or description.width() <= 0:
                return
            margins = layout.contentsMargins()
            content_height = max(0, description.heightForWidth(description.width()))
            radio = self.findChild(QtWidgets.QRadioButton)
            if radio is not None:
                content_height = max(content_height, radio.sizeHint().height())
            required_height = max(
                self._base_minimum_height,
                margins.top() + content_height + margins.bottom(),
            )
            if self.minimumHeight() != required_height:
                self.setMinimumHeight(required_height)

        def resizeEvent(self, event):  # noqa: N802 - Qt API name
            super().resizeEvent(event)
            self._schedule_content_fit()

        def changeEvent(self, event):  # noqa: N802 - Qt API name
            super().changeEvent(event)
            if event.type() in {
                QtCore.QEvent.Type.FontChange,
                QtCore.QEvent.Type.StyleChange,
            }:
                self._schedule_content_fit()

        def mousePressEvent(self, event):  # noqa: N802 - Qt API name
            if event.button() == QtCore.Qt.MouseButton.LeftButton:
                event.accept()
                return
            super().mousePressEvent(event)

        def mouseReleaseEvent(self, event):  # noqa: N802 - Qt API name
            if (event.button() == QtCore.Qt.MouseButton.LeftButton
                    and self.rect().contains(event.position().toPoint())
                    and self.radio.isEnabled()):
                self.radio.click()
                event.accept()
                return
            super().mouseReleaseEvent(event)

    class CitedPassage(QtWidgets.QLabel):
        """Keep the original plain text while highlighting its literal marker."""
        def paintEvent(self, event):
            from html import escape
            original = escape(self.text())
            marker = escape(str(self.property("citationMarker") or ""))
            if marker:
                original = original.replace(marker, f'<span style="background-color:#ffe7a3;color:#14243b">{marker}</span>')
            document = QtGui.QTextDocument()
            document.setDocumentMargin(0)
            document.setDefaultFont(self.font())
            foreground = self.palette().color(QtGui.QPalette.ColorRole.WindowText).name()
            document.setHtml(f'<div style="color:{foreground}">{original}</div>')
            document.setTextWidth(self.contentsRect().width())
            painter = QtGui.QPainter(self)
            painter.translate(self.contentsRect().topLeft())
            painter.setPen(self.palette().color(QtGui.QPalette.ColorRole.WindowText))
            context = QtGui.QAbstractTextDocumentLayout.PaintContext()
            context.palette = self.palette()
            if self.hasSelectedText():
                selection = QtGui.QAbstractTextDocumentLayout.Selection()
                selection.cursor = QtGui.QTextCursor(document)
                selection.cursor.setPosition(self.selectionStart())
                selection.cursor.setPosition(
                    self.selectionStart()+len(self.selectedText()),
                    QtGui.QTextCursor.MoveMode.KeepAnchor,
                )
                selection.format.setBackground(self.palette().highlight())
                selection.format.setForeground(self.palette().highlightedText())
                context.selections = [selection]
            document.documentLayout().draw(painter, context)

    return OverviewTaskCard, CandidateRow, CitedPassage
