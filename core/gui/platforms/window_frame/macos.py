# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""macOS native-titlebar setup and safe-area layout operations."""
from __future__ import annotations


def safe_area_margins(target, QtCore):
    handle = target.windowHandle()
    return handle.safeAreaMargins() if handle is not None else QtCore.QMargins()


def update_main_safe_area(window):
    # Branding is ordinary client content below the native titlebar.
    header = window.brand_logo.parentWidget()
    header.layout().setContentsMargins(10, 6, 10, 6)
    shell = window.centralWidget()
    if shell is not None and shell.layout() is not None:
        layout = shell.layout()
        margins = layout.contentsMargins()
        top = 0 if window.isFullScreen() else 8
        if margins.top() != top:
            layout.setContentsMargins(
                margins.left(), top, margins.right(), margins.bottom(),
            )


def install_macos_frame(target, QtCore, *, expanded=False, main=False):
    # Use integer masks: enum inversion may omit unrelated Qt hints.
    cleared = (
        QtCore.Qt.WindowType.FramelessWindowHint
        | QtCore.Qt.WindowType.ExpandedClientAreaHint
        | QtCore.Qt.WindowType.NoTitleBarBackgroundHint
    )
    flags = QtCore.Qt.WindowType(int(target.windowFlags()) & ~int(cleared))
    flags |= QtCore.Qt.WindowType.WindowCloseButtonHint
    flags |= QtCore.Qt.WindowType.WindowTitleHint
    if expanded:
        flags |= QtCore.Qt.WindowType.ExpandedClientAreaHint
        flags |= QtCore.Qt.WindowType.NoTitleBarBackgroundHint
    target.setWindowFlags(flags)
    if not main:
        target.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, False,
        )
    if expanded:
        target.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_LayoutOnEntireRect, True,
        )
    if main:
        target.setUnifiedTitleAndToolBarOnMac(False)
        target.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, False)
        central = target.centralWidget()
        if central is not None:
            central.setAttribute(
                QtCore.Qt.WidgetAttribute.WA_LayoutOnEntireRect, False,
            )
