# core/gui/presentation/collection_refresh.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Row-derived presentation refresh for the Library and History pages."""
from __future__ import annotations

from collections.abc import Mapping

from .collection_widgets import _localized


def _synchronize_library_filter_row_height(window) -> None:
    """Keep the search and filter controls aligned to their live font metrics."""
    controls = (window.cache_search, window.cache_filter)
    original_minimums = []
    for control in controls:
        original_minimum = control.property("_atlas_row_original_minimum_height")
        if original_minimum is None:
            original_minimum = control.minimumHeight()
            control.setProperty("_atlas_row_original_minimum_height", original_minimum)
        original_minimums.append(int(original_minimum))
        # Remove only the minimum height this helper may have applied before
        # measuring again; this lets a smaller font produce a shorter row.
        control.setMinimumHeight(int(original_minimum))
        control.ensurePolished()
        control.updateGeometry()

    shared_height = max(
        *(control.sizeHint().height() for control in controls),
        *(control.minimumSizeHint().height() for control in controls),
        *original_minimums,
    )
    for control in controls:
        control.setMinimumHeight(shared_height)


def set_pending_count(window, count: int | None) -> None:
    """Show a known pending-review count supplied by the existing app layer."""
    try:
        value = int(count) if count is not None else None
    except (TypeError, ValueError, OverflowError):
        value = None
    normalized = value if value is not None and value >= 0 else None
    window._atlas_library_pending_count = normalized
    sidebar = getattr(window, "_atlas_sidebar", None)
    if sidebar is not None:
        sidebar.set_pending_count(normalized)
    _refresh_pending_banner(window, getattr(window, "_library_text", None) or {})


def _refresh_library(window, QtCore, QtWidgets, text) -> None:
    if not hasattr(window, "cache_table"):
        return
    window.cache_summary.setVisible(bool(getattr(window,"_library_busy",False)))
    window._library_text = text
    count = getattr(window, "_atlas_library_pending_count", None)
    set_pending_count(window, count)
    _refresh_library_subtitle(window, text)
    window._atlas_library_loaded_count.setText(text.get("atlas_loaded_count", "{count} loaded").format(count=len(getattr(window,"_cache_rows",()))))
    loading = "cache_page" in getattr(window, "_loading_kinds", set())
    if loading:
        loading_text = _localized(
            text, "atlas_loading_more", getattr(window, "_language", "en"),
            "Caricamento…", "Loading…",
        )
        window.cache_more_button.setText(loading_text)
    else:
        base = text.get("atlas_load_more", "Load more")
        total = int(getattr(window, "_atlas_cache_total", 0) or 0)
        loaded = len(getattr(window, "_cache_rows", ()))
        window.cache_more_button.setText(base)
    table = window.cache_table
    for row_index in range(table.rowCount()):
        item = table.item(row_index, 0)
        payload = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None
        if not isinstance(payload, Mapping):
            continue
        availability_item = table.item(row_index, 2)
        if availability_item is not None:
            tier = str(payload.get("tier") or payload.get("availability") or "none").lower()
            tips = []
            if tier == "abstract":
                tips.append(text.get("abstract_retry_tip", ""))
            if payload.get("original_available"):
                tips.append(text.get("library_original_stored_tip", "Original stored"))
            availability_item.setToolTip("\n".join(tip for tip in tips if tip))


def _refresh_history(window, text, QtCore, QtGui) -> None:
    if not hasattr(window, "history_table"):
        return
    table = window.history_table
    language = getattr(window, "_language", "en")
    pending = any(
        isinstance(row, Mapping) and row.get("summary_pending")
        for row in getattr(window, "_history_rows", ())
    )
    loading = bool(
        getattr(window, "_loading_kinds", set())
        & {"history", "history_page", "history_details"}
    ) or pending
    if loading:
        message = _localized(text, "history_loading_summaries", language,
                             "Caricamento dei riepiloghi visibili…",
                             "Loading visible summaries…")
        window._atlas_history_loading.setText(message)
    window._atlas_history_loading.setVisible(loading)
    window._atlas_history_spinner.setVisible(loading)

    from core.gui.history.detail_data import history_status_colors

    dark = bool(getattr(window, "_dark", False))
    for row_index in range(table.rowCount()):
        status_item = table.item(row_index, 3)
        if status_item is not None:
            kind = status_item.data(QtCore.Qt.ItemDataRole.UserRole + 3)
            status_item.setForeground(
                QtGui.QBrush(QtGui.QColor(history_status_colors(str(kind), dark)[0]))
            )
    rows_view = getattr(getattr(window, "_history_page_controller", None), "rows_view", None)
    previous = getattr(window, "_history_row_dark", None)
    window._history_row_dark = dark
    if rows_view is not None and previous is not None and previous != dark:
        # Row buttons and detail panels bake the theme in: rebuild them.
        window._apply_history_rows(window._history_rows)


def _history_outcome_color(row, dark: bool) -> str:
    """Color durable run states without changing any verdict semantics."""
    muted = "#b6c4d8" if dark else "#61728b"
    if not isinstance(row, Mapping) or row.get("available", True) is not True:
        return muted

    status = str(row.get("run_status") or "").strip().lower()
    if status in {"paused", "interrupted"}:
        return "#f7bd54" if dark else "#b45309"
    if (status == "completed" and str(row.get("phase") or "").lower() == "done"
            and row.get("completed", True) is not False):
        return "#a5f3c5" if dark else "#087846"
    return muted


def _set_history_tooltips(window, text) -> None:
    icons = (
        (window.library_import_button, "paper-add"),
        (window.history_resume_button, "play"),
        (window.history_parse_review_button, "file"),
        (window.history_report_button, "history"),
        (window.history_verify_fork_button, "check"),
        (window.history_open_report_button, "file"),
        (window.history_report_folder_button, "folder"),
        (window.history_view_sources_button, "file"),
        (window.history_stored_reports_button, "history"),
        (window.history_export_report_button, "download"),
        (window.history_delete_button, "trash"),
        (window.history_delete_run_button, "trash"),
        (window.cache_delete_button, "trash"),
    )
    window._atlas_collection_icon_keys = icons
    for button, key in icons:
        button.setProperty("atlasIcon", key)


def _refresh_pending_banner(window, text) -> None:
    """Banner only when reviews wait; the menu always offers the review entry."""
    banner = getattr(window, "_atlas_library_pending_banner", None)
    if banner is None:
        return
    text = text or getattr(window, "_library_text", None) or {}
    count = getattr(window, "_atlas_library_pending_count", None)
    visible = count is not None and count > 0
    if visible:
        if getattr(window, "_library_compact", False):
            message = text.get("library_pending_banner_short", "{count} waiting for review")
            action = text.get("library_review_now_short", "Review →")
        elif count == 1:
            message = text.get("library_pending_banner_one", "1 imported paper is waiting for your review.")
            action = text.get("library_review_now", "Review now →")
        else:
            message = text.get("library_pending_banner", "{count} imported papers are waiting for your review.")
            action = text.get("library_review_now", "Review now →")
        window._atlas_library_pending_message.setText(message.format(count=count))
        window.library_pending_button.setText(action)
    banner.setVisible(visible)


def _refresh_library_subtitle(window, text) -> None:
    """"Saved sources and texts · N papers"; on narrow widths just "N papers"."""
    papers = int(getattr(window, "_atlas_cache_total", 0) or 0) or len(getattr(window, "_cache_rows", ()))
    base = _localized(text, "atlas_library_subtitle", getattr(window, "_language", "en"),
                      "Fonti e testi salvati", "Saved sources and texts")
    count = text.get("library_papers_count_one" if papers == 1 else "library_papers_count",
                     "{count} papers").format(count=papers) if papers else ""
    if getattr(window, "_library_compact", False):
        window._atlas_library_subtitle.setText(count or base)
    else:
        window._atlas_library_subtitle.setText(base + (" · " + count if count else ""))
