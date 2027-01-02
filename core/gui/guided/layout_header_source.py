# core/gui/guided/layout_header_source.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch brand header, source list panel and source table/splitter assembly."""
from __future__ import annotations

from ..sources.filter_menu import (
    configure_source_filter_button,
    create_checkbox_source_menu,
)
from ..sources.row_delegate import build_source_row_delegate


def build_brand_header(window, QtCore, QtGui, QtWidgets, _callimachus_wordmark, labels):
    central = QtWidgets.QWidget(window)
    central.setObjectName("guidedFetchCentral")
    layout = QtWidgets.QVBoxLayout(central)
    layout.setContentsMargins(18, 16, 18, 0)
    layout.setSpacing(12)
    header = QtWidgets.QFrame(central)
    header.setObjectName("brandHeader")
    header_layout = QtWidgets.QHBoxLayout(header)
    header_layout.setContentsMargins(8, 5, 8, 5)
    logo = QtWidgets.QLabel(header)
    logo.setObjectName("brandLogo")
    logo.setPixmap(_callimachus_wordmark(
        QtCore, QtGui, 215, 46, window.devicePixelRatioF(), dark=False
    ))
    logo.setFixedSize(215, 46)
    logo.setScaledContents(False)
    window.brand_logo = logo
    header_layout.addWidget(logo)
    header_layout.addStretch()
    window.font_smaller = QtWidgets.QPushButton("A−", header)
    window.font_smaller.setObjectName("fontSmaller")
    font_smaller = labels.get("font_decrease", "Decrease interface font size")
    window.font_smaller.setToolTip(font_smaller)
    window.font_smaller.setAccessibleName(font_smaller)
    window.font_smaller.clicked.connect(lambda: window._change_font_size(-1))
    header_layout.addWidget(window.font_smaller)
    window.font_larger = QtWidgets.QPushButton("A+", header)
    window.font_larger.setObjectName("fontLarger")
    font_larger = labels.get("font_increase", "Increase interface font size")
    window.font_larger.setToolTip(font_larger)
    window.font_larger.setAccessibleName(font_larger)
    window.font_larger.clicked.connect(lambda: window._change_font_size(1))
    header_layout.addWidget(window.font_larger)
    window.theme_toggle = QtWidgets.QPushButton(labels["theme_dark"], header)
    window.theme_toggle.setObjectName("themeToggle")
    window.theme_toggle.setCheckable(True)
    window.theme_toggle.toggled.connect(window._set_dark_theme)
    header_layout.addWidget(window.theme_toggle)
    layout.addWidget(header)
    return central, layout


# Search field and «Show» dropdown share one row at the same height.
_SOURCE_CONTROL_HEIGHT = 34


def build_source_list_panel(window, QtCore, QtGui, QtWidgets, labels, central):
    SourceRowDelegate = build_source_row_delegate(QtCore, QtGui, QtWidgets)[0]
    window.detail_splitter = QtWidgets.QSplitter(
        QtCore.Qt.Orientation.Horizontal, central
    )
    window.detail_splitter.setObjectName("detailSplitter")
    window.detail_splitter.setChildrenCollapsible(False)
    window.detail_splitter.setHandleWidth(7)

    window.source_panel = QtWidgets.QFrame(window.detail_splitter)
    window.source_panel.setObjectName("sourceListPanel")
    source_layout = QtWidgets.QVBoxLayout(window.source_panel)
    source_layout.setContentsMargins(0, 0, 0, 0)
    source_layout.setSpacing(0)
    window.source_filter_header = QtWidgets.QWidget(window.source_panel)
    window.source_filter_header.setObjectName("sourceFilterHeader")
    source_header = QtWidgets.QBoxLayout(
        QtWidgets.QBoxLayout.Direction.LeftToRight,
        window.source_filter_header,
    )
    source_header.setContentsMargins(12, 10, 12, 10)
    source_header.setSpacing(10)
    source_identity = QtWidgets.QVBoxLayout()
    source_identity.setSpacing(2)
    window.source_title_label = QtWidgets.QLabel(
        labels["guided_fetch_sources_title"], window.source_panel
    )
    window.source_title_label.setObjectName("guidedFetchSourcesTitle")
    window.source_count_label = QtWidgets.QLabel(window.source_panel)
    window.source_count_label.setObjectName("guidedFetchSourceCount")
    # «Fonti» and its grey count, then the search field and the «Show» dropdown.
    title_row = QtWidgets.QHBoxLayout()
    title_row.setSpacing(8)
    title_row.addWidget(window.source_title_label)
    title_row.addWidget(window.source_count_label)
    title_row.addStretch(1)
    source_identity.addLayout(title_row)
    window.source_list_hint = QtWidgets.QLabel(
        labels["guided_fetch_source_list_hint"], window.source_panel
    )
    window.source_list_hint.setObjectName("guidedFetchSourceListHint")
    window.source_list_hint.setToolTip(labels["guided_fetch_source_list_hint"])
    # The pointer cursor and row hover already say the rows open; no hint line.
    window.source_list_hint.hide()
    source_header.addLayout(source_identity)
    source_controls = QtWidgets.QHBoxLayout()
    source_controls.setSpacing(8)
    window.source_search = QtWidgets.QLineEdit(window.source_filter_header)
    window.source_search.setObjectName("guidedFetchSourceSearch")
    window.source_search.setPlaceholderText(labels["guided_fetch_search_sources"])
    window.source_search.setAccessibleName(labels["guided_fetch_search_sources"])
    window.source_search.setClearButtonEnabled(True)
    window.source_search.setFixedHeight(_SOURCE_CONTROL_HEIGHT)
    window.source_search.setMinimumWidth(140)
    window.source_search.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed
    )
    window.source_search.textChanged.connect(lambda _text: window._filter_sources())
    source_controls.addWidget(window.source_search, 1)
    window.source_filter = QtWidgets.QPushButton(
        labels["guided_fetch_show_sources"], window.source_filter_header
    )
    window.source_filter.setObjectName("sourceFilter")
    window.source_filter.setAccessibleName(
        labels.get("guided_fetch_filter_accessible", "Filter sources")
    )
    window.source_filter.setToolTip(labels["guided_fetch_filter_tooltip"])
    configure_source_filter_button(window.source_filter, QtWidgets)
    # A normal-sized dropdown after the search field: never narrower than its
    # label, while the search field takes the remaining width.
    window.source_filter.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed
    )
    window.source_filter.setMinimumWidth(0)
    window.source_filter.setFixedHeight(_SOURCE_CONTROL_HEIGHT)
    source_controls.addWidget(window.source_filter)
    source_header.addLayout(source_controls, 1)
    window.source_filter_header_layout = source_header
    window._source_filter_identity_layout = source_identity
    window._source_filter_controls_layout = source_controls
    window._guided_filter_keys = set()
    window.source_filter_menu, window.source_filter_checks = create_checkbox_source_menu(
        window.source_filter,
        QtCore,
        QtGui,
        QtWidgets,
        (
            ("fulltext", labels["guided_fetch_filter_fulltext"]),
            ("abstract", labels["guided_fetch_filter_abstract"]),
            ("none", labels["guided_fetch_filter_none"]),
            ("identity_required", labels["guided_fetch_filter_identity_required"]),
        ),
        clear_label=labels.get("guided_fetch_clear_filters", "Remove filters"),
        on_toggle=window._source_filter_toggled,
        on_clear=window._clear_source_filter_selection,
    )
    window.source_filter_menu.aboutToShow.connect(
        window._update_guided_filter_counts
    )
    window.source_filter_header.installEventFilter(window)
    source_layout.addWidget(window.source_filter_header)

    window.table = QtWidgets.QTableWidget(0, 6, window.source_panel)
    window.table.setObjectName("sourceTable")
    window.table.setHorizontalHeaderLabels([
        "", labels["source"], labels["text_availability"],
        labels["ocr_column"], labels["risk_signal"], labels["guided_fetch_review"],
    ])
    window.table.setWordWrap(True)
    window.table.setTextElideMode(QtCore.Qt.TextElideMode.ElideNone)
    window.table.setSelectionBehavior(
        QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
    )
    window.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    window.table.setAlternatingRowColors(False)
    window.table.setShowGrid(False)
    window.table.setIconSize(QtCore.QSize(18, 18))
    window._source_row_delegate = SourceRowDelegate(window.table)
    window.table.setItemDelegate(window._source_row_delegate)
    window.table.setMouseTracking(True)
    window.table.viewport().setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    window._source_viewport = window.table.viewport()
    window._source_viewport.installEventFilter(window)
    window.table.entered.connect(
        lambda index: window._set_source_hover_row(index.row())
    )
    window.table.verticalHeader().setVisible(False)
    window.table.verticalHeader().setDefaultSectionSize(84)
    window.table.verticalHeader().setMinimumSectionSize(80)
    source_header = window.table.horizontalHeader()
    source_header.setMinimumHeight(40)
    source_header.setDefaultAlignment(
        QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
    )
    source_header.setSectionResizeMode(
        0, QtWidgets.QHeaderView.ResizeMode.Fixed
    )
    window.table.setColumnWidth(0, 42)
    source_header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
    for column, width in ((2, 224), (3, 126), (4, 104), (5, 120)):
        source_header.setSectionResizeMode(
            column, QtWidgets.QHeaderView.ResizeMode.Fixed
        )
        window.table.setColumnWidth(column, width)
    source_header.sectionResized.connect(
        lambda *_args: QtCore.QTimer.singleShot(
            0, window.table, window.table.resizeRowsToContents
        )
    )
    window.table.setColumnHidden(4, True)
    window.table.setMinimumWidth(610)
    window.table.setMinimumHeight(140)
    from core.gui.shell.resize import install_table_resize
    install_table_resize(
        window.table, QtCore, QtWidgets, fill_column=1,
        preferred_minimum_widths={0: 42, 1: 200, 2: 224, 3: 126, 4: 104, 5: 120},
    )
    window.table.itemSelectionChanged.connect(window._table_selection_changed)
    window.table.itemClicked.connect(window._open_compact_details_from_item)
    window.table.itemActivated.connect(window._open_compact_details_from_item)

    window.source_session_summary = QtWidgets.QLabel(window.source_panel)
    window.source_session_summary.setObjectName("sourceSessionSummary")
    window.source_session_summary.setWordWrap(True)
    window.source_session_summary.setVisible(False)
    return source_layout


def assemble_source_table_and_splitter(window, QtCore, QtWidgets, labels, central, layout, source_layout):
    window.source_table_stack = QtWidgets.QStackedWidget(window.source_panel)
    window.source_table_stack.setObjectName("sourceTableStack")
    window.source_table_stack.addWidget(window.table)
    window.source_empty_state = QtWidgets.QWidget(window.source_table_stack)
    window.source_empty_state.setObjectName("sourceFilterEmptyState")
    empty_layout = QtWidgets.QVBoxLayout(window.source_empty_state)
    empty_layout.setContentsMargins(16, 16, 16, 16)
    empty_layout.addStretch(1)
    window.source_empty_icon = QtWidgets.QLabel(window.source_empty_state)
    window.source_empty_icon.setObjectName("sourceFilterEmptyIcon")
    window.source_empty_icon.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    empty_layout.addWidget(window.source_empty_icon)
    window.source_empty_label = QtWidgets.QLabel(
        labels["guided_fetch_no_sources_match"], window.source_empty_state
    )
    window.source_empty_label.setObjectName("sourceFilterEmptyLabel")
    window.source_empty_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    window.source_empty_label.setWordWrap(True)
    empty_layout.addWidget(window.source_empty_label)
    window.clear_source_filter_button = QtWidgets.QPushButton(
        labels.get("guided_fetch_clear_filters", "Remove filters"),
        window.source_empty_state,
    )
    window.clear_source_filter_button.setObjectName("clearSourceFiltersButton")
    window.clear_source_filter_button.clicked.connect(
        window._clear_source_filter_selection
    )
    empty_layout.addWidget(
        window.clear_source_filter_button, 0,
        QtCore.Qt.AlignmentFlag.AlignHCenter,
    )
    empty_layout.addStretch(1)
    window.source_table_stack.addWidget(window.source_empty_state)
    window.source_table_stack.setCurrentWidget(window.table)
    source_layout.addWidget(window.source_table_stack, 1)
    source_layout.addWidget(window.source_session_summary)

    window.detail_splitter.addWidget(window.source_panel)
    window.detail_splitter.addWidget(window.detail_panel)
    window.detail_splitter.setStretchFactor(0, 60)
    window.detail_splitter.setStretchFactor(1, 40)
    window.detail_splitter.setSizes([780, 520])
    window.detail_splitter.splitterMoved.connect(
        lambda *_args: window._update_action_layouts()
    )
    layout.addWidget(window.detail_splitter, 1)
    window.guided_fetch_footer = QtWidgets.QFrame(central)
    window.guided_fetch_footer.setObjectName("guidedFetchFooter")
