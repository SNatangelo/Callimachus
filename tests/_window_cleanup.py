# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Delete the windows a test leaves behind, unless they still run something."""
from __future__ import annotations

import gc
import sys
import time

_GRACE_SECONDS = 10.0


def _application():
    # Never import Qt here: most tests do not use it, and it may be missing.
    widgets = sys.modules.get("PySide6.QtWidgets")
    return widgets and widgets.QApplication.instance()


def open_windows():
    """Parentless windows; a popup or dialog goes with the window that owns it."""
    app = _application()
    return [w for w in app.topLevelWidgets() if w.parent() is None] if app else []


def _running(window):
    from PySide6.QtCore import QProcess, QThread

    return [t for t in window.findChildren(QThread) if t.isRunning()] + [
        p for p in window.findChildren(QProcess)
        if p.state() != QProcess.ProcessState.NotRunning
    ]


def delete_windows_opened_since(before):
    """Delete them and return the names of threads and processes still running.

    ``close()`` only hides a window, and each main window holds 28 MB. It is not
    called here: the test's own isolation is already undone, and closing can
    save settings, ask a question or restart the application. A window with work
    still running is left alone, since Qt aborts the process when it is deleted.
    """
    windows = [w for w in open_windows() if not any(w is old for old in before)]
    if not windows:
        return []
    from PySide6.QtCore import QCoreApplication, QEvent

    deadline = time.monotonic() + _GRACE_SECONDS
    while any(map(_running, windows)) and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    left = []
    for window in windows:
        busy = _running(window)
        if busy:
            left += [
                f"{type(item).__name__} {item.objectName()!r} of {type(window).__name__}"
                for item in busy
            ]
        else:
            window.deleteLater()
    del windows, window
    # processEvents() leaves deferred deletions alone outside an event loop.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    # Calls the window had queued now fail with "already deleted". Let them do so
    # here: raised inside the next test's QTest.qWait(), such an error makes PySide
    # 6.12 release a Python override once too often, and a later collection crashes.
    QCoreApplication.processEvents()
    gc.collect()
    return left
