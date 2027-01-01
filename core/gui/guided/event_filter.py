# core/gui/guided/event_filter.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch window event filter (drop zone, hover, tab divider, resize hooks)."""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=None)
def build_event_filter_controller(QtCore, qt_object_alive):
    class EventFilterController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def filter_event(self, watched, event):
            """Return the handled result, or None to defer to the base class."""
            window = self._window
            if watched is getattr(window, "_source_viewport", None):
                if event.type() == QtCore.QEvent.Type.Leave:
                    window._set_source_hover_row(-1)
                return False
            if watched is getattr(window, "upload_source_button", None) or (
                watched is getattr(window, "supplied_source_card", None)
            ):
                event_type = event.type()
                if event_type in {
                    QtCore.QEvent.Type.DragEnter, QtCore.QEvent.Type.DragMove,
                    QtCore.QEvent.Type.Drop,
                }:
                    path = window._source_drop_path(event.mimeData()) if (
                        window.upload_source_button.isEnabled()
                        and event.possibleActions() & QtCore.Qt.DropAction.CopyAction
                    ) else None
                    window._set_source_drop_active(path is not None and event_type != QtCore.QEvent.Type.Drop)
                    if path is None:
                        event.ignore()
                    else:
                        event.setDropAction(QtCore.Qt.DropAction.CopyAction)
                        event.accept()
                        if event_type == QtCore.QEvent.Type.Drop:
                            ref_id = window._current_ref_id
                            generation = window._source_drop_generation
                            QtCore.QTimer.singleShot(
                                0, window,
                                lambda path=path, ref_id=ref_id, generation=generation: (
                                    window._upload_source_file(
                                        source_path=path, expected_ref_id=ref_id,
                                    ) if generation == window._source_drop_generation else None
                                ),
                            )
                    return True
                if event_type in {QtCore.QEvent.Type.DragLeave, QtCore.QEvent.Type.EnabledChange}:
                    window._set_source_drop_active(False)
                if (
                    event_type == QtCore.QEvent.Type.EnabledChange
                    and watched is window.upload_source_button
                ):
                    # Replace is the supplied-source form of the upload zone.
                    window.replace_source_button.setEnabled(watched.isEnabled())
            if (
                hasattr(window, "_tab_remainder_divider")
                and qt_object_alive(window.tabs)
                and watched in (window.tabs, window.tabs.tabBar())
                and event.type() in {
                    QtCore.QEvent.Type.Resize,
                    QtCore.QEvent.Type.LayoutRequest,
                    QtCore.QEvent.Type.Show,
                }
            ):
                QtCore.QTimer.singleShot(
                    0, window.tabs, window._update_tab_remainder_divider,
                )
            if (
                hasattr(window, "source_filter_header")
                and watched is window.source_filter_header
                and event.type() == QtCore.QEvent.Type.Resize
            ):
                QtCore.QTimer.singleShot(0, window, window._update_source_filter_header_layout)
            if (
                hasattr(window, "detail_scroll")
                and watched is window.detail_scroll.viewport()
                and event.type() == QtCore.QEvent.Type.Resize
            ):
                QtCore.QTimer.singleShot(0, window, window._update_action_layouts)
            if (
                watched is getattr(window, "action_panel", None)
                and event.type() == QtCore.QEvent.Type.Resize
                and event.size().width() != event.oldSize().width()
            ):
                # The panel can reach its final width after the viewport did:
                # its wrapped texts then need their height measured again.
                QtCore.QTimer.singleShot(0, window, window._update_action_layouts)
            return None

    return EventFilterController
