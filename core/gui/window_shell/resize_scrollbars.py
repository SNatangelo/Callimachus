# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Hide scroll area bars while the main window is being resized.

Bars vanish on the first resize event and are restored, to exactly the policies
they had, once no resize event has arrived for ``RESIZE_SETTLE_MS``. Areas whose
policy is not ``AsNeeded`` and areas whose vertical bar is owned by an edge
scrollbar (property ``edgeScrollbarManaged``) are never touched.
"""

RESIZE_SETTLE_MS = 180


def install_resize_scrollbar_suppressor(window, QtCore, QtWidgets, *, settle_ms=RESIZE_SETTLE_MS):
    from shiboken6 import isValid

    as_needed = QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
    always_off = QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff

    class ResizeScrollbarSuppressor(QtCore.QObject):
        def __init__(self):
            super().__init__(window)
            self._disposed = False
            # area -> orientations (vertical, horizontal) hidden by this controller.
            self.hidden = {}
            self.timer = QtCore.QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.setInterval(settle_ms)
            self.timer.timeout.connect(self.restore)
            window.destroyed.connect(self.dispose)
            window.installEventFilter(self)

        def dispose(self, *_args):
            self._disposed = True
            self.hidden.clear()
            if isValid(self.timer):
                self.timer.stop()

        def _live(self):
            if self._disposed:
                return False
            if not (isValid(self) and isValid(window) and isValid(self.timer)):
                self.dispose()
                return False
            return True

        def suppress(self):
            for area in window.findChildren(QtWidgets.QAbstractScrollArea):
                if area in self.hidden or not isValid(area) or not area.isVisible():
                    continue
                if area.property("edgeScrollbarManaged"):
                    continue
                vertical = area.verticalScrollBarPolicy() == as_needed
                horizontal = area.horizontalScrollBarPolicy() == as_needed
                if not (vertical or horizontal):
                    continue
                if vertical:
                    area.setVerticalScrollBarPolicy(always_off)
                if horizontal:
                    area.setHorizontalScrollBarPolicy(always_off)
                self.hidden[area] = (vertical, horizontal)

        def restore(self):
            hidden, self.hidden = self.hidden, {}
            if not self._live():
                return
            for area, (vertical, horizontal) in hidden.items():
                if not isValid(area):
                    continue
                # Only undo our own change; a policy set meanwhile by other code stays.
                if vertical and area.verticalScrollBarPolicy() == always_off:
                    area.setVerticalScrollBarPolicy(as_needed)
                if horizontal and area.horizontalScrollBarPolicy() == always_off:
                    area.setHorizontalScrollBarPolicy(as_needed)

        def eventFilter(self, watched, event):
            if (watched is window and self._live() and window.isVisible()
                    and event.type() == QtCore.QEvent.Type.Resize):
                self.suppress()
                self.timer.start()
            return False

    return ResizeScrollbarSuppressor()
