# core/gui/guided/preview.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch preview loading (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=None)
def build_preview_controller(QtCore, PreviewWorker):
    class PreviewController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def clear_preview(self):
            window = self._window
            window._preview_request_id += 1
            window._preview_request = None
            window._preview_pending_request = None
            window._preview_loaded_key = None
            view = window._detail_views.get("Preview")
            if view is None:
                return
            for animation in view["preview_animations"]:
                animation.stop()
            view["preview"].clear()
            view["preview_stack"].setCurrentWidget(view["preview"])

        def request_preview(self):
            window = self._window
            if (
                window.tabs.currentWidget() is not window._preview_tab_widget
                or window._current_ref_id is None
            ):
                return
            ref_id = window._current_ref_id
            path = window._selected_preview_path
            key = (ref_id, path)
            if window._preview_loaded_key == key:
                return
            if (
                window._preview_request is not None
                and window._preview_request[1:] == key
                and window._preview_request in (
                    window._preview_inflight_request, window._preview_pending_request
                )
            ):
                return

            window._preview_request_id += 1
            request = (window._preview_request_id, ref_id, path)
            window._preview_request = request
            window._preview_pending_request = None
            view = window._detail_views["Preview"]
            view["preview"].clear()
            if path is None:
                view["preview"].setPlainText(self._labels.get(
                    "guided_fetch_preview_none", "No preview available."
                ))
                view["preview_stack"].setCurrentWidget(view["preview"])
                window._preview_loaded_key = key
                return

            window._start_preview_loading(view)
            window._preview_pending_request = request
            if window._preview_thread is None:
                window._start_preview_worker(request)

        def start_preview_loading(self, view):
            view["preview_stack"].setCurrentWidget(view["preview_loader"])
            for animation in view["preview_animations"]:
                animation.start()

        def start_preview_worker(self, request):
            window = self._window
            if window._preview_thread is not None or request != window._preview_request:
                return
            path = request[2]
            if not isinstance(path, str):
                return
            window._preview_pending_request = None
            window._preview_inflight_request = request
            thread = QtCore.QThread(window)
            worker = PreviewWorker(request, path)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            window._connect_gui_signal(worker.loaded, window._preview_worker_loaded)
            worker.loaded.connect(thread.quit)
            thread.finished.connect(worker.deleteLater)
            window._connect_gui_signal(thread.finished, window._preview_worker_finished)
            window._preview_thread = thread
            window._preview_worker = worker
            thread.start()

        def preview_worker_loaded(self, request, text: str | None):
            window = self._window
            if (
                request != window._preview_request
                or window.tabs.currentWidget() is not window._preview_tab_widget
                or window._current_ref_id != request[1]
                or window._selected_preview_path != request[2]
            ):
                return
            view = window._detail_views["Preview"]
            view["preview"].setPlainText(
                text if text is not None else self._labels.get(
                    "guided_fetch_preview_unavailable", "Preview unavailable."
                )
            )
            view["preview_stack"].setCurrentWidget(view["preview"])
            for animation in view["preview_animations"]:
                animation.stop()
            window._preview_loaded_key = (request[1], request[2])

        def preview_worker_finished(self):
            window = self._window
            window._join_worker_thread(window._preview_thread)
            window._preview_thread = None
            window._preview_worker = None
            window._preview_inflight_request = None
            pending = window._preview_pending_request
            if pending is not None and pending == window._preview_request:
                window._start_preview_worker(pending)
            elif window._preview_close_when_finished:
                window._preview_close_when_finished = False
                window.close()

    return PreviewController
