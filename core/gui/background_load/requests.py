"""Background load queueing and page/snapshot requests for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any


@lru_cache(maxsize=None)
def _backgroundrequestscontroller_class(QtCore, QtWidgets):
    class BackgroundRequestsController:
        def __init__(self, window, *, cache_loader, cache_page_loader, docs_loader, history_brief_loader, history_detail_loader, history_loader, history_page_loader, latest_loader, overview_loader, settings_loader, snapshot_loader, text):
            self.window = window
            self.cache_loader = cache_loader
            self.cache_page_loader = cache_page_loader
            self.docs_loader = docs_loader
            self.history_brief_loader = history_brief_loader
            self.history_detail_loader = history_detail_loader
            self.history_loader = history_loader
            self.history_page_loader = history_page_loader
            self.latest_loader = latest_loader
            self.overview_loader = overview_loader
            self.settings_loader = settings_loader
            self.snapshot_loader = snapshot_loader
            self.text = text

        def _request_inventory_page(self, kind):
            window = self.window
            cache_loader = self.cache_loader
            cache_page_loader = self.cache_page_loader
            history_page_loader = self.history_page_loader
            text = self.text
            if (
                kind == "cache"
                and (cache_page_loader is not None or cache_loader is not None)
            ):
                window._inspect_library_store()
                if not window._library_store_ready:
                    return
            index, table, stack, button, rows, total, loader = (
                (1, window.history_table, window.history_stack, window.history_more_button,
                 window._history_rows, window._atlas_history_total, history_page_loader)
                if kind == "history" else
                (2, window.cache_table, window.cache_stack, window.cache_more_button,
                 window._cache_rows, window._atlas_cache_total, cache_page_loader)
            )
            key = kind + "_page"
            if window._page_index != index or loader is None or key in window._loading_kinds:
                return
            offset = len(rows)
            if offset and offset >= total:
                return
            limit = window._page_batch_size(table)
            if not offset and not (kind == "cache" and window._library_import_rows):
                stack.setCurrentIndex(1)
            button.setEnabled(False)
            if kind == "cache":
                query = window.cache_search.text().strip()
                tier = {text["fulltext"]: "fulltext", text["abstract"]: "abstract",
                        text["no_text"]: "none"}.get(window.cache_filter.currentText(), "")
                call = lambda: loader(offset, limit, query=query, tier=tier)
            else:
                call = lambda: loader(offset, limit)
            window._queue_load(key, lambda: (offset, call()))
            if offset and key in window._loading_kinds:
                from ..presentation.skeleton_rows import show_load_more_rows
                show_load_more_rows(window, kind)

        def _load_more_near_bottom(self, kind: str):
            window = self.window
            table, button, callback = {
                "source": (window.source_table, window.source_more_button, window._show_more_sources),
                "history": (window.history_table, window.history_more_button, window._show_more_history),
                "cache": (window.cache_table, window.cache_more_button, window._show_more_cache),
            }[kind]
            scrollbar = table.verticalScrollBar()
            if button.isVisible() and scrollbar.maximum() > 0 and scrollbar.value() >= scrollbar.maximum() - 2:
                QtCore.QTimer.singleShot(0, callback)

        def _queue_load(self, kind: str, loader: Callable[[], Any]):
            window = self.window
            if window._load_closed or kind in window._loading_kinds:
                return
            pool = window._load_pool
            if pool is None:
                return
            token = window._load_tokens.get(kind, 0) + 1
            window._load_tokens[kind] = token
            window._loading_kinds.add(kind)
            signals = window._load_signals

            def work():
                try:
                    payload, error = loader(), None
                except Exception as exc:
                    payload, error = None, f"{type(exc).__name__}: {exc}"
                try:
                    signals.completed.emit(kind, token, payload, error)
                except RuntimeError:
                    pass

            window._load_futures[kind] = pool.submit(work)

        def _invalidate_load(self, kind: str):
            window = self.window
            if kind.startswith("source_service_check:"):
                window._stop_source_service_check_watchdog(kind)
            window._load_tokens[kind] = window._load_tokens.get(kind, 0) + 1
            window._loading_kinds.discard(kind)
            from ..presentation.skeleton_rows import release_load_more_rows
            release_load_more_rows(window, kind)
            window._refresh_collection_presentation()
            future = window._load_futures.pop(kind, None)
            if future is not None:
                future.cancel()

        def _request_page_data(self, index: int):
            window = self.window
            cache_loader = self.cache_loader
            cache_page_loader = self.cache_page_loader
            docs_loader = self.docs_loader
            history_brief_loader = self.history_brief_loader
            history_detail_loader = self.history_detail_loader
            history_loader = self.history_loader
            history_page_loader = self.history_page_loader
            latest_loader = self.latest_loader
            settings_loader = self.settings_loader
            if not window._background_loading:
                return
            if index == 0:
                if not window._latest_loaded:
                    window._queue_load("latest", latest_loader)
                if window._source_page_mode and window._run_dir:
                    if window._source_query_active():
                        window._request_source_query()
                    elif window._source_paging.loaded_run == window._run_dir:
                        window._display_source_paging_rows(
                            window._source_paging.page_rows,
                            max(
                                window._page_batch_size(window.source_table),
                                len(window._source_paging.page_rows),
                            ),
                        )
                        if window._source_paging.page_stale:
                            window._refresh_source_pages()
                    else:
                        window._request_source_page()
                if not window._run_dir or (
                    window._snapshot_loaded_run == window._run_dir
                    and window._process is None
                    and window._pending_finish is None
                ):
                    window.source_stack.setCurrentIndex(0 if window.source_table.rowCount() else 2)
                else:
                    window._request_snapshot(force=True)
            elif index == 1:
                window.history_stack.setCurrentIndex(1)
                if history_page_loader is not None:
                    window._request_inventory_page("history")
                elif history_brief_loader is not None and history_detail_loader is not None:
                    window._queue_load("history_brief", history_brief_loader)
                else:
                    window._queue_load("history", history_loader)
            elif index == 2:
                window._inspect_library_store()
                if not window._library_store_ready:
                    return
                window.cache_stack.setCurrentIndex(0 if window._library_import_rows else 1)
                if window._library_import_rows:
                    window._render_cache()
                if cache_page_loader is not None:
                    window._request_inventory_page("cache")
                else:
                    window._queue_load("cache", cache_loader)
            elif index == 3:
                window.settings_stack.setCurrentIndex(1)
                window._queue_load("settings", settings_loader)
            elif index == 4:
                window._console_controller.load_capture()
            elif index == 5:
                window.docs_stack.setCurrentIndex(1)
                window._queue_load("docs", docs_loader)
            if window._pending_finish is not None:
                window._request_snapshot(force=True)

        def _release_page_data(self, index: int):
            window = self.window
            if index == 4:
                window._console_controller.release_page_data()
                return
            if not window._background_loading:
                return
            kind = {0: "snapshot", 1: "history", 2: "cache", 3: "settings", 5: "docs"}.get(index)
            if kind:
                window._invalidate_load(kind)
            if index == 0:
                window._cancel_source_detail_next()
                window._invalidate_load("latest_resume")
                window._invalidate_load("detail")
                if window._detail_dialog is not None:
                    window._detail_dialog[0].close()
                reset_overlay = getattr(window, "_atlas_reset_source_detail_overlay", None)
                if reset_overlay is not None:
                    reset_overlay()
                window._source_paging.cancel()
                if window._atlas_counts_cancel is not None:
                    window._atlas_counts_cancel.set()
                window._invalidate_load("source_filter_counts")
                window._invalidate_load("source_page")
                window._invalidate_load("source_refresh")
                window._invalidate_load("source_query")
                window._invalidate_load("source_query_refresh")
                if not window._latest_loaded:
                    window._invalidate_load("latest")
                if window._source_page_mode:
                    window._source_paging.release_page_data()
                    window._source_rows = []
                    window.source_table.setRowCount(0)
                    window.source_stack.setCurrentIndex(1)
                elif window._snapshot_loaded_run != window._run_dir:
                    window._source_rows = []
                    window._source_visible_count = 0
                    window.source_table.setRowCount(0)
                    window.source_stack.setCurrentIndex(1 if window._run_dir else 0)
                window._snapshot_loading_run = None
            elif index == 1:
                window._invalidate_load("history_page")
                window._atlas_history_total = 0
                window._invalidate_load("history_brief")
                window._invalidate_load("history_details")
                window._history_rows = []
                window._history_visible_count = 0
                window._history_requested_dirs.clear()
                window.history_table.setRowCount(0)
                window.history_more_button.hide()
            elif index == 2:
                window._invalidate_load("cache_page")
                window._atlas_cache_total = 0
                window._cache_rows = []
                window._cache_visible_count = 0
                window._library_skeleton_effects.clear()
                window.cache_table.setRowCount(0)
                window.cache_more_button.hide()
            elif index == 3:
                window._settings_loaded = False
                window._refresh_signing_key_controls()
            elif index == 5:
                window._documents.clear()
                window.docs_outline.clear()
                window.docs_view.clear()

        def _request_snapshot(self, *, force: bool = False):
            window = self.window
            overview_loader = self.overview_loader
            snapshot_loader = self.snapshot_loader
            if not window._background_loading or not window._run_dir:
                return
            if window._child_database_bootstrap_pending(window._run_dir):
                return
            if window._page_index != 0 and window._pending_finish is None:
                return
            run_dir = window._run_dir
            if window._snapshot_loading_run == run_dir:
                return
            if not force and time.monotonic() < window._next_snapshot_at:
                return
            window._next_snapshot_at = time.monotonic() + 3.0
            window._snapshot_loading_run = run_dir
            window._queue_load(
                "snapshot", lambda run=run_dir: (
                    run, overview_loader(run) if window._source_page_mode else snapshot_loader(run)
                )
            )

        def _request_page(self, index: int):
            window = self.window
            if index == 4 and not window._console_enabled:
                window.navigation.blockSignals(True)
                window.navigation.setCurrentRow(window._page_index)
                window.navigation.blockSignals(False)
                return
            previous_index = window._page_index
            if index != window._page_index and window._page_index == 3 and window._settings_dirty:
                decision = window._confirm_settings_changes()
                if decision == "cancel":
                    window.navigation.blockSignals(True)
                    window.navigation.setCurrentRow(window._page_index)
                    window.navigation.blockSignals(False)
                    return
                if decision == "save" and not window._save_settings():
                    window.navigation.blockSignals(True)
                    window.navigation.setCurrentRow(window._page_index)
                    window.navigation.blockSignals(False)
                    return
                if decision == "discard":
                    window._discard_settings()
            if index == 2 and index != previous_index and not window._ensure_library_store_ready():
                window.navigation.blockSignals(True)
                window.navigation.setCurrentRow(previous_index)
                window.navigation.blockSignals(False)
                return
            if index != previous_index:
                window._release_page_data(previous_index)
            window._page_index = index
            window.pages.setCurrentIndex(index)
            controller = getattr(window, "_atlas_navigation_controller", None)
            if controller is not None:
                controller.close_overlay()
            if previous_index != index:
                from ..presentation.desktop_layout import fade_in
                fade_in(window.pages.currentWidget(), QtCore, QtWidgets)
            if index == 0:
                window._refresh_llm_choices()
                window._refresh_llm_status()
                if window._background_loading:
                    window._request_page_data(index)
            else:
                window._refresh_static_tabs()

    return BackgroundRequestsController


def build_background_requests_controller(window, QtCore, QtWidgets, **dependencies):
    return _backgroundrequestscontroller_class(QtCore, QtWidgets)(window, **dependencies)
