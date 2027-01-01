# core/gui/guided/layout_detail.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch detail panel shell, source tabs and identity review panel."""
from __future__ import annotations

from ..widgets.elided import build_elided_widgets


def build_detail_panel_shell(window, QtCore, QtWidgets, labels):
    window.detail_panel = QtWidgets.QFrame(window.detail_splitter)
    window.detail_panel.setObjectName("guidedFetchDetailsPanel")
    detail_panel_layout = QtWidgets.QVBoxLayout(window.detail_panel)
    detail_panel_layout.setContentsMargins(0, 0, 0, 0)
    detail_panel_layout.setSpacing(0)
    window.compact_navigation = QtWidgets.QWidget(window.detail_panel)
    window.compact_navigation.setObjectName("guidedFetchCompactNavigation")
    compact_navigation_layout = QtWidgets.QHBoxLayout(window.compact_navigation)
    compact_navigation_layout.setContentsMargins(0, 0, 0, 0)
    compact_navigation_layout.setSpacing(8)
    window.compact_back_button = QtWidgets.QPushButton(
        labels["guided_fetch_back_to_sources"], window.compact_navigation
    )
    window.compact_back_button.setObjectName("guidedFetchBackToSources")
    window.compact_back_button.setAccessibleName(
        labels["guided_fetch_back_to_sources"]
    )
    window.compact_back_button.setToolTip(
        labels["guided_fetch_back_to_sources"]
    )
    window.compact_back_button.clicked.connect(window._close_compact_details)
    compact_navigation_layout.addWidget(
        window.compact_back_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft
    )
    compact_navigation_layout.addStretch(1)
    window.compact_next_button = QtWidgets.QPushButton(
        labels["guided_fetch_next_unresolved"], window.compact_navigation
    )
    window.compact_next_button.setObjectName("guidedFetchNextUnresolved")
    window.compact_next_button.setAccessibleName(
        labels["guided_fetch_next_unresolved"]
    )
    window.compact_next_button.setToolTip(
        labels["guided_fetch_next_unresolved"]
    )
    window.compact_next_button.clicked.connect(window._next_unresolved)
    compact_navigation_layout.addWidget(
        window.compact_next_button, 0, QtCore.Qt.AlignmentFlag.AlignRight
    )
    window.compact_navigation.hide()
    detail_panel_layout.addWidget(window.compact_navigation)
    window.detail_page_stack = QtWidgets.QStackedWidget(window.detail_panel)
    window.detail_page_stack.setObjectName("guidedFetchDetailPages")
    return detail_panel_layout


def build_detail_tabs(window, QtCore, QtGui, QtWidgets, labels):
    ElidedLabel, ElidedButton = build_elided_widgets(QtCore, QtWidgets)
    window.detail_scroll = QtWidgets.QScrollArea(window.detail_panel)
    window.detail_scroll.setObjectName("guidedFetchDetailScroll")
    window.detail_scroll.setWidgetResizable(True)
    window.detail_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    window.detail_scroll.setHorizontalScrollBarPolicy(
        QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    window.detail_scroll.viewport().installEventFilter(window)
    window.detail_content = QtWidgets.QWidget()
    window.detail_content.setObjectName("guidedFetchDetailContent")
    detail_layout = QtWidgets.QVBoxLayout(window.detail_content)
    detail_layout.setContentsMargins(10, 0, 16, 0)
    detail_layout.setSpacing(4)
    detail_layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinimumSize)
    window.selected_source_heading = ElidedLabel(window.detail_content)
    window.selected_source_heading.setObjectName("selectedSourceHeading")
    window.selected_source_heading.setWordWrap(False)
    window.selected_source_heading.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Ignored,
        QtWidgets.QSizePolicy.Policy.Fixed,
    )
    window.selected_source_heading.set_full_text("")
    window.selected_source_heading.setMinimumWidth(0)
    selected_heading_row = QtWidgets.QHBoxLayout()
    selected_heading_row.setSpacing(6)
    selected_heading_row.addWidget(window.selected_source_heading, 1)
    window.close_detail_button = QtWidgets.QToolButton(window.detail_content)
    window.close_detail_button.setObjectName("guidedFetchCloseDetail")
    close_detail_label = labels.get(
        "guided_fetch_close_source_detail", "Close (Esc)"
    )
    window.close_detail_button.setAccessibleName(close_detail_label)
    window.close_detail_button.setToolTip(close_detail_label)
    window.close_detail_button.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
    window.close_detail_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    window.close_detail_button.setFixedSize(30, 30)
    window.close_detail_button.clicked.connect(window._close_source_detail)
    selected_heading_row.addWidget(window.close_detail_button)
    window.close_detail_button.setVisible(False)
    detail_layout.addLayout(selected_heading_row)
    window.tabs = QtWidgets.QTabWidget(window.detail_content)
    window.tabs.setObjectName("guidedFetchSourceTabs")
    window.tabs.tabBar().setObjectName("guidedFetchSourceTabBar")
    from ..shell.tab_scroller import install_tab_scroller
    window._tab_scroller = install_tab_scroller(
        window.tabs, QtCore, QtGui, QtWidgets,
        icon_factory=window._tab_scroll_icon,
        object_name_prefix="guidedFetchTabScroll",
    )
    window._tab_remainder_divider = QtWidgets.QFrame(window.tabs)
    window._tab_remainder_divider.setObjectName(
        "guidedFetchTabRemainderDivider"
    )
    window._tab_remainder_divider.setFrameShape(
        QtWidgets.QFrame.Shape.NoFrame
    )
    window._tab_remainder_divider.setAttribute(
        QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
    )
    window._tab_remainder_divider.setFixedHeight(1)
    window._tab_remainder_divider.show()
    window.tabs.tabBar().installEventFilter(window)
    window.tabs.installEventFilter(window)
    window.tabs.setMinimumWidth(0)
    window._tab_text = {}
    window._detail_views = {}
    window._preview_tab_widget = None
    tab_labels = {
        "Parsed": labels["guided_fetch_tab_parsed"],
        "Resolved": labels["guided_fetch_tab_resolved"],
        "Acquired": labels["guided_fetch_tab_acquired"],
        "Preview": labels["guided_fetch_tab_preview"],
    }
    for name in ("Parsed", "Resolved", "Acquired", "Preview"):
        panel, view = window._detail_panel(name)
        window.tabs.addTab(panel, tab_labels[name])
        window._detail_views[name] = view
        window._tab_text[name] = view["raw"]
        if name == "Preview":
            window._preview_tab_widget = panel
    window.tabs.currentChanged.connect(window._detail_tab_changed)
    window._staged_preview_active = False
    window.tabs.setMinimumHeight(200)
    window.tabs.setMaximumHeight(220)
    window.tabs.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Ignored,
        QtWidgets.QSizePolicy.Policy.Expanding,
    )
    return detail_layout


def build_identity_review_panel(window, QtCore, QtWidgets, labels, detail_layout):
    detail_layout.addWidget(window.tabs, 1)
    window.selection_guidance = QtWidgets.QLabel(
        labels["guided_fetch_select_reference"], window.detail_content
    )
    window.selection_guidance.setObjectName("selectionGuidance")
    window.selection_guidance.setWordWrap(True)
    window.selection_guidance.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Preferred,
        QtWidgets.QSizePolicy.Policy.Maximum,
    )
    detail_layout.addWidget(window.selection_guidance)
    window.identity_review_panel = QtWidgets.QFrame(window.detail_content)
    window.identity_review_panel.setObjectName("identityReviewPanel")
    identity_layout = QtWidgets.QVBoxLayout(window.identity_review_panel)
    identity_layout.setContentsMargins(2, 2, 2, 2)
    identity_layout.setSpacing(8)
    window.identity_facts_scroll = QtWidgets.QScrollArea(window.identity_review_panel)
    window.identity_facts_scroll.setObjectName("identityFactsScroll")
    window.identity_facts_scroll.setWidgetResizable(True)
    window.identity_facts_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    window.identity_facts_scroll.setHorizontalScrollBarPolicy(
        QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    window.identity_facts_scroll.setMinimumHeight(50)
    window.identity_review_facts = QtWidgets.QLabel(window.identity_facts_scroll)
    window.identity_review_facts.setObjectName("identityReviewFacts")
    window.identity_review_facts.setWordWrap(True)
    window.identity_review_facts.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
    window.identity_review_facts.setTextInteractionFlags(
        QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
    )
    window.identity_facts_scroll.setWidget(window.identity_review_facts)
    identity_layout.addWidget(window.identity_facts_scroll, 1)
    window.identity_queue_guidance = QtWidgets.QLabel(
        labels["guided_fetch_identity_queue_guidance"], window.identity_review_panel
    )
    window.identity_queue_guidance.setObjectName("identityQueueGuidance")
    window.identity_queue_guidance.setWordWrap(True)
    identity_layout.addWidget(window.identity_queue_guidance)
    window.identity_review_panel.setVisible(False)
    window._identity_review_tab = window.tabs.addTab(
        window.identity_review_panel, labels["guided_fetch_tab_identity"]
    )
    window.tabs.setTabEnabled(window._identity_review_tab, False)
