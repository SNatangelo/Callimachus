# core/gui/guided/compact_drawer.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch compact detail drawer and page switching (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=None)
def build_compact_drawer_controller(QtCore, QtWidgets):
    class CompactDrawerController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def set_compact_drawer_mode(self, compact: bool):
            window = self._window
            if compact == window._compact_drawer_mode or not hasattr(window, "detail_panel"):
                return
            central = window.centralWidget()
            if compact:
                sizes = window.detail_splitter.sizes()
                if len(sizes) == 2 and sizes[1] > 0:
                    window._last_wide_splitter_sizes = sizes
            window._stop_compact_drawer_animation()
            window._compact_drawer_open = False
            window._set_compact_background_focusable(True)
            window.compact_navigation.hide()
            window.detail_panel.hide()
            if compact:
                window.detail_panel.setMinimumWidth(0)
                window.detail_panel.layout().setContentsMargins(8, 8, 8, 0)
                window.detail_panel.setParent(central)
                window.detail_panel.setGeometry(central.rect())
            else:
                window.detail_panel.setMinimumWidth(0)
                window.detail_panel.layout().setContentsMargins(0, 0, 0, 0)
                window.detail_panel.setParent(window.detail_splitter)
                if window.detail_splitter.indexOf(window.detail_panel) < 0:
                    window.detail_splitter.addWidget(window.detail_panel)
                window.detail_panel.show()
            window._compact_drawer_mode = compact
            window._update_overview_navigation()
            if (
                compact
                and window._current_ref_id is not None
                and (
                    window.detail_page_stack.currentWidget() is window.detail_scroll
                    if window._uses_overview else window._embedded_split_initialized
                )
            ):
                window._animate_compact_drawer(opening=True, duration=0)

        def set_compact_background_focusable(self, focusable: bool):
            window = self._window
            if focusable:
                for widget, policy in window._compact_drawer_focus_policies:
                    try:
                        widget.setFocusPolicy(policy)
                    except RuntimeError:
                        pass
                window._compact_drawer_focus_policies.clear()
                return
            if window._compact_drawer_focus_policies:
                return
            background_widgets = [window.source_panel, window.guided_fetch_footer]
            background_widgets.extend(window.source_panel.findChildren(QtWidgets.QWidget))
            background_widgets.extend(
                window.guided_fetch_footer.findChildren(QtWidgets.QWidget)
            )
            header = window.brand_logo.parentWidget()
            if header is not None:
                background_widgets.append(header)
                background_widgets.extend(header.findChildren(QtWidgets.QWidget))
            for widget in background_widgets:
                policy = widget.focusPolicy()
                if policy != QtCore.Qt.FocusPolicy.NoFocus:
                    window._compact_drawer_focus_policies.append((widget, policy))
                    widget.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)

        def open_compact_details_from_item(self, item):
            window = self._window
            if window._uses_overview and item is not None:
                window._show_source_detail_page()
                window.source_filter_menu.hide()
                return
            if (
                not window._compact_drawer_mode
                or item is None
                or window._compact_drawer_open
            ):
                return
            window.source_filter_menu.hide()
            window._animate_compact_drawer(opening=True)

        def close_compact_details(self):
            window = self._window
            if window._compact_drawer_mode and window._compact_drawer_open:
                window._animate_compact_drawer(opening=False)

        def close_source_detail(self):
            window = self._window
            if window._compact_drawer_mode:
                window._close_compact_details()
            else:
                window._show_overview_page()

        def stop_compact_drawer_animation(self):
            window = self._window
            animation = window._compact_drawer_animation
            window._compact_drawer_animation = None
            if animation is not None:
                animation.stop()
                animation.deleteLater()

        def animate_compact_drawer(self, *, opening: bool, start_rect=None, duration=200):
            window = self._window
            if not window._compact_drawer_mode:
                return
            central = window.centralWidget()
            width, height = central.width(), central.height()
            visible_rect = QtCore.QRect(0, 0, width, height)
            hidden_rect = QtCore.QRect(width, 0, width, height)
            was_visible = window.detail_panel.isVisible()
            current_rect = window.detail_panel.geometry()
            if opening and start_rect is None and was_visible:
                start_rect = current_rect
            window._stop_compact_drawer_animation()
            window._compact_drawer_open = opening
            if opening:
                window._set_compact_background_focusable(False)
                if window._uses_overview:
                    window._update_overview_navigation()
                else:
                    window.compact_navigation.show()
                window.detail_panel.setGeometry(
                    start_rect if start_rect is not None else hidden_rect
                )
                window.detail_panel.show()
                window.detail_panel.raise_()
                if (
                    window._uses_overview
                    and window.detail_page_stack.currentWidget() is window.overview_scroll
                ):
                    window._focus_overview_entry()
                else:
                    window.compact_back_button.setFocus(
                        QtCore.Qt.FocusReason.ShortcutFocusReason
                    )
            end_rect = visible_rect if opening else hidden_rect
            if not window.detail_panel.isVisible():
                window.detail_panel.show()
                window.detail_panel.raise_()
            if window.detail_panel.geometry() == end_rect or duration <= 0:
                window.detail_panel.setGeometry(end_rect)
                window._compact_drawer_animation_finished(None, opening)
                return
            animation = QtCore.QPropertyAnimation(
                window.detail_panel, b"geometry", window
            )
            animation.setDuration(max(1, duration))
            animation.setStartValue(window.detail_panel.geometry())
            animation.setEndValue(end_rect)
            animation.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
            animation.finished.connect(
                lambda animation=animation, opening=opening:
                window._compact_drawer_animation_finished(animation, opening)
            )
            window._compact_drawer_animation = animation
            animation.start()

        def compact_drawer_animation_finished(self, animation, opening: bool):
            window = self._window
            if animation is not None and animation is not window._compact_drawer_animation:
                return
            window._compact_drawer_animation = None
            if animation is not None:
                animation.deleteLater()
            if not window._compact_drawer_mode:
                return
            central = window.centralWidget()
            if opening:
                window.detail_panel.setGeometry(central.rect())
                window.detail_panel.raise_()
                window._update_overview_navigation()
                QtCore.QTimer.singleShot(0, window, window._update_action_layouts)
                return
            window.detail_panel.hide()
            window.compact_navigation.hide()
            window._set_compact_background_focusable(True)
            window.table.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)

        def sync_compact_drawer_geometry(self):
            window = self._window
            if not window._compact_drawer_mode or not window.detail_panel.isVisible():
                return
            central = window.centralWidget()
            width, height = central.width(), central.height()
            current = window.detail_panel.geometry()
            if current.width() == width and current.height() == height:
                return
            animation = window._compact_drawer_animation
            if animation is None or animation.state() != QtCore.QAbstractAnimation.State.Running:
                if window._compact_drawer_open:
                    window.detail_panel.setGeometry(central.rect())
                    window.detail_panel.raise_()
                return
            old_width = max(1, current.width())
            current_x = round(current.x() * width / old_width)
            start_rect = QtCore.QRect(current_x, 0, width, height)
            remaining = max(1, animation.duration() - animation.currentTime())
            opening = window._compact_drawer_open
            window._stop_compact_drawer_animation()
            window.detail_panel.setGeometry(start_rect)
            window._animate_compact_drawer(
                opening=opening, start_rect=start_rect, duration=remaining
            )

        def open_compact_overview(self):
            window = self._window
            if window._compact_drawer_mode and not window._compact_drawer_open:
                window._show_overview_page()
                window._animate_compact_drawer(opening=True)

        def show_overview_page(self):
            window = self._window
            if not window._uses_overview:
                return
            window.detail_page_stack.setCurrentWidget(window.overview_scroll)
            window._update_overview_navigation()
            if window._compact_drawer_mode and window._compact_drawer_open:
                window._focus_overview_entry()

        def show_source_detail_page(self):
            window = self._window
            if not window._uses_overview:
                return
            window.detail_page_stack.setCurrentWidget(window.detail_scroll)
            window._update_overview_navigation()
            if window._compact_drawer_mode and not window._compact_drawer_open:
                window._animate_compact_drawer(opening=True)

    return CompactDrawerController
