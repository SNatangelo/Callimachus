# core/gui/presentation/source_overlay.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The source detail pane: beside the table on wide pages, over it on compact ones."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DetailHeader:
    """The navigation row at the top of the detail pane."""

    layout: Any
    back: Any
    title: Any
    split: Any
    next: Any


class SourceDetailOverlay:
    """Own whether the pane is compact and open, and where it is while it slides.

    The rest of the desktop reads both states from the window; they are written
    there only here. A wide pane is never "open": it is part of the page.
    """

    def __init__(self, window, *, viewport, splitter, pane, header, text,
                 QtCore, QtGui, QtWidgets):
        self.window = window
        self.viewport = viewport
        self.splitter = splitter
        self.pane = pane
        self.header = header
        self.text = text
        self.QtCore = QtCore
        self.QtGui = QtGui
        self.QtWidgets = QtWidgets
        self._set_open(False)
        self._set_compact(False)
        self._wide_sizes = [670, 550]
        self.animation = QtCore.QPropertyAnimation(pane, b"geometry", window)
        self.animation.setDuration(200)
        self.animation.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
        self.animation.finished.connect(self._finish_slide)

    def _set_open(self, value):
        self.is_open = value
        self.window._atlas_source_detail_overlay_open = value

    def _set_compact(self, value):
        self.is_compact = value
        self.window._atlas_source_detail_compact = value

    def _covering(self):
        return self.viewport.rect()

    def _offscreen(self, target=None):
        target = target or self._covering()
        return self.QtCore.QRect(target.width(), target.y(), target.width(), target.height())

    def _is_sliding(self):
        return self.animation.state() == self.QtCore.QAbstractAnimation.State.Running

    def show(self):
        if not self.is_compact:
            self.pane.show()
            self.sync_header()
            return
        if self.is_open:
            # Advancing to another source keeps the panel stationary.
            self.animation.stop()
            self.pane.setGeometry(self._covering())
            self.pane.show()
            self.pane.raise_()
            self.sync_header()
            return
        if self._is_sliding():
            self.animation.stop()
        target = self._covering()
        self.pane.setParent(self.viewport)
        if not self.pane.isVisible():
            self.pane.setGeometry(self._offscreen(target))
        else:
            self._keep_place(target)
        self._set_open(True)
        self.pane.show()
        self.pane.raise_()
        self.sync_header()
        self._slide(target, self.QtCore.QEasingCurve.Type.OutCubic)

    def hide(self, *, immediate=False):
        if self._is_sliding():
            self.animation.stop()
        self._set_open(False)
        self.sync_header()
        if not self.is_compact or self.pane.parentWidget() is not self.viewport:
            return
        target = self._covering()
        if immediate or not self.pane.isVisible():
            self.pane.hide()
            self.pane.setGeometry(self._offscreen(target))
            return
        self.pane.show()
        self.pane.raise_()
        self._slide(self._offscreen(target), self.QtCore.QEasingCurve.Type.InOutCubic)

    def reset(self):
        self.hide(immediate=True)

    def _keep_place(self, target):
        """Follow a new page size without moving sideways."""
        self.pane.setGeometry(self.QtCore.QRect(
            self.pane.geometry().x(), target.y(), target.width(), target.height()
        ))

    def _slide(self, end, curve):
        self.animation.setEasingCurve(curve)
        self.animation.setStartValue(self.pane.geometry())
        self.animation.setEndValue(end)
        self.animation.start()

    def _finish_slide(self):
        target = self._covering()
        if self.is_compact and self.is_open:
            self.pane.setGeometry(target)
            self.pane.show()
            self.pane.raise_()
        elif self.is_compact:
            self.pane.setGeometry(self._offscreen(target))
            self.pane.hide()

    def viewport_resized(self):
        if self.pane.parentWidget() is not self.viewport:
            return
        target = self._covering()
        if self._is_sliding():
            self.animation.setEndValue(target if self.is_open else self._offscreen(target))
            self._keep_place(target)
        elif self.is_open:
            self.pane.setGeometry(target)
        else:
            self.pane.setGeometry(self._offscreen(target))

    def set_compact(self, compact):
        """Move the pane to where a compact or a wide page shows it."""
        self.pane.layout().setContentsMargins(
            12 if compact else 24,
            8 if compact else 0,
            12 if compact else 0,
            12 if compact else 0,
        )
        if compact != self.is_compact:
            self.animation.stop()
            if compact:
                self._become_compact()
            else:
                self._become_wide()
        elif compact:
            self.sync_header()
            if self.pane.parentWidget() is self.viewport:
                if self.is_open:
                    if not self._is_sliding():
                        self.pane.setGeometry(self._covering())
                    self.pane.show()
                    self.pane.raise_()
                else:
                    self.pane.setGeometry(self._offscreen())
                    self.pane.hide()
        else:
            self.sync_header()
            if self.pane.parentWidget() is not self.splitter:
                self._return_to_splitter()
                self.splitter.setSizes(self._wide_sizes)
            self.pane.show()

    def keep_wide_sizes(self):
        """Remember the split the user chose by dragging the divider.

        Only a drag says what the user wants: a hidden page is laid out at a
        placeholder width, and a narrow one is held by its minimum widths.
        """
        if not self.is_compact:
            self._wide_sizes = self.splitter.sizes()

    def restore_wide_sizes(self):
        """Divide the width the splitter has just taken as chosen, or by design."""
        if not self.is_compact:
            self.splitter.setSizes(self._wide_sizes)

    def _become_compact(self):
        detail = getattr(self.window, "_detail_dialog", None)
        was_open = bool(detail is not None and detail[0].isVisible())
        self.pane.hide()
        self.pane.setParent(self.viewport)
        self.pane.setGeometry(self._offscreen())
        self._set_compact(True)
        self.sync_header()
        if was_open:
            self.show()

    def _become_wide(self):
        self._set_open(False)
        self._return_to_splitter()
        self._set_compact(False)
        self.splitter.setStretchFactor(0, 55)
        self.splitter.setStretchFactor(1, 45)
        self.splitter.setSizes(self._wide_sizes)
        self.pane.show()
        self.sync_header()

    def _return_to_splitter(self):
        self.pane.hide()
        self.pane.setParent(self.splitter)
        self.splitter.setOrientation(self.QtCore.Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.pane)

    def sync_header(self):
        """Match the navigation row and the open summary to the page width."""
        self._sync_back_button()
        detail = getattr(self.window, "_detail_dialog", None)
        self.header.back.setVisible(self.is_compact and self.is_open)
        self._sync_split_button(detail)
        detail_open = detail is not None and not detail[0].isHidden()
        self.header.title.setVisible(not self.is_compact and not detail_open)
        if not self.is_compact:
            self.pane.layout().setContentsMargins(
                0 if detail_open else 24, 0, 0, 0,
            )
        if detail is not None:
            self._sync_summary(detail)
        if not self.is_compact:
            self.header.next.hide()
        update_navigation = getattr(self.window, "_update_source_detail_navigation", None)
        if update_navigation is not None:
            update_navigation()

    def _back_label(self):
        phase = str(getattr(self.window, "_atlas_current_phase", "") or "")
        if phase in {"report", "done"} and getattr(self.window, "_display_references_only", False):
            phase = "resolve"
        else:
            phase = {"gaps":"verify", "style":"verify", "web_research":"verify", "report":"verify", "done":"verify"}.get(phase, phase)
        return self.text.get("source_detail_back_to_phase", "Back to {phase}").format(
            phase=self.text.get("phase_" + phase, self.text.get("tab_analysis", "Analysis")))

    def _sync_back_button(self):
        from core.gui.shell.navigation import set_back_button_presentation
        header = self.header
        set_back_button_presentation(
            header.back, self.QtCore, self.QtGui, label=self._back_label(),
            dark=bool(getattr(self.window, "_dark", False)),
            active=self.is_compact, text="",
        )
        # Full-page card: the arrow sits inside the same 24 px gutter as the text.
        header.layout.setContentsMargins(
            12 if self.is_compact else 0, 4 if self.is_compact else 0,
            12 if self.is_compact else 0, 4 if self.is_compact else 0,
        )
        if self.is_compact:
            for button in (header.back, header.next):
                button.ensurePolished()
            shared_height = max(
                44,
                header.back.sizeHint().height(),
                header.back.minimumSizeHint().height(),
                header.next.sizeHint().height(),
                header.next.minimumSizeHint().height(),
            )
            for button in (header.back, header.next, header.split):
                button.setFixedHeight(shared_height)

    def _sync_split_button(self, detail):
        split = self.header.split
        summary_split = None if detail is None else detail[0].findChild(
            self.QtWidgets.QPushButton, "splitSourceDetailButton",
        )
        if summary_split is not None:
            split.setText(summary_split.text())
            split.setToolTip(summary_split.toolTip())
            split.setAccessibleName(summary_split.accessibleName())
            split.setIcon(summary_split.icon())
            split.setIconSize(summary_split.iconSize())
            for name in ("atlasIcon", "atlasIconSize"):
                split.setProperty(name, summary_split.property(name))
        split.setVisible(self.is_compact and self.is_open and summary_split is not None)

    def _sync_summary(self, detail):
        QtWidgets = self.QtWidgets
        dialog, view, row = detail[0], detail[1], detail[2]
        summary_header = dialog.findChild(QtWidgets.QWidget, "sourceDetailSummaryHeader")
        if summary_header is not None:
            # Compact: Split sits on the navigation row, title and X go.
            summary_header.setVisible(not self.is_compact)
            for kind, name in (
                (QtWidgets.QLabel, "sourceDetailHeadingTitle"),
                (QtWidgets.QFrame, "sourceDetailActionSeparator"),
                (QtWidgets.QToolButton, "sourceDetailClose"),
            ):
                child = summary_header.findChild(kind, name)
                if child is not None:
                    child.setVisible(not self.is_compact)
        layout = dialog.layout()
        if layout is not None:
            layout.setContentsMargins(
                *((0, 0, 0, 0) if self.is_compact else (20, 16, 20, 24))
            )
            layout.setSpacing(0 if self.is_compact else 16)
        view.setViewportMargins(
            *((24, 18, 24, 18) if self.is_compact else (0, 0, 0, 0))
        )
        # The overlay covers the page, so on compact pages the window-edge
        # bar scrolls the summary instead of the hidden page: one bar.
        edge = getattr(self.window, "_atlas_analysis_edge_scrollbar", None)
        if edge is not None:
            managed = any(scroll is view for scroll in edge.scrolls)
            if self.is_compact and not managed:
                view.setVerticalScrollBarPolicy(
                    self.QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
                )
                edge.add_scroll(view)
            elif not self.is_compact and managed:
                edge.remove_scroll(view)
        heading_in_view = row.get("_source_summary_heading_in_view")
        if heading_in_view is not None and bool(heading_in_view) != self.is_compact:
            scroll_position = view.verticalScrollBar().value()
            render_summary = getattr(self.window, "_render_source_summary", None)
            if render_summary is not None:
                render_summary(view, row)
                view.verticalScrollBar().setValue(scroll_position)


def install_source_detail_overlay(window, *, viewport, splitter, pane, header, text,
                                  QtCore, QtGui, QtWidgets):
    """Create the overlay and publish the names the desktop calls it by."""
    overlay = SourceDetailOverlay(
        window, viewport=viewport, splitter=splitter, pane=pane, header=header,
        text=text, QtCore=QtCore, QtGui=QtGui, QtWidgets=QtWidgets,
    )

    class ViewportWatcher(QtCore.QObject):
        def eventFilter(self, watched, event):
            if watched is viewport and event.type() == QtCore.QEvent.Type.Resize:
                overlay.viewport_resized()
            elif watched is splitter and event.type() == QtCore.QEvent.Type.Resize:
                overlay.restore_wide_sizes()
            return False

    watcher = ViewportWatcher(window)
    viewport.installEventFilter(watcher)
    splitter.installEventFilter(watcher)
    splitter.splitterMoved.connect(lambda *_: overlay.keep_wide_sizes())
    window._atlas_source_detail_overlay_watcher = watcher
    # The window keeps the overlay alive: the animation only refers to it.
    window._atlas_source_detail_overlay = overlay
    window._atlas_source_detail_overlay_animation = overlay.animation
    window._atlas_show_source_detail_overlay = overlay.show
    window._atlas_hide_source_detail_overlay = overlay.hide
    window._atlas_reset_source_detail_overlay = overlay.reset
    window._atlas_sync_detail_header = overlay.sync_header
    return overlay
