# core/gui/reviews/parse_layout.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Workspace mode, compact detail animation and compact reflow."""
from __future__ import annotations


def make_layout_controller(QtCore, QtWidgets):
    """Return the layout section controller class bound to one dialog's inputs."""

    class LayoutController:
        """Workspace mode, compact detail animation and compact reflow.

        State stays on the window.
        """

        def __init__(self, window):
            self.window = window

        def _workspace_resized(self):
            window = self.window
            if not hasattr(window, "workspace"):
                return
            rect = window.workspace.rect()
            window.overview_scroll.setGeometry(rect)
            if not window._compact_animation:
                window.detail_panel.setGeometry(rect)
            if hasattr(window, "_detail_edge_scrollbar"):
                window._detail_edge_scrollbar.schedule()

        def _apply_workspace_mode(self):
            window = self.window
            window._compact_mode = window.width() < 760
            rect = window.workspace.rect()
            window.overview_scroll.setGeometry(rect)
            window.detail_panel.setGeometry(rect)
            window.tab_row.setVisible(not window._compact_mode)
            if window._summary_visible():
                window.overview_scroll.setEnabled(True)
                window.overview_scroll.show()
                window.overview_scroll.raise_()
                window.detail_panel.hide()
                window.compact_navigation.hide()
            else:
                window.overview_scroll.setEnabled(False)
                window.overview_scroll.hide()
                window.detail_panel.setEnabled(True)
                window.detail_panel.show()
                window.detail_panel.raise_()
                window.compact_navigation.setVisible(window._compact_mode)
            window._update_view_chrome()
            window._update_compact_navigation()
            if window._compact_mode and not window._summary_visible():
                window._schedule_compact_source_fit()
            if hasattr(window, "_detail_edge_scrollbar"):
                window._detail_edge_scrollbar.schedule()

        def _animate_compact_detail(self, *, opening: bool):
            window = self.window
            was_animating = window._compact_animation is not None
            current_rect = window.detail_panel.geometry()
            if window._compact_animation is not None:
                window._stop_compact_animation()
            rect = window.workspace.rect()
            offscreen = QtCore.QRect(
                rect.right() + 1, rect.top(), rect.width(), rect.height()
            )
            if was_animating:
                start = current_rect
            elif opening:
                start = offscreen
            else:
                start = rect
            end = (
                rect
                if opening else
                offscreen
            )
            if rect.width() <= 0 or rect.height() <= 0:
                window._compact_detail_open = window._compact_transition_target
                window._apply_workspace_mode()
                if window._compact_detail_open:
                    window._schedule_compact_source_fit()
                else:
                    window._restore_overview_focus()
                return
            animation = QtCore.QPropertyAnimation(
                window.detail_panel, b"geometry", window
            )
            animation.setDuration(200)
            animation.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
            animation.setStartValue(start)
            animation.setEndValue(end)
            animation.finished.connect(
                lambda active=animation: window._finish_compact_animation(active)
            )
            window._compact_animation = animation
            window.detail_panel.setGeometry(start)
            animation.start()

        def _finish_compact_animation(self, animation):
            window = self.window
            if animation is not window._compact_animation:
                return
            window._compact_animation = None
            animation.deleteLater()
            window._compact_detail_open = window._compact_transition_target
            window._apply_workspace_mode()
            if window._compact_detail_open:
                window._schedule_compact_source_fit()
            else:
                window._restore_overview_focus()

        def _stop_compact_animation(self):
            window = self.window
            animation = window._compact_animation
            if animation is None:
                return
            window._compact_animation = None
            animation.stop()
            animation.deleteLater()
            window._compact_detail_open = window._compact_transition_target

        def _restore_overview_focus(self):
            window = self.window
            window.overview_scroll.setEnabled(True)
            window.overview_scroll.show()
            window.overview_scroll.raise_()
            window.overview_scroll.verticalScrollBar().setValue(
                window._overview_scroll_value
            )
            card = next((
                item for item in window._overview_cards
                if item.property("taskId") == window._overview_focus_task_id
            ), None)
            if card is not None:
                card.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)

        def _reflow_compact_layout(self):
            window = self.window
            compact = window.width() < 760
            window._compact_mode = compact
            if getattr(window, "_atlas_embedded", False):
                window.layout().setContentsMargins(
                    *((8, 12, 8, 0) if compact else (30, 26, 30, 0))
                )
            # One left edge for header, tabs, task content and footer; only
            # filled boxes keep an inner padding. Embedded in the page the
            # page margin is that edge; a standalone dialog gets one gutter.
            gutter = 0 if compact or getattr(window, "_atlas_embedded", False) else 18
            window.overview_layout.setContentsMargins(gutter, 8, gutter, 16)
            window._header_layout.setContentsMargins(gutter, 0, gutter, 0)
            window._tab_row_layout.setContentsMargins(gutter, 0, gutter, 0)
            window.detail_panel.layout().setContentsMargins(gutter, 0, gutter, 0)
            window.detail_layout.setContentsMargins(
                *((0, 12, 8, 12) if compact else (0, 12, 12, 12))
            )
            window._footer_layout.setContentsMargins(
                *((8, 12, 8, 12) if compact else (gutter, 16, gutter, 16))
            )
            direction = (
                QtWidgets.QBoxLayout.Direction.TopToBottom
                if compact else QtWidgets.QBoxLayout.Direction.LeftToRight
            )
            window._footer_layout.setDirection(direction)
            action_width = (
                window.close_button.sizeHint().width()
                + window.resume_button.sizeHint().width()
                + window._footer_actions_layout.spacing()
            )
            available = max(0, window.width() - 36)
            window._footer_actions_layout.setDirection(
                QtWidgets.QBoxLayout.Direction.LeftToRight
                if action_width <= available
                else QtWidgets.QBoxLayout.Direction.TopToBottom
            )
            for row in getattr(window, "_field_rows", {}).values():
                row.setDirection(direction)
            for container in window.findChildren(QtWidgets.QWidget, "parseReviewBinaryActions"):
                row = container.layout()
                if row is not None and not container.property("stackedChoices"):
                    row.setDirection(direction)
            window._align_field_labels()
            for splitter in window.findChildren(QtWidgets.QSplitter, "parseAssignmentColumns"):
                orientation = (
                    QtCore.Qt.Orientation.Vertical if compact
                    else QtCore.Qt.Orientation.Horizontal
                )
                orientation_changed = splitter.orientation() != orientation
                first_setup = splitter.property("parseCompactLayout") is None
                if orientation_changed:
                    splitter.setOrientation(orientation)
                if orientation_changed or first_setup:
                    left = splitter.widget(0)
                    right = splitter.widget(1)
                    left.layout().setContentsMargins(0, 12, 0 if compact else 24, 18)
                    right.layout().setContentsMargins(0 if compact else 26, 12, 0, 0)
                    left.setStyleSheet(
                        "QFrame#parseAssignmentTarget { border: 0; }" if compact else ""
                    )
                    if compact:
                        # In portrait mode the original passage should take
                        # only its natural wrapped height; the alternatives
                        # and decision controls use the remaining scroll area.
                        left.setMinimumHeight(0)
                        splitter.setStretchFactor(0, 0)
                        splitter.setStretchFactor(1, 1)
                        splitter.setSizes([
                            0,
                            max(1, splitter.height()),
                        ])
                    else:
                        target = left.findChild(
                            QtWidgets.QWidget, "parseReviewOriginalText"
                        )
                        if target is not None:
                            for label in target.findChildren(QtWidgets.QLabel):
                                if label.objectName() != "parseReviewSectionHeading":
                                    label.setMinimumHeight(0)
                        left.setMinimumHeight(340)
                        splitter.setStretchFactor(0, 1)
                        splitter.setStretchFactor(1, 1)
                        splitter.setSizes([440, 440])
                    splitter.setProperty("parseCompactLayout", compact)
            if compact:
                window._schedule_compact_source_fit()
            window._update_compact_navigation()

        def _schedule_compact_source_fit(self):
            window = self.window
            if window._compact_source_fit_pending:
                return
            window._compact_source_fit_pending = True
            QtCore.QTimer.singleShot(0, window, window._fit_compact_assignment_targets)

        def _fit_compact_assignment_targets(self):
            window = self.window
            window._compact_source_fit_pending = False
            if window.width() >= 760:
                return
            window.detail_panel.layout().activate()
            window.detail_layout.invalidate()
            window.detail_layout.activate()
            for splitter in window.findChildren(
                QtWidgets.QSplitter, "parseAssignmentColumns"
            ):
                if splitter.orientation() != QtCore.Qt.Orientation.Vertical:
                    continue
                left = splitter.widget(0)
                target = left.findChild(
                    QtWidgets.QWidget, "parseReviewOriginalText"
                )
                left_layout = left.layout()
                target_layout = target.layout() if target is not None else None
                if target is None or left_layout is None or target_layout is None:
                    continue

                # A prior narrow width may have left a tall label minimum.
                # Clear it before measuring the settled child width again.
                left.setMinimumHeight(0)
                source_labels = [
                    label for label in target.findChildren(QtWidgets.QLabel)
                    if label.objectName() != "parseReviewSectionHeading"
                ]
                for label in source_labels:
                    label.setMinimumHeight(0)
                target_layout.invalidate()
                target_layout.activate()
                left_layout.invalidate()
                left_layout.activate()

                widths_ready = True
                for label in source_labels:
                    width = label.width()
                    if width <= 0:
                        widths_ready = False
                        continue
                    required_height = (
                        label.heightForWidth(width)
                        if label.hasHeightForWidth()
                        else label.sizeHint().height()
                    )
                    label.setMinimumHeight(max(0, required_height))
                if not widths_ready:
                    continue

                target_layout.invalidate()
                target_layout.activate()
                left_layout.invalidate()
                left_layout.activate()
                required_card_height = max(
                    left.minimumSizeHint().height(),
                    left_layout.sizeHint().height(),
                )
                left.setMinimumHeight(required_card_height)
                left.updateGeometry()
                splitter.updateGeometry()

    return LayoutController
