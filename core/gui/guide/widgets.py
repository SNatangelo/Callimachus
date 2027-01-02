# core/gui/guide/widgets.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Small Qt widget classes shared by the Guide pages (created lazily per Qt binding)."""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=None)
def layout_button_class(QtCore, QtWidgets):
    class GuideLayoutButton(QtWidgets.QPushButton):
        """A push button whose size follows its wrapped content layout."""

        def sizeHint(self):
            layout = self.layout()
            if layout is None:
                return super().sizeHint()
            hint = layout.sizeHint()
            return QtCore.QSize(hint.width() + 2, hint.height() + 2)

        def minimumSizeHint(self):
            layout = self.layout()
            if layout is None:
                return super().minimumSizeHint()
            hint = layout.minimumSize()
            return QtCore.QSize(hint.width() + 2, hint.height() + 2)

        def hasHeightForWidth(self):
            layout = self.layout()
            return bool(layout is not None and layout.hasHeightForWidth())

        def heightForWidth(self, width):
            layout = self.layout()
            if layout is None or not layout.hasHeightForWidth():
                return self.sizeHint().height()
            return layout.heightForWidth(max(0, width - 2)) + 2

    return GuideLayoutButton
