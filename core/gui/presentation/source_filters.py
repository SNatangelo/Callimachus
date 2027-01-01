# core/gui/presentation/source_filters.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source-table filter menu and source-page filtering helpers."""
from __future__ import annotations

from collections.abc import Mapping
from ..sources.filter_menu import (
    configure_source_filter_button,
    create_checkbox_source_menu,
    refresh_checkbox_source_menu,
    set_source_filter_count,
)


# Same height as Guided fetch's source search row (layout_header_source.py).
_SOURCE_CONTROL_HEIGHT = 34


def set_source_filter_button_text(window, text, labels=()):
    """Render the borderless text filter, e.g. "Show: All sources ▾"."""
    summary = " · ".join(labels) or text.get("atlas_all_sources", "All sources")
    window._atlas_filter_button.setText(
        text.get("atlas_show_filter", "Show: {filter} ▾").format(filter=summary)
    )


def install_source_filters(window, QtCore, QtWidgets, text, source_page_loader=None):
    def find_layout(layout, widget):
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item.widget() is widget:
                return layout
            child = item.layout()
            if child is not None:
                found = find_layout(child, widget)
                if found is not None:
                    return found
        return None

    toolbar = find_layout(window.source_search.parentWidget().layout(), window.source_search)
    if toolbar is None:
        raise RuntimeError("source search field is not attached to the source pane layout")
    toolbar.setContentsMargins(0, 0, 0, 12)  # toolbar-to-table gap
    toolbar.setSpacing(8)
    window._atlas_source_toolbar = toolbar
    # Existing single filters remain internal compatibility controls, hidden.
    window.source_filter.hide()
    window.source_phase_filter.hide()
    window._atlas_filter_keys = set()
    window._atlas_filter_phase = None
    button = QtWidgets.QPushButton(window._atlas_sources)
    button.setObjectName("sourceFiltersButton")
    button.setFlat(True)
    button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    window._atlas_filter_button = button
    set_source_filter_button_text(window, text)
    configure_source_filter_button(button, QtWidgets)
    # A borderless text filter: size to its text rather than a wide touch box.
    text_policy = button.sizePolicy()
    text_policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Maximum)
    button.setSizePolicy(text_policy)
    button.setMinimumWidth(0)
    # Search and "Show:" share one 34 px row, as in Guided fetch.
    button.setFixedHeight(_SOURCE_CONTROL_HEIGHT)
    window.source_search.setObjectName("sourceSearch")
    window.source_search.setFixedHeight(_SOURCE_CONTROL_HEIGHT)
    active = QtWidgets.QLabel(window._atlas_sources)
    active.setObjectName("mutedText")
    active.hide()
    window._atlas_filter_button = button
    window._atlas_filter_menu = None
    window._atlas_filter_label = active
    search_policy = window.source_search.sizePolicy()
    search_policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Expanding)
    search_policy.setVerticalPolicy(QtWidgets.QSizePolicy.Policy.Fixed)
    window.source_search.setSizePolicy(search_policy)
    toolbar.addWidget(button)
    toolbar.setStretch(toolbar.indexOf(window.source_search), 1)
    toolbar.setStretch(toolbar.indexOf(button), 0)

    def update_toolbar_layout():
        import shiboken6

        # A deferred call can outlive the window: its layouts are already gone.
        if not shiboken6.isValid(toolbar):
            return
        parent = toolbar.parentWidget()
        if parent is None:
            return
        margins = toolbar.contentsMargins()
        available = max(0, parent.width() - margins.left() - margins.right())
        search_minimum = max(220, window.source_search.minimumSizeHint().width())
        required = search_minimum + button.minimumSizeHint().width() + toolbar.spacing()
        direction = (
            QtWidgets.QBoxLayout.Direction.TopToBottom
            if available < required
            else QtWidgets.QBoxLayout.Direction.LeftToRight
        )
        if toolbar.direction() != direction:
            toolbar.setDirection(direction)
        toolbar.setStretch(
            toolbar.indexOf(window.source_search),
            0 if direction == QtWidgets.QBoxLayout.Direction.TopToBottom else 1,
        )
        toolbar.setStretch(toolbar.indexOf(button), 0)
        toolbar.invalidate()
        toolbar.activate()

    class SourceToolbarReflow(QtCore.QObject):
        def eventFilter(self, watched, event):  # noqa: N802 - Qt API name
            if event.type() == QtCore.QEvent.Type.Resize:
                QtCore.QTimer.singleShot(0, update_toolbar_layout)
            return False

    reflow = SourceToolbarReflow(window)
    toolbar.parentWidget().installEventFilter(reflow)
    window._atlas_source_toolbar_reflow = reflow
    window._atlas_update_source_toolbar_layout = update_toolbar_layout
    update_toolbar_layout()
    source_heading = QtWidgets.QLabel(text.get("atlas_sources_title", "Sources"), window._atlas_sources)
    source_heading.setObjectName("sectionTitle")
    source_heading.hide()
    window._atlas_sources.layout().insertWidget(0, source_heading)
    window._atlas_sources.layout().insertWidget(2, active)
    window._atlas_filter_actions = {}
    window._atlas_counts_cancel = None

    def request_counts():
        keys = tuple(window._atlas_filter_actions)
        if source_page_loader is None or not window._run_dir:
            apply_source_counts(window, {key: sum(matches_source(row, filters={key})
                                               for row in window._source_rows) for key in keys})
            return
        import threading
        window._invalidate_load("source_filter_counts")
        if window._atlas_counts_cancel is not None:
            window._atlas_counts_cancel.set()
        run_dir = window._run_dir
        for checkbox in window._atlas_filter_actions.values():
            set_source_filter_count(checkbox, "…")
        if (
            window._child_database_bootstrap_pending(run_dir)
            or window._child_source_page_waiting_for_overview(run_dir)
        ):
            return
        cancellation = threading.Event()
        window._atlas_counts_cancel = cancellation
        def count():
            counts = dict.fromkeys(keys, 0)
            offset = 0
            while not cancellation.is_set():
                page = source_page_loader(run_dir, offset, 80)
                rows = page.get("references") or ()
                if not rows:
                    break
                for row in rows:
                    for key in keys:
                        counts[key] += bool(matches_source(row, filters={key}))
                offset += len(rows)
                if offset >= int(page.get("total", offset)):
                    break
            return (run_dir, None if cancellation.is_set() else counts)
        window._queue_load("source_filter_counts", count)
    window._atlas_request_source_counts = request_counts


def apply_source_counts(window, counts):
    for key, checkbox in window._atlas_filter_actions.items():
        if key in counts:
            set_source_filter_count(checkbox, counts[key])
    refresh_checkbox_source_menu(window._atlas_filter_menu)




def refresh_source_filters(window, QtWidgets, text):
    if not hasattr(window, "_atlas_filter_menu"):
        return
    complete = bool(window._current_report_path())
    if complete == window._atlas_filter_phase:
        return
    window._atlas_filter_phase = complete
    window._atlas_filter_keys.clear()
    window._atlas_filter_label.clear()
    window._atlas_filter_label.hide()
    set_source_filter_button_text(window, text)
    choices =[("fulltext", text["fulltext"]), ("abstract", text["abstract"]),
               ("none", text["no_text"]), ("identity", text["atlas_identity_review"])]
    if complete:
        choices = [(key, text["atlas_outcome_"+key]) for key in
                   ("supports", "uncertain", "partial", "contradicts", "related", "off_topic",
                    "non_decidable")]
        choices.append(("technical", text["atlas_technical_errors"]))
    if window._atlas_filter_menu is not None:
        window._atlas_filter_menu.hide()
        window._atlas_filter_menu.deleteLater()

    def changed(key, checked):
        if checked:
            window._atlas_filter_keys.add(key)
        else:
            window._atlas_filter_keys.discard(key)
        selected = [label for value, label in choices if value in window._atlas_filter_keys]
        window._atlas_filter_label.setText(" · ".join(selected))
        # The selection is shown in the text filter itself; the label stays hidden.
        window._atlas_filter_label.setVisible(False)
        set_source_filter_button_text(window, text, selected)
        window._reset_source_page()

    def clear_filters(_checked=False):
        for checkbox in window._atlas_filter_actions.values():
            checkbox.setChecked(False)

    from PySide6 import QtCore, QtGui
    menu, actions = create_checkbox_source_menu(
        window._atlas_filter_button,
        QtCore,
        QtGui,
        QtWidgets,
        choices,
        checked_keys=window._atlas_filter_keys,
        clear_label=text["atlas_clear_filters"],
        on_toggle=changed,
        on_clear=clear_filters,
    )
    menu.aboutToShow.connect(window._atlas_request_source_counts)
    window._atlas_filter_menu = menu
    window._atlas_filter_actions = actions
    window._atlas_update_source_toolbar_layout()


def matches_source(row: Mapping, query: str = "", filters=()) -> bool:
    """Match source facts without inventing a source-level scientific verdict."""
    haystack = " ".join(str(row.get(k) or "") for k in
                        ("title", "source", "ref_id", "status", "result")).casefold()
    if query.strip().casefold() not in haystack:
        return False
    if not filters:
        return True
    availability = str(row.get("text") or row.get("availability") or row.get("tier") or "none").lower()
    outcomes = set(row.get("outcomes") or ())
    technical = bool(row.get("technical_errors"))
    for key in filters:
        if key in {"fulltext", "abstract", "none"} and availability == key:
            return True
        if key == "identity" and (row.get("review_labels") or row.get("status") == "richiede_intervento"):
            return True
        if key == "technical" and technical:
            return True
        if key in outcomes:
            return True
    return False


def filtered_source_page(loader, *, query="", filters=(), phase="", offset=0,
                         limit=30, sort_column=None, ascending=True, cancelled=None):
    """Scan compact bounded pages; retain only the requested result window."""
    import heapq
    import itertools

    def candidates():
        scan_offset = 0
        while cancelled is None or not cancelled.is_set():
            page = loader(scan_offset, limit)
            rows = page.get("references") or ()
            if not rows:
                return
            for row in rows:
                if matches_source(row, query, filters) and (not phase or row.get("phase") == phase):
                    yield row
            scan_offset += len(rows)
            if scan_offset >= int(page.get("total", scan_offset)):
                return

    rows = candidates()
    if sort_column is None:
        selected = list(itertools.islice(rows, offset, offset+limit+1))
    else:
        field = {0: "ref_number", 1: "title", 2: "phase", 3: "status", 4: "availability",
                 5: "risk_signal", 6: "review_labels", 7: "result"}.get(sort_column, "title")
        def key(row):
            value = row.get(field)
            return (int(value or 0) if field == "ref_number" else str(value or "").casefold())
        pick = heapq.nsmallest if ascending else heapq.nlargest
        selected = pick(offset+limit+1, rows, key=key)[offset:]
    return {"references": selected[:limit], "has_more": len(selected) > limit}
