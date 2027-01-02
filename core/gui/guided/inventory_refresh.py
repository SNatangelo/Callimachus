# core/gui/guided/inventory_refresh.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch source inventory refresh (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache
import time
from typing import Any

from ..guided_fetch_viewmodel import GuidedFetchViewModel


@lru_cache(maxsize=None)
def build_inventory_refresh_controller():
    class InventoryRefreshController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def background_library_refresh_only(self) -> bool:
            window = self._window
            request = window._source_mutation_active_request
            return bool(
                request is not None
                and request.get("action") == "library_refresh"
                and not window._source_mutation_queue
            )

        def refresh_inventory_preserving_navigation(self, inventory):
            window = self._window
            window._model = GuidedFetchViewModel(inventory, labels=self._labels)
            window._hydrate_staged_sources(inventory)
            window._rerender_rows_preserving_navigation()

        def hydrate_staged_sources(self, inventory):
            window = self._window
            if not isinstance(inventory, dict):
                return
            staged_sources = inventory.get("staged_sources")
            if not isinstance(staged_sources, list):
                return
            known_ref_ids = {row.ref_id for row in window._model.rows()}
            staged_by_ref: dict[str, dict[str, Any]] = {}
            duplicate_refs: set[str] = set()
            for source in staged_sources:
                if not isinstance(source, dict):
                    continue
                ref_id = source.get("ref_id")
                display_name = source.get("display_name")
                file_path = source.get("file_path")
                if (
                    not isinstance(ref_id, str)
                    or ref_id not in known_ref_ids
                    or not isinstance(display_name, str)
                    or not display_name.strip()
                    or not isinstance(file_path, str)
                    or not file_path.strip()
                ):
                    continue
                if ref_id in staged_by_ref:
                    duplicate_refs.add(ref_id)
                    continue
                staged_by_ref[ref_id] = dict(source)
            for ref_id in duplicate_refs:
                staged_by_ref.pop(ref_id, None)

            for ref_id in window._inventory_staged_source_refs - staged_by_ref.keys():
                window._queued_sources.pop(ref_id, None)
                window._staged_source_tiers.pop(ref_id, None)
                window._source_origin_by_ref.pop(ref_id, None)
            for ref_id, source in staged_by_ref.items():
                previous = window._queued_sources.get(ref_id)
                if previous is not None and previous[1] != source["file_path"].strip():
                    window._source_origin_by_ref.pop(ref_id, None)  # a different file: origin unknown
                window._queued_sources[ref_id] = (
                    source["display_name"].strip(), source["file_path"].strip()
                )
                tier = source.get("source_tier")
                if tier in ("fulltext", "abstract"):
                    window._staged_source_tiers[ref_id] = tier
                else:
                    window._staged_source_tiers.pop(ref_id, None)
            window._staged_source_records = staged_by_ref
            window._inventory_staged_source_refs = set(staged_by_ref)

        def rerender_rows_preserving_navigation(self):
            window = self._window
            selected_ref_id = window._current_ref_id
            selected_tab = window.tabs.currentIndex()
            scroll_bar = window.detail_scroll.verticalScrollBar()
            scroll_value = scroll_bar.value()
            window._render_rows(select_ref_id=selected_ref_id)
            window._selected(preserve_tab=True)
            if selected_tab < window.tabs.count() and window.tabs.isTabEnabled(selected_tab):
                window.tabs.setCurrentIndex(selected_tab)
            elif window.tabs.count() and window.tabs.isTabEnabled(0):
                window.tabs.setCurrentIndex(0)
            if scroll_value and window._current_ref_id == selected_ref_id:
                # A genuine change may re-layout the detail; keep the reader's place.
                scroll_bar.setValue(scroll_value)

        def queue_library_refresh(self):
            window = self._window
            if (
                window._refresh_library_sources is None
                or window._library_refresh_closing
                or window._source_mutation_close_when_finished
                or window._preflight_close_when_finished
                or window._browser_install_close_when_finished
                or window._preview_close_when_finished
                or window._parsed_text_close_when_finished
                or not window.isEnabled()
                or window._proceed_preparing
                or window._pending_proceed_after_library_refresh
                or window._browser_capture_completion_pending
                or window._preflight_busy()
                or window._identity_operation_busy()
                or window._ocr_thread is not None
                or window._source_stage_busy()
                or time.monotonic() < window._next_library_refresh_at
            ):
                return
            window._next_library_refresh_at = time.monotonic() + 5.0
            window._next_source_mutation_id += 1
            window._source_mutation_queue.append({
                "request_id": window._next_source_mutation_id,
                "action": "library_refresh", "ref_id": None,
                "reload_inventory": window._library_inventory_refresh_pending,
            })
            window._start_next_source_mutation()
            window._refresh_source_mutation_ui()

    return InventoryRefreshController
