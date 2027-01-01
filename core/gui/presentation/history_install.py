# core/gui/presentation/history_install.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""One-time installation of the restyled History page."""
from __future__ import annotations

from .collection_refresh import _refresh_history, _set_history_tooltips
from .collection_widgets import (
    _adjust_font, _clear_layout, _install_compact_page_reflow, _localized,
)


def _install_history(window, QtCore, QtGui, QtWidgets, text) -> None:
    tab = window.history_stack.parentWidget()
    layout = tab.layout()
    _clear_layout(layout, QtCore)
    layout.setContentsMargins(30, 26, 30, 0)
    layout.setSpacing(12)

    language = getattr(window, "_language", "en")
    heading = tab.findChild(QtWidgets.QLabel, "pageTitle")
    if heading is None:
        raise RuntimeError("History page title is missing")
    heading_row = QtWidgets.QHBoxLayout()
    heading_row.addWidget(heading)
    heading_row.addStretch(1)
    loading = QtWidgets.QLabel(tab)
    loading.setObjectName("historyLoadingStatus")
    loading.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
    loading.hide()
    spinner = QtWidgets.QLabel(tab)
    spinner.setFixedSize(22,22)
    spinner.hide()
    heading_row.addWidget(spinner)
    heading_row.addWidget(loading)
    window._atlas_history_spinner = spinner
    window._atlas_history_loading = loading
    layout.addLayout(heading_row)

    subtitle = QtWidgets.QLabel(
        _localized(text, "atlas_history_subtitle", language,
                   "Le analisi eseguite in Callimachus",
                   "Analyses run in Callimachus"), tab
    )
    subtitle.setObjectName("pageSubtitle")
    layout.addWidget(subtitle)
    window._atlas_history_subtitle = subtitle

    # "N selected - Export - Delete": shown only while runs are checked.
    selection_bar = QtWidgets.QWidget(tab)
    selection_bar.setObjectName("historySelectionBar")
    selection_layout = QtWidgets.QHBoxLayout(selection_bar)
    selection_layout.setContentsMargins(0, 0, 0, 0)
    selection_layout.setSpacing(12)
    selected_label = QtWidgets.QLabel(selection_bar)
    selected_label.setObjectName("historySelectionSummary")
    export_button = QtWidgets.QPushButton(text["export_report"], selection_bar)
    export_button.setObjectName("historyBarExport")
    export_button.setToolTip(text["export_report_tip"])
    export_button.setEnabled(False)

    def export_checked_run():
        # The bar acts on the checked run only, never on a row a menu once targeted.
        from core.gui.history.rows import history_state

        history_state(window).target = None
        window._update_history_actions()
        if window.history_bar_export_button.isEnabled():
            window.history_export_report_button.click()

    export_button.clicked.connect(export_checked_run)
    window.history_select_all.setObjectName("historySelectAll")
    window.history_delete_button.setObjectName("historyDeleteSelected")
    window.history_delete_button.setParent(selection_bar)
    selection_layout.addWidget(selected_label)
    selection_layout.addWidget(export_button)
    selection_layout.addWidget(window.history_delete_button)
    selection_layout.addStretch(1)
    selection_bar.hide()
    layout.addWidget(selection_bar)
    window._atlas_history_selection_bar = selection_bar
    window._atlas_history_selection_label = selected_label
    window.history_bar_export_button = export_button
    window._atlas_history_bar_buttons = (export_button, window.history_delete_button)

    panel = QtWidgets.QFrame(tab)
    panel.setObjectName("collectionTablePanel")
    # No outer border: only the separators between runs.
    panel.setStyleSheet("QFrame#collectionTablePanel { border: 0; border-radius: 0; }")
    panel_layout = QtWidgets.QVBoxLayout(panel)
    panel_layout.setContentsMargins(0, 0, 0, 0)
    panel_layout.setSpacing(0)
    window.history_table.setObjectName("historyTable")
    window.history_table.setSelectionBehavior(
        QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
    )
    window.history_table.setTextElideMode(QtCore.Qt.TextElideMode.ElideRight)
    panel_layout.addWidget(window.history_stack, 1)
    panel_layout.addWidget(window.history_more_button)
    window._atlas_history_panel = panel
    _install_history_empty_state(window, QtCore, QtGui, QtWidgets, text)
    layout.addWidget(panel, 1)
    layout.addSpacing(40)  # approved bottom spacing under the list
    _install_compact_page_reflow(
        window, tab, subtitle, layout, QtCore,
        attr_name="_atlas_history_reflow",
        compact_insets=(8, 12, 8, 0),
        visibility_widgets=(),
        reflow_widgets=(),
    )

    window._atlas_history_heading = heading
    window.history_table.itemSelectionChanged.connect(
        lambda: _refresh_history(window, text, QtCore, QtGui)
    )
    window.history_table.itemSelectionChanged.connect(
        lambda: window._atlas_history_reflow.sync()
    )
    _set_history_tooltips(window, text)

def _install_history_empty_state(window, QtCore, QtGui, QtWidgets, text) -> None:
    if window.history_stack.count() < 3:
        return
    empty_page = window.history_stack.widget(2)
    layout = empty_page.layout()
    if layout is None or getattr(window, "_atlas_history_empty_title", None) is not None:
        return

    language = getattr(window, "_language", "en")
    icon_label = QtWidgets.QLabel(empty_page)
    icon_label.setObjectName("emptyStateIcon")
    icon_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    icon_label.setFixedSize(96, 96)
    title = QtWidgets.QLabel(
        _localized(
            text, "atlas_history_empty_title", language,
            "Nessuna analisi nella cronologia", "No analyses in history",
        ),
        empty_page,
    )
    title.setObjectName("emptyStateTitle")
    title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    title_font = _adjust_font(
        title.font(), QtGui, pixel_delta=2, min_pixel=18,
        point_delta=2.0, min_point=13.0,
    )
    title_font.setBold(True)
    title.setFont(title_font)
    layout.insertWidget(1, icon_label, 0, QtCore.Qt.AlignmentFlag.AlignCenter)
    layout.insertWidget(2, title, 0, QtCore.Qt.AlignmentFlag.AlignCenter)
    window._atlas_history_empty_icon = icon_label
    window._atlas_history_empty_title = title
