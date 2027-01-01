# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""One automatic release check per launch for GitHub distributions.

The check runs on a daemon thread shortly after the window is first shown and
reports back through a queued signal owned by the window.  A failed check is
only logged: the optional notice simply never appears.  Qt is bound lazily so
this module imports without PySide6.
"""

from __future__ import annotations

import logging
import threading
from functools import lru_cache

from core.app import release_updates

_LOG = logging.getLogger(__name__)

STARTUP_DELAY_MS = 1500


@lru_cache(maxsize=None)
def _startupupdatecheck_class(QtCore):
    class StartupUpdateCheck(QtCore.QObject):
        found = QtCore.Signal(object)

        def __init__(self, window, version):
            super().__init__(window)
            self._window = window
            self._version = version
            self._scheduled = False
            self.found.connect(self._deliver)
            window.installEventFilter(self)

        def eventFilter(self, watched, event):
            if (
                not self._scheduled and watched is self._window
                and event.type() == QtCore.QEvent.Type.Show
            ):
                self._scheduled = True
                QtCore.QTimer.singleShot(STARTUP_DELAY_MS, self, self._start)
            return False

        def _start(self):
            if self._window._load_closed:
                return
            threading.Thread(target=self._check_in_background, daemon=True).start()

        def _check_in_background(self):
            try:
                latest = release_updates.check_for_update(self._version)
            except Exception as exc:
                _LOG.debug("Startup update check failed: %s", type(exc).__name__)
                return
            if latest is None:
                return
            try:
                self.found.emit(latest)
            except RuntimeError:
                # The window can be destroyed while the request is pending.
                pass

        @QtCore.Slot(object)
        def _deliver(self, latest):
            if not self._window._load_closed:
                self._window._on_version_checked(latest)

    return StartupUpdateCheck


def install_startup_update_check(window, QtCore, *, version, resources):
    """Arm the once-per-launch check; return ``None`` outside GitHub builds."""
    if not release_updates.is_github_distribution(resources):
        return None
    return _startupupdatecheck_class(QtCore)(window, version)
