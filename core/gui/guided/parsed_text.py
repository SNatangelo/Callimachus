# core/gui/guided/parsed_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch parsed-text viewer (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from core.gui.sources.extracted_text_dialog import build_text_viewer_dialog


@lru_cache(maxsize=None)
def build_parsed_text_controller(QtCore, QtGui, QtWidgets, ParsedTextWorker):
    class ParsedTextController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels
            self._set_parsed_text = None

        def open_parsed_text_viewer(self):
            window = self._window
            labels = self._labels
            ref_id = window._current_ref_id
            path = window._selected_preview_path
            if not isinstance(ref_id, str):
                return
            dialog_key = (ref_id, path)
            if (
                window._parsed_text_dialog is not None
                and window._parsed_text_dialog_key == dialog_key
                and window._parsed_text_dialog.isVisible()
            ):
                window._parsed_text_dialog.raise_()
                window._parsed_text_dialog.activateWindow()
                return

            window._clear_parsed_text_viewer()
            window._parsed_text_request_id += 1
            request = (window._parsed_text_request_id, ref_id, path)
            window._parsed_text_request = request
            view = window._detail_views["Preview"]
            title = view["preview_title"].full_text()
            tier = view["preview_tier_button"].text()
            status_text = view["headline"].toolTip() or view["headline"].text()
            dialog, status, editor, set_text = build_text_viewer_dialog(
                window, QtCore, QtGui, QtWidgets,
                title=f"{tier} · {title}" if title else tier,
                meta_text=status_text,
                labels={
                    "font_smaller": labels["extracted_text_font_smaller"],
                    "font_larger": labels["extracted_text_font_larger"],
                    "copy": labels["extracted_text_copy"],
                    "close": labels["guided_fetch_parsed_text_close"],
                    "empty": labels["guided_fetch_parsed_text_unavailable"],
                },
                body=None,
            )
            dialog.setObjectName("parsedTextDialog")
            dialog.setMinimumSize(560, 360)
            dialog.resize(900, 650)
            if status_text:
                status.setObjectName("parsedTextStatus")
            editor.setObjectName("parsedTextViewer")
            editor.setLineWrapMode(
                QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth
            )
            self._set_parsed_text = set_text
            dialog.finished.connect(
                lambda _result, dialog=dialog, request=request:
                window._parsed_text_dialog_finished(request, dialog)
            )
            window._parsed_text_dialog = dialog
            window._parsed_text_editor = editor
            window._parsed_text_dialog_key = dialog_key
            dialog.show()

            if not isinstance(path, str) or Path(path).suffix.lower() != ".txt":
                return
            set_text(labels["guided_fetch_parsed_text_loading"], False)
            if window._parsed_text_thread is None:
                window._start_parsed_text_worker(request)
            else:
                window._parsed_text_pending_request = request

        def start_parsed_text_worker(self, request):
            window = self._window
            if (
                window._parsed_text_thread is not None
                or request != window._parsed_text_request
                or request[1] != window._current_ref_id
                or request[2] != window._selected_preview_path
            ):
                return
            path = request[2]
            if not isinstance(path, str) or Path(path).suffix.lower() != ".txt":
                return
            thread = QtCore.QThread(window)
            worker = ParsedTextWorker(request, path)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            window._connect_gui_signal(worker.loaded, window._parsed_text_worker_loaded)
            worker.loaded.connect(thread.quit)
            thread.finished.connect(worker.deleteLater)
            window._connect_gui_signal(thread.finished, window._parsed_text_thread_finished)
            window._parsed_text_thread = thread
            window._parsed_text_worker = worker
            window._parsed_text_active_request = request
            thread.start()

        def parsed_text_worker_loaded(self, request, text):
            window = self._window
            labels = self._labels
            if (
                request != window._parsed_text_request
                or request[1] != window._current_ref_id
                or request[2] != window._selected_preview_path
                or window._parsed_text_editor is None
                or window._parsed_text_dialog is None
            ):
                return
            if isinstance(text, str):
                self._set_parsed_text(text, True)
            else:
                self._set_parsed_text(
                    labels["guided_fetch_parsed_text_unavailable"], False
                )

        def parsed_text_thread_finished(self):
            window = self._window
            window._join_worker_thread(window._parsed_text_thread)
            window._parsed_text_thread = None
            window._parsed_text_worker = None
            window._parsed_text_active_request = None
            pending = window._parsed_text_pending_request
            window._parsed_text_pending_request = None
            if pending is not None and pending == window._parsed_text_request:
                window._start_parsed_text_worker(pending)
            elif window._parsed_text_close_when_finished:
                window._parsed_text_close_when_finished = False
                window.close()

        def parsed_text_dialog_finished(self, request, dialog):
            window = self._window
            if window._parsed_text_dialog is not dialog:
                return
            if window._parsed_text_request == request:
                window._parsed_text_request_id += 1
                window._parsed_text_request = None
                window._parsed_text_pending_request = None
            window._parsed_text_dialog = None
            window._parsed_text_editor = None
            window._parsed_text_dialog_key = None

        def clear_parsed_text_viewer(self):
            window = self._window
            window._parsed_text_request_id += 1
            window._parsed_text_request = None
            window._parsed_text_pending_request = None
            dialog = window._parsed_text_dialog
            window._parsed_text_dialog = None
            window._parsed_text_editor = None
            window._parsed_text_dialog_key = None
            if dialog is not None:
                dialog.close()

    return ParsedTextController
