"""Sources source and claim page loading, paging and queries for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

from core.gui.sources.paging import SourcePagingState


@lru_cache(maxsize=None)
def _sourcesloadingcontroller_class(QtCore):
    class SourcesLoadingController:
        def __init__(self, window, *, claim_results_loader, text):
            self.window = window
            self.claim_results_loader = claim_results_loader
            self.text = text

        def _reset_source_page(self, *_args):
            window = self.window
            window._cancel_source_detail_next()
            window._source_visible_count = window._page_batch_size(window.source_table)
            if window._source_page_mode:
                window._request_source_query()
            else:
                window._render_sources()

        def _show_more_sources(self):
            window = self.window
            if window._source_page_mode:
                window._source_paging.show_more(window._source_paging_state())
                return
            window._source_visible_count += window._page_batch_size(window.source_table)
            window._render_sources()

        def _source_paging_state(self) -> SourcePagingState:
            window = self.window
            text = self.text
            filters = set(getattr(window, "_atlas_filter_keys", ()))
            legacy = {
                text["fulltext"]: "fulltext",
                text["abstract"]: "abstract",
                text["no_text"]: "none",
            }.get(window.source_filter.currentText())
            if legacy:
                filters.add(legacy)
            run_dir = window._run_dir
            return SourcePagingState(
                enabled=window._source_page_mode,
                run_dir=run_dir,
                page_index=window._page_index,
                batch_size=window._page_batch_size(window.source_table),
                query=window.source_search.text(),
                filters=tuple(sorted(filters)),
                phase=window.source_phase_filter.currentData(),
                sort_column=window._source_sort_column,
                sort_ascending=window._source_sort_ascending,
                displayed_row_count=len(window._source_rows),
                loading_kinds=frozenset(window._loading_kinds),
                pending_child_source_dir=window._pending_child_source_dir,
                child_database_pending=window._child_database_bootstrap_pending(run_dir),
                child_waiting_for_overview=window._child_source_page_waiting_for_overview(
                    run_dir
                ),
            )

        def _display_source_paging_rows(
            self, rows, visible_count: int, *, append: bool = False,
            render: bool = True,
        ):
            window = self.window
            if append:
                window._source_rows.extend(rows)
            else:
                window._source_rows = list(rows)
            window._source_visible_count = visible_count
            if render:
                window._render_sources()
                window.source_stack.setCurrentIndex(
                    0 if window.source_table.rowCount() else 2
                )

        def _source_paging_loading_changed(
            self, kind: str, loading: bool, *, first_page: bool = False,
        ):
            window = self.window
            if loading and first_page:
                window.source_stack.setCurrentIndex(1)
            if kind in {"source_page", "source_query"}:
                window.source_more_button.setEnabled(not loading)
                from ..presentation.skeleton_rows import (
                    release_load_more_rows, show_load_more_rows,
                )
                if loading and not first_page:
                    show_load_more_rows(window, "source")
                else:
                    release_load_more_rows(window, kind)

        def _source_paging_show_error(self, kind: str, reason: str):
            window = self.window
            text = self.text
            if kind == "source_query_refresh":
                window.statusBar().showMessage(
                    text["load_failed"].format(reason=reason), 8000,
                )
                return
            window._show_load_error(kind, reason)

        def _source_paging_release_child(self, run_dir: str):
            window = self.window
            if window._pending_child_source_dir == run_dir:
                window._pending_child_source_dir = None

        def _source_query_active(self) -> bool:
            window = self.window
            return window._source_paging.query_active(window._source_paging_state())

        def _request_source_page(self):
            window = self.window
            window._source_paging.request_page(window._source_paging_state())

        def _child_database_bootstrap_pending(self, run_dir: str | None) -> bool:
            window = self.window
            if (
                not window._source_page_mode
                or not run_dir
                or window._pending_child_source_dir != run_dir
            ):
                return False
            return not Path(run_dir, "run.sqlite").is_file()

        def _child_source_page_waiting_for_overview(self, run_dir: str | None) -> bool:
            window = self.window
            return bool(
                window._source_page_mode
                and run_dir
                and window._pending_child_source_dir == run_dir
                and window._snapshot_loaded_run != run_dir
            )

        def _release_child_database_bootstrap(self, *, refresh: bool = True) -> bool:
            window = self.window
            run_dir = window._run_dir
            if (
                not window._source_page_mode
                or not run_dir
                or window._pending_child_source_dir != run_dir
            ):
                return False
            window._pending_child_source_dir = None
            if refresh:
                if window._page_index == 0:
                    if window._source_query_active():
                        window._request_source_query()
                    else:
                        window._request_source_page()
                    window._request_snapshot(force=True)
            return True

        def _refresh_source_pages(self):
            window = self.window
            window._source_paging.refresh_pages(window._source_paging_state())

        def _request_source_query(self):
            window = self.window
            window._source_paging.request_query(window._source_paging_state())

        def _request_source_query_refresh(self):
            window = self.window
            window._source_paging.request_query_refresh(window._source_paging_state())

        def _load_source_query(self, append=False):
            window = self.window
            window._source_paging.load_query(
                window._source_paging_state(), append=append,
            )

        def _sort_sources(self, column: int):
            window = self.window
            if not 0 <= column <= 7:
                return
            window._cancel_source_detail_next()
            if window._source_sort_column == column:
                window._source_sort_ascending = not window._source_sort_ascending
            else:
                window._source_sort_column = column
                window._source_sort_ascending = True
            order = (
                QtCore.Qt.SortOrder.AscendingOrder
                if window._source_sort_ascending
                else QtCore.Qt.SortOrder.DescendingOrder
            )
            window.source_table.horizontalHeader().setSortIndicator(column, order)
            window._source_visible_count = window._page_batch_size(window.source_table)
            if window._source_page_mode:
                window._request_source_query()
            else:
                window._render_sources()

        def _analysis_results_tab_changed(self, index: int):
            window = self.window
            if index == 1:
                window._request_claim_results()

        def _request_claim_results(self, *, force: bool = False):
            window = self.window
            claim_results_loader = self.claim_results_loader
            text = self.text
            run_dir = window._run_dir
            if not run_dir:
                window._claim_results = []
                window._claim_results_loaded_run = None
                window._claim_results_signature = None
                window._claim_results_request_signature = None
                window._claim_results_current_run = None
                window.claim_results_note.setText(text["claim_no_run"])
                window._render_claim_results()
                return
            signature = getattr(window, "_last_claim_snapshot_signature", None)
            if window._claim_results_loaded_run != run_dir:
                window._claim_results = []
                window._render_claim_results()
            if (
                not force
                and window._claim_results_loaded_run == run_dir
                and window._claim_results_signature == signature
            ):
                return
            if window._child_database_bootstrap_pending(run_dir):
                window.claim_results_note.setText(text["loading_run"])
                return
            if "claim_results" in window._loading_kinds:
                if (
                    not force
                    and window._claim_results_current_run == run_dir
                    and window._claim_results_request_signature == signature
                ):
                    return
                window._invalidate_load("claim_results")
            window._claim_results_current_run = run_dir
            window._claim_results_request_signature = signature
            window.claim_results_note.setText(text["loading_run"])
            if window._background_loading:
                window._queue_load(
                    "claim_results",
                    lambda run=run_dir, current_signature=signature: (
                        run, current_signature, claim_results_loader(run),
                    ),
                )
                return
            try:
                window._apply_claim_results(
                    claim_results_loader(run_dir), run_dir, signature,
                )
            except Exception as exc:
                window._claim_results_request_signature = None
                window.claim_results_note.setText(
                    text["load_failed"].format(reason=f"{type(exc).__name__}: {exc}")
                )

        def _apply_claim_results(self, payload, run_dir: str, signature):
            window = self.window
            text = self.text
            if run_dir != window._run_dir:
                return
            latest_signature = getattr(window, "_last_claim_snapshot_signature", None)
            if (
                window.analysis_results_pages.currentIndex() == 1
                and signature != latest_signature
            ):
                window._claim_results_request_signature = None
                window._request_claim_results(force=True)
                return
            rows = payload.get("claims") if isinstance(payload, Mapping) else None
            window._claim_results = [
                row for row in rows or () if isinstance(row, Mapping)
            ]
            window._claim_results_loaded_run = run_dir
            window._claim_results_signature = signature
            window._claim_results_request_signature = None
            window.claim_results_note.setText(
                text["claim_no_results"] if not window._claim_results
                else text["claim_results_count"].format(count=len(window._claim_results))
            )
            window._render_claim_results()

    return SourcesLoadingController


def build_sources_loading_controller(window, QtCore, **dependencies):
    return _sourcesloadingcontroller_class(QtCore)(window, **dependencies)
