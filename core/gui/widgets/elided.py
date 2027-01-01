# core/gui/widgets/elided.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Label and button that elide their caption instead of clipping it.

Qt is never imported at import time: the Qt modules are passed to
:func:`build_elided_widgets`, which builds the classes once per process.
"""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=None)
def build_elided_widgets(QtCore, QtWidgets):
    class ElidedLabel(QtWidgets.QLabel):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._full_text = ""

        def set_full_text(self, text: str):
            self._full_text = text
            self.setToolTip(text)
            self.setAccessibleName(text)
            self.setAccessibleDescription(text)
            self._refresh_elided_text()

        def full_text(self) -> str:
            return self._full_text

        def resizeEvent(self, event):  # noqa: N802 - Qt API name
            super().resizeEvent(event)
            self._refresh_elided_text()

        def _refresh_elided_text(self):
            visible = self.fontMetrics().elidedText(
                self._full_text,
                QtCore.Qt.TextElideMode.ElideRight,
                max(0, self.contentsRect().width()),
            )
            super().setText(visible)

    class ElidedButton(QtWidgets.QPushButton):
        """Push button whose caption elides instead of clipping when narrow."""

        def __init__(self, parent=None):
            super().__init__(parent)
            self._full_text = ""

        def setText(self, text):  # noqa: N802 - Qt API name
            self._full_text = str(text)
            self.setAccessibleName(self._full_text)
            self._refresh_elided_text()

        def full_text(self) -> str:
            return self._full_text

        def resizeEvent(self, event):  # noqa: N802 - Qt API name
            super().resizeEvent(event)
            self._refresh_elided_text()

        def _chrome_width(self) -> int:
            """Width the style adds around the caption (padding, border, icon)."""
            shown = QtWidgets.QPushButton.text(self)
            return (
                super().sizeHint().width()
                - self.fontMetrics().horizontalAdvance(shown)
            )

        def sizeHint(self):  # noqa: N802 - Qt API name
            # Ideal width follows the full caption, not the elided one: sizing
            # from the shown text would shrink the button after each elision.
            hint = super().sizeHint()
            shown = QtWidgets.QPushButton.text(self)
            if self._full_text and shown != self._full_text:
                metrics = self.fontMetrics()
                hint.setWidth(
                    hint.width()
                    + metrics.horizontalAdvance(self._full_text)
                    - metrics.horizontalAdvance(shown)
                )
            return hint

        def minimumSizeHint(self):  # noqa: N802 - Qt API name
            # A narrow layout may still shrink the button: the caption elides.
            hint = super().minimumSizeHint()
            hint.setWidth(min(hint.width(), self._chrome_width() + 48))
            return hint

        def _refresh_elided_text(self):
            visible = self._full_text
            available = self.width() - self._chrome_width()
            if self.isVisible() and available >= 48:
                visible = self.fontMetrics().elidedText(
                    self._full_text,
                    QtCore.Qt.TextElideMode.ElideRight,
                    available,
                )
            super().setText(visible)

        def showEvent(self, event):  # noqa: N802 - Qt API name
            super().showEvent(event)
            self._refresh_elided_text()

    return ElidedLabel, ElidedButton
