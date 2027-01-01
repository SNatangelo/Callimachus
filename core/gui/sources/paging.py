# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Asynchronous paging state for the Analysis source table.

Qt is injected by the desktop factory so importing this module stays optional
for headless application code.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import threading
from typing import Any


@dataclass(frozen=True)
class SourcePagingState:
    """Narrow, current view facts supplied by the owning desktop window."""

    enabled: bool
    run_dir: str | None
    page_index: int
    batch_size: int
    query: str
    filters: tuple[str, ...]
    phase: Any
    sort_column: int | None
    sort_ascending: bool
    displayed_row_count: int
    loading_kinds: frozenset[str]
    pending_child_source_dir: str | None
    child_database_pending: bool
    child_waiting_for_overview: bool

    @property
    def query_signature(self) -> tuple[Any, ...]:
        return (
            self.query,
            tuple(sorted(set(self.filters))),
            self.phase,
            self.sort_column,
            self.sort_ascending,
        )

    @property
    def query_active(self) -> bool:
        return bool(
            self.query.strip()
            or self.filters
            or self.phase
            or self.sort_column is not None
        )


@dataclass(frozen=True)
class SourcePageRequest:
    kind: str
    run_dir: str
    offset: int
    limit: int
    signature: tuple[Any, ...] | None = None
    overview_signature: Any = None
    query: str = ""
    filters: tuple[str, ...] = ()
    phase: Any = None
    sort_column: int | None = None
    ascending: bool = True
    append: bool = False
    cancelled: threading.Event | None = None


@dataclass(frozen=True)
class SourcePageCompletion:
    request: SourcePageRequest
    result: Any


def create_source_paging_controller(
    *,
    parent: Any,
    QtCore: Any,
    source_page_loader: Callable[[str, int, int], Mapping[str, Any]] | None,
    filtered_source_page: Callable[..., Mapping[str, Any]],
    state_snapshot: Callable[[], SourcePagingState],
    queue_load: Callable[[str, Callable[[], Any]], Any],
    invalidate_load: Callable[[str], Any],
    display_rows: Callable[..., Any],
    loading_changed: Callable[..., Any],
    show_error: Callable[[str, str], Any],
    release_child_bootstrap: Callable[[str], Any],
    continue_detail_next: Callable[[], Any],
    cancel_detail_next: Callable[[], Any],
) -> Any:
    """Create the window-owned source paging controller with injected Qt."""

    class SourcePagingController(QtCore.QObject):
        def __init__(self):
            super().__init__(parent)
            self._source_page_loader = source_page_loader
            self._filtered_source_page = filtered_source_page
            self._state_snapshot = state_snapshot
            self._queue_load = queue_load
            self._invalidate_load = invalidate_load
            self._display_rows = display_rows
            self._loading_changed = loading_changed
            self._show_error = show_error
            self._release_child_bootstrap = release_child_bootstrap
            self._continue_detail_next = continue_detail_next
            self._cancel_detail_next = cancel_detail_next

            self._bound_run: object | str | None = _UNBOUND_RUN
            self._page_rows: list[Mapping[str, Any]] = []
            self._page_total = 0
            self._next_offset = 0
            self._loaded_run: str | None = None
            self._query_signature: tuple[Any, ...] | None = None
            self._overview_signature: Any = None
            self._page_stale = False
            self._query_refresh_failed = False
            self._query_refresh_pending = False
            self._query_has_more = False
            self._query_cancel = threading.Event()

            self._query_timer = QtCore.QTimer(self)
            self._query_timer.setSingleShot(True)
            self._query_timer.timeout.connect(self._load_debounced_query)

        @property
        def page_rows(self) -> tuple[Mapping[str, Any], ...]:
            return tuple(self._page_rows)

        @property
        def page_total(self) -> int:
            return self._page_total

        @property
        def next_offset(self) -> int:
            return self._next_offset

        @property
        def loaded_run(self) -> str | None:
            return self._loaded_run



        @property
        def page_stale(self) -> bool:
            return self._page_stale



        @property
        def query_has_more(self) -> bool:
            return self._query_has_more


        @staticmethod
        def query_active(state: SourcePagingState) -> bool:
            return state.query_active

        def _sync_run(self, state: SourcePagingState) -> None:
            if self._bound_run is _UNBOUND_RUN:
                self._bound_run = state.run_dir
            elif self._bound_run != state.run_dir:
                self._reset_cache()
                self._bound_run = state.run_dir

        def _reset_cache(self) -> None:
            self._query_timer.stop()
            self._query_cancel.set()
            self._query_cancel = threading.Event()
            self._page_rows = []
            self._page_total = 0
            self._next_offset = 0
            self._loaded_run = None
            self._query_signature = None
            self._overview_signature = None
            self._page_stale = False
            self._query_refresh_failed = False
            self._query_refresh_pending = False
            self._query_has_more = False

        def run_changed(self, run_dir: str | None) -> None:
            """Discard the previous run's cache after Window invalidates its loads."""
            self._reset_cache()
            self._bound_run = run_dir

        def reset(self) -> None:
            self._reset_cache()
            self._bound_run = None

        def release_page_data(self) -> None:
            self._reset_cache()

        def cancel(self) -> None:
            self._query_timer.stop()
            self._query_cancel.set()

        def _can_read_child(self, state: SourcePagingState) -> bool:
            return not (
                state.child_database_pending
                or state.child_waiting_for_overview
            )

        def request_page(self, state: SourcePagingState | None = None) -> None:
            state = state or self._state_snapshot()
            self._sync_run(state)
            if (
                not state.enabled or not state.run_dir
                or state.page_index != 0 or state.query_active
                or not self._can_read_child(state)
                or "source_page" in state.loading_kinds
                or (self._loaded_run == state.run_dir
                    and self._next_offset >= self._page_total)
            ):
                return
            request = SourcePageRequest(
                kind="source_page",
                run_dir=state.run_dir,
                offset=self._next_offset,
                limit=state.batch_size,
            )
            self._loading_changed(
                "source_page", True, first_page=request.offset == 0,
            )
            loader = self._source_page_loader
            if loader is None:
                return
            self._queue_load(
                request.kind,
                lambda request=request, loader=loader: SourcePageCompletion(
                    request,
                    loader(request.run_dir, request.offset, request.limit),
                ),
            )

        def refresh_pages(self, state: SourcePagingState | None = None) -> None:
            state = state or self._state_snapshot()
            self._sync_run(state)
            if (
                not state.enabled or not state.run_dir
                or state.page_index != 0 or state.query_active
                or not self._can_read_child(state)
                or self._loaded_run != state.run_dir
                or "source_page" in state.loading_kinds
                or "source_refresh" in state.loading_kinds
            ):
                return
            request = SourcePageRequest(
                kind="source_refresh",
                run_dir=state.run_dir,
                offset=0,
                limit=max(state.batch_size, len(self._page_rows)),
                overview_signature=self._overview_signature,
            )
            loader = self._source_page_loader
            if loader is None:
                return
            self._queue_load(
                request.kind,
                lambda request=request, loader=loader: SourcePageCompletion(
                    request,
                    loader(request.run_dir, 0, request.limit),
                ),
            )

        def request_query(self, state: SourcePagingState | None = None) -> None:
            state = state or self._state_snapshot()
            self._sync_run(state)
            if (
                not state.enabled
                or not self._can_read_child(state)
            ):
                return
            self._query_timer.stop()
            self._query_cancel.set()
            self._invalidate_load("source_query")
            self._invalidate_load("source_query_refresh")
            self._query_refresh_failed = False
            self._query_refresh_pending = False
            if not state.query_active:
                self._query_signature = None
                self._query_has_more = False
                rows = self._page_rows if self._loaded_run == state.run_dir else ()
                self._display_rows(
                    rows,
                    max(state.batch_size, len(rows)),
                    append=False,
                    render=True,
                )
                if self._loaded_run == state.run_dir:
                    if state.run_dir and self._page_stale:
                        self.refresh_pages()
                else:
                    self.request_page()
                return
            if state.run_dir and state.page_index == 0:
                self._loading_changed(
                    "source_query", True, first_page=True,
                )
                self._query_timer.start(250)

        def request_query_refresh(
            self, state: SourcePagingState | None = None,
        ) -> None:
            state = state or self._state_snapshot()
            self._sync_run(state)
            if (
                not state.enabled or not state.run_dir
                or state.page_index != 0 or not state.query_active
                or not self._can_read_child(state)
                or self._query_timer.isActive()
                or "source_query" in state.loading_kinds
                or "source_query_refresh" in state.loading_kinds
            ):
                return
            context = state.query_signature
            if context != self._query_signature:
                return
            loader = self._source_page_loader
            filtered_page = self._filtered_source_page
            if loader is None:
                return
            self._query_cancel.set()
            self._query_cancel = threading.Event()
            request = SourcePageRequest(
                kind="source_query_refresh",
                run_dir=state.run_dir,
                offset=0,
                limit=max(state.batch_size, state.displayed_row_count),
                signature=context,
                overview_signature=self._overview_signature,
                query=state.query,
                filters=tuple(sorted(set(state.filters))),
                phase=state.phase,
                sort_column=state.sort_column,
                ascending=state.sort_ascending,
                cancelled=self._query_cancel,
            )
            self._query_refresh_pending = False
            self._queue_load(
                request.kind,
                lambda request=request, loader=loader, filtered_page=filtered_page: SourcePageCompletion(
                    request,
                    filtered_page(
                        lambda start, size: loader(
                            request.run_dir, start, size,
                        ),
                        query=request.query,
                        filters=set(request.filters),
                        phase=request.phase,
                        offset=0,
                        limit=request.limit,
                        sort_column=request.sort_column,
                        ascending=request.ascending,
                        cancelled=request.cancelled,
                    ),
                ),
            )
            self._query_refresh_failed = False

        def load_query(
            self, state: SourcePagingState | None = None, *, append: bool = False,
        ) -> None:
            state = state or self._state_snapshot()
            self._sync_run(state)
            if (
                not state.run_dir or state.page_index != 0
                or not state.query_active or not self._can_read_child(state)
            ):
                return
            if "source_query" in state.loading_kinds:
                return
            if append and "source_query_refresh" in state.loading_kinds:
                self._query_refresh_pending = True
            self._invalidate_load("source_query_refresh")
            loader = self._source_page_loader
            filtered_page = self._filtered_source_page
            if loader is None:
                return
            signature = state.query_signature
            self._query_cancel.set()
            self._query_cancel = threading.Event()
            request = SourcePageRequest(
                kind="source_query",
                run_dir=state.run_dir,
                offset=state.displayed_row_count if append else 0,
                limit=state.batch_size,
                signature=signature,
                overview_signature=self._overview_signature,
                query=state.query,
                filters=tuple(sorted(set(state.filters))),
                phase=state.phase,
                sort_column=state.sort_column,
                ascending=state.sort_ascending,
                append=append,
                cancelled=self._query_cancel,
            )
            self._query_signature = signature
            if not append:
                self._query_has_more = False
                self._display_rows((), 0, append=False, render=False)
            cancellation = request.cancelled
            self._loading_changed("source_query", True, first_page=False)
            self._queue_load(
                request.kind,
                lambda request=request, loader=loader, filtered_page=filtered_page,
                cancellation=cancellation: SourcePageCompletion(
                    request,
                    filtered_page(
                        lambda start, size: loader(
                            request.run_dir, start, size,
                        ),
                        query=request.query,
                        filters=set(request.filters),
                        phase=request.phase,
                        offset=request.offset,
                        limit=request.limit,
                        sort_column=request.sort_column,
                        ascending=request.ascending,
                        cancelled=cancellation,
                    ),
                ),
            )

        def show_more(self, state: SourcePagingState | None = None) -> None:
            state = state or self._state_snapshot()
            if state.query_active:
                self.load_query(state, append=True)
            else:
                self.request_page(state)

        def overview_updated(
            self,
            state: SourcePagingState,
            signature: Any,
            source_total: Any,
        ) -> None:
            self._sync_run(state)
            previous = self._overview_signature
            self._overview_signature = signature
            if previous is not None and signature != previous:
                self._page_stale = True
                if state.query_active and state.page_index == 0:
                    self.request_query_refresh(state)
                else:
                    self.refresh_pages(state)
            if (
                (
                    self._query_refresh_failed
                    or self._query_refresh_pending
                )
                and state.query_active
                and state.page_index == 0
            ):
                self.request_query_refresh(state)
            if state.page_index != 0:
                return
            if state.query_active:
                if self._query_signature is None:
                    self.request_query(state)
            elif self._loaded_run != state.run_dir:
                self.request_page(state)
            elif isinstance(source_total, int) and source_total != self._page_total:
                self._page_stale = True
                self.refresh_pages(state)

        def _load_debounced_query(self) -> None:
            self.load_query(self._state_snapshot())

        def complete(self, kind: str, payload: Any, error: Any) -> bool:
            state = self._state_snapshot()
            self._sync_run(state)
            if kind not in {
                "source_page", "source_refresh",
                "source_query", "source_query_refresh",
            }:
                return False
            if kind == "source_page":
                self._loading_changed(kind, False)
            if error:
                if kind == "source_query_refresh":
                    self._page_stale = True
                    self._query_refresh_failed = True
                elif kind == "source_query":
                    self._loading_changed(kind, False)
                if kind in {"source_page", "source_query"}:
                    self._cancel_detail_next()
                self._show_error(kind, str(error))
                return True
            completion = payload if isinstance(payload, SourcePageCompletion) else None
            if completion is None or completion.request.kind != kind:
                return True
            request = completion.request
            result = completion.result
            if kind == "source_refresh":
                if request.run_dir != state.run_dir or not isinstance(result, Mapping):
                    return True
                references = result.get("references")
                total = result.get("total")
                if (
                    not isinstance(references, list)
                    or not isinstance(total, int)
                    or total < 0
                ):
                    self._show_error(kind, "invalid source refresh")
                    return True
                self._release_pending_child(state, request.run_dir)
                self._page_rows = [
                    row for row in references if isinstance(row, Mapping)
                ]
                self._next_offset = len(self._page_rows)
                self._page_total = total
                self._page_stale = (
                    request.overview_signature != self._overview_signature
                )
                if not state.query_active and state.page_index == 0:
                    self._display_rows(
                        self._page_rows,
                        max(state.batch_size, len(self._page_rows)),
                        append=False,
                        render=True,
                    )
                if self._page_stale:
                    self.refresh_pages()
                return True
            if kind == "source_page":
                if request.run_dir != state.run_dir:
                    return True
                if not isinstance(result, Mapping) or request.offset != self._next_offset:
                    self._cancel_detail_next()
                    self._show_error(kind, "invalid source page")
                    return True
                references = result.get("references") or []
                total = result.get("total")
                if not isinstance(total, int) or total < 0 or not isinstance(references, list):
                    self._cancel_detail_next()
                    self._show_error(kind, "invalid source page")
                    return True
                self._release_pending_child(state, request.run_dir)
                self._page_rows.extend(
                    row for row in references if isinstance(row, Mapping)
                )
                self._next_offset += len(references)
                self._page_total = total
                self._loaded_run = request.run_dir
                if not state.query_active:
                    self._display_rows(
                        self._page_rows,
                        max(state.batch_size, len(self._page_rows)),
                        append=False,
                        render=True,
                    )
                    if self._page_stale:
                        self.refresh_pages()
                self._continue_detail_next()
                return True
            if kind == "source_query":
                self._loading_changed(kind, False)
                if error:
                    return True
                if (
                    request.run_dir != state.run_dir
                    or request.signature != self._query_signature
                ):
                    self._cancel_detail_next()
                    return True
                if not isinstance(result, Mapping):
                    self._cancel_detail_next()
                    self._show_error(kind, "invalid source search")
                    return True
                self._release_pending_child(state, request.run_dir)
                references = result.get("references") or ()
                self._query_has_more = bool(result.get("has_more"))
                visible_count = len(references) + (
                    state.displayed_row_count if request.append else 0
                )
                self._display_rows(
                    references,
                    visible_count,
                    append=request.append,
                    render=True,
                )
                self._continue_detail_next()
                if (
                    request.overview_signature != self._overview_signature
                    or self._query_refresh_failed
                    or self._query_refresh_pending
                ):
                    self.request_query_refresh()
                return True
            if kind == "source_query_refresh":
                if error:
                    return True
                if (
                    request.run_dir != state.run_dir
                    or request.signature != self._query_signature
                    or request.signature != state.query_signature
                ):
                    return True
                if (
                    not isinstance(result, Mapping)
                    or not isinstance(result.get("references"), list)
                ):
                    self._page_stale = True
                    self._query_refresh_failed = True
                    self._show_error(kind, "invalid source refresh")
                    return True
                self._loading_changed(kind, False)
                self._release_pending_child(state, request.run_dir)
                self._query_refresh_failed = False
                self._query_has_more = bool(result.get("has_more"))
                rows = [
                    row for row in result["references"]
                    if isinstance(row, Mapping)
                ]
                self._display_rows(rows, len(rows), append=False, render=True)
                if request.overview_signature != self._overview_signature:
                    self._page_stale = True
                self._continue_detail_next()
                if request.overview_signature != self._overview_signature:
                    self.request_query_refresh()
                return True
            return True

        def _release_pending_child(
            self, state: SourcePagingState, run_dir: str,
        ) -> None:
            if state.pending_child_source_dir == run_dir:
                self._release_child_bootstrap(run_dir)

    return SourcePagingController()


_UNBOUND_RUN = object()
