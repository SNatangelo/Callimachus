# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Startup notice shown when Chrome may not reach the macOS native host."""
from __future__ import annotations

from typing import Any, Mapping


def show_chrome_access_startup_notice(
    window: Any, QtCore: Any, QtGui: Any, QtWidgets: Any,
    text: Mapping[str, str], *, dark: bool,
) -> Any | None:
    """Show the non-modal Chrome-access warning once per launch, or None.

    The notice stays non-modal so it never blocks the main window, but it is
    a Tool window: on macOS that is a floating panel kept above the app's
    other windows, so the main window activated at launch cannot cover it.
    """
    if getattr(window, "_chrome_access_notice_shown", False):
        return None
    window._chrome_access_notice_shown = True
    from core.app.browser_capture.install import native_host_access_issue
    issue = native_host_access_issue()
    message = text.get(f"guided_fetch_connection_access_{issue}") if issue else None
    if not message:
        return None
    from .messages import compact_message_dialog
    dialog = compact_message_dialog(
        window, QtCore, QtGui, QtWidgets,
        title=text["app_title"], message=message, dark=dark,
        confirm_label=text["close"], icon_name="warning",
        object_name="chromeAccessNotice",
    )
    dialog.setModal(False)
    dialog.setWindowFlag(QtCore.Qt.WindowType.Tool, True)
    dialog.finished.connect(dialog.deleteLater)
    window._chrome_access_notice = dialog
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
