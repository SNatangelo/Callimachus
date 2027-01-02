# core/gui/presentation/skeleton_sheen.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Single synchronised sheen and the delayed skeleton page shell.

One ``QVariantAnimation`` per skeleton drives every placeholder shape, so the
highlight sweeps the whole outline together.  The shell shows nothing until the
load has lasted ``REVEAL_DELAY_MS``; fast loads therefore never flash it.  The
outline is built when it is revealed and discarded when the page hides, so no
placeholder survives the load it stood in for.  Qt is bound lazily.
"""
from __future__ import annotations

import sys
from functools import lru_cache

SHEEN_DURATION_MS = 1600
REVEAL_DELAY_MS = 300
FADE_MS = 120

_PALETTES = {
    False: ("#d7e2f1", "#eef3fb"),
    True: ("#40516b", "#52647f"),
}


def reduced_motion() -> bool:
    """True when the platform asks applications to avoid non-essential motion."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        enabled = ctypes.c_int(1)
        # SPI_GETCLIENTAREAANIMATION
        if ctypes.windll.user32.SystemParametersInfoW(
            0x1042, 0, ctypes.byref(enabled), 0
        ):
            return not enabled.value
    except Exception:
        pass
    return False


@lru_cache(maxsize=None)
def skeleton_classes(QtCore, QtGui, QtWidgets):
    class Sheen:
        """One looping animation and the shared painting of shapes under it."""

        def __init__(self, owner, dark_getter, on_tick):
            self.dark_getter = dark_getter
            self.on_tick = on_tick
            self.phase = 0.0
            self.static = reduced_motion()
            self.animation = QtCore.QVariantAnimation(owner)
            self.animation.setStartValue(0.0)
            self.animation.setEndValue(1.0)
            self.animation.setDuration(SHEEN_DURATION_MS)
            self.animation.setLoopCount(-1)
            self.animation.valueChanged.connect(self._advance)

        def _advance(self, value):
            self.phase = float(value)
            self.on_tick()

        def start(self):
            if not self.static:
                self.animation.start()

        def stop(self):
            self.animation.stop()

        def paint(self, painter, rect, origin_x, span, radius):
            """Draw one shape; ``origin_x``/``span`` place it in the shared sweep."""
            base_name, highlight_name = _PALETTES[bool(self.dark_getter())]
            base = QtGui.QColor(base_name)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            if self.static or span <= 0:
                painter.setBrush(base)
            else:
                band = max(160.0, span * 0.4)
                centre = -band / 2 + self.phase * (span + band)
                gradient = QtGui.QLinearGradient(
                    centre - band / 2 - origin_x, 0.0, centre + band / 2 - origin_x, 0.0,
                )
                gradient.setColorAt(0.0, base)
                gradient.setColorAt(0.5, QtGui.QColor(highlight_name))
                gradient.setColorAt(1.0, base)
                painter.setBrush(QtGui.QBrush(gradient))
            if radius < 0:
                radius = rect.height() / 2.0
            painter.drawRoundedRect(rect, radius, radius)

    class SkeletonShape(QtWidgets.QWidget):
        def __init__(self, parent, page, radius):
            super().__init__(parent)
            self._page = page
            self._radius = radius
            self.setObjectName("loadingSkeletonShape")
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        def paintEvent(self, _event):
            painter = QtGui.QPainter(self)
            origin = self.mapTo(self._page, QtCore.QPoint(0, 0)).x()
            self._page.sheen.paint(
                painter, QtCore.QRectF(self.rect()), origin,
                self._page.width(), self._radius,
            )

    class SkeletonPage(QtWidgets.QWidget):
        """Hidden placeholder shell: waits, reveals its outline, hands over with a fade."""

        def __init__(self, owner, *, dark_getter, populate, kind):
            super().__init__(owner)
            self.setObjectName("loadingSkeleton")
            self.setProperty("skeletonKind", kind)
            self._populate = populate
            self._content = None
            self._shapes = []
            self._revealed = False
            self._stack = None
            self._on_self = False
            self._fade = None
            self.sheen = Sheen(self, dark_getter, self._tick)
            self._atlas_loading_animations = [self.sheen.animation]
            self._timer = QtCore.QTimer(self)
            self._timer.setSingleShot(True)
            self._timer.setInterval(REVEAL_DELAY_MS)
            self._timer.timeout.connect(self._reveal)
            # Placeholder content never sets the minimum size of the page it covers.
            self.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Ignored,
            )
            layout = QtWidgets.QVBoxLayout(self)
            layout.setContentsMargins(18, 18, 18, 18)

        @property
        def revealed(self) -> bool:
            return self._content is not None

        def new_shape(self, parent, radius=4.0):
            shape = SkeletonShape(parent, self, radius)
            self._shapes.append(shape)
            return shape

        def _tick(self):
            for shape in self._shapes:
                shape.update()

        def _reveal(self):
            if not self.isVisible() or self._content is not None:
                return
            content = QtWidgets.QWidget(self)
            content.setObjectName("loadingSkeletonContent")
            layout = QtWidgets.QVBoxLayout(content)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(12)
            self._content = content
            self._populate(self, content, layout)
            # Short pages clip the outline instead of squeezing its rows together.
            content.setMinimumHeight(layout.minimumSize().height())
            self.layout().addWidget(content)
            content.show()
            self._revealed = True
            self.sheen.start()

        def _discard(self):
            self.sheen.stop()
            self._shapes.clear()
            if self._content is not None:
                content, self._content = self._content, None
                content.hide()
                content.deleteLater()

        def showEvent(self, event):
            super().showEvent(event)
            self._attach_stack()
            self._revealed = False
            if self._content is None:
                self._timer.start()
            else:
                self.sheen.start()

        def hideEvent(self, event):
            self._timer.stop()
            self._discard()
            super().hideEvent(event)

        def event(self, event):
            if event.type() == QtCore.QEvent.Type.ParentChange and hasattr(self, "_stack"):
                self._attach_stack()
            return super().event(event)

        def _attach_stack(self):
            parent = self.parentWidget()
            stack = parent if isinstance(parent, QtWidgets.QStackedWidget) else None
            if stack is self._stack:
                return
            if self._stack is not None:
                try:
                    self._stack.currentChanged.disconnect(self._stack_changed)
                except (RuntimeError, TypeError):
                    pass
            self._stack = stack
            self._on_self = stack is not None and stack.currentWidget() is self
            if stack is not None:
                stack.currentChanged.connect(self._stack_changed)

        def _stack_changed(self, index):
            target = self._stack.widget(index) if self._stack is not None else None
            was_on_self, self._on_self = self._on_self, target is self
            if was_on_self and target is not self and target is not None and self._revealed:
                self._revealed = False
                self._fade_in(target)

        def _fade_in(self, target):
            if self.sheen.static or target.graphicsEffect() is not None:
                return
            effect = QtWidgets.QGraphicsOpacityEffect(target)
            effect.setOpacity(0.0)
            target.setGraphicsEffect(effect)
            animation = QtCore.QPropertyAnimation(effect, b"opacity", effect)
            animation.setDuration(FADE_MS)
            animation.setStartValue(0.0)
            animation.setEndValue(1.0)

            def finish():
                QtCore.QTimer.singleShot(0, lambda: _clear_effect(target, effect))

            animation.finished.connect(finish)
            self._fade = animation
            animation.start()

    def _clear_effect(target, effect):
        try:
            if target.graphicsEffect() is effect:
                target.setGraphicsEffect(None)
        except RuntimeError:
            pass

    return Sheen, SkeletonPage
