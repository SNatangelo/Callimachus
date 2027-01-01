# core/gui/reviews/parse_build.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Construction of the dialog widget tree."""
from __future__ import annotations

from typing import Any


def make_build_controller(QtCore, QtGui, QtWidgets, labels):
    """Return the build section controller class bound to one dialog's inputs."""

    class BuildController:
        """Construction of the dialog widget tree.

        State stays on the window.
        """

        def __init__(self, window):
            self.window = window

        def _build(self):
            window = self.window
            root = QtWidgets.QVBoxLayout(window)
            root.setContentsMargins(0, 16, 0, 0)
            root.setSpacing(14)
            window.workspace = QtWidgets.QWidget(window)
            window.workspace.setObjectName("parseReviewWorkspace")
            window.workspace.installEventFilter(window)
            from ..presentation.icons import icon as _icon
            window.header_block = QtWidgets.QWidget(window)
            window.header_block.setObjectName("parseReviewHeader")
            header_layout = QtWidgets.QVBoxLayout(window.header_block)
            header_layout.setContentsMargins(18, 0, 18, 0)
            header_layout.setSpacing(6)
            window._header_layout = header_layout
            # One counter: "decided/total", the bar on the same row, and a
            # dot legend below. The full sentence is the accessible name.
            window.progress_strip_host = QtWidgets.QWidget(window.header_block)
            window.progress_strip_host.setObjectName("parseReviewProgressStripHost")
            strip_layout = QtWidgets.QHBoxLayout(window.progress_strip_host)
            strip_layout.setContentsMargins(0, 0, 0, 0)
            strip_layout.setSpacing(10)
            window.progress_count = QtWidgets.QLabel("", window.progress_strip_host)
            window.progress_count.setObjectName("parseReviewProgressCount")
            strip_layout.addWidget(window.progress_count)
            from core.gui.reviews.progress_strip import create_review_progress_strip
            window.progress_strip = create_review_progress_strip(
                QtCore, QtGui, QtWidgets, window.progress_strip_host,
                on_activate=window._open_task_index,
                tooltip_provider=window._progress_strip_tooltip,
            )
            window.progress_strip.setObjectName("parseReviewProgressStrip")
            window.progress_strip.setAccessibleName(labels["progress_strip"])
            strip_layout.addWidget(window.progress_strip, 1)
            strip_layout.addStretch(0)
            window.progress_strip_host.hide()
            header_layout.addWidget(window.progress_strip_host)
            window.progress_subtitle = QtWidgets.QLabel("", window.header_block)
            window.progress_subtitle.setObjectName("parseReviewProgressSubtitle")
            window.progress_subtitle.setTextFormat(QtCore.Qt.TextFormat.RichText)
            window.progress_subtitle.hide()
            header_layout.addWidget(window.progress_subtitle)
            root.addWidget(window.header_block)

            window.tab_row = QtWidgets.QWidget(window)
            window.tab_row.setObjectName("parseReviewTabRow")
            tab_row_layout = QtWidgets.QHBoxLayout(window.tab_row)
            tab_row_layout.setContentsMargins(18, 0, 18, 0)
            tab_row_layout.setSpacing(0)
            window._tab_row_layout = tab_row_layout
            window.summary_button = QtWidgets.QPushButton(window.tab_row)
            window.summary_button.setObjectName("parseReviewSummaryTab")
            window.summary_button.setCheckable(True)
            window.summary_button.setFlat(True)
            window.summary_button.setAutoDefault(False)
            window.summary_button.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
            window.summary_button.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Minimum,
                QtWidgets.QSizePolicy.Policy.Preferred,
            )
            summary_layout = QtWidgets.QHBoxLayout(window.summary_button)
            window._summary_layout = summary_layout
            summary_layout.setContentsMargins(0, 8, 12, 8)
            summary_layout.setSpacing(8)
            window.summary_label = QtWidgets.QLabel(
                labels["summary"], window.summary_button
            )
            window.summary_label.setObjectName("parseReviewSummaryLabel")
            window.summary_badge = QtWidgets.QLabel("", window.summary_button)
            window.summary_badge.setObjectName("parseReviewSummaryBadge")
            window.summary_badge.setFixedSize(8, 8)
            for part in (window.summary_label, window.summary_badge):
                part.setAttribute(
                    QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
                )
                summary_layout.addWidget(part)
            window.summary_button.setAccessibleName(labels["summary"])
            window.summary_button.clicked.connect(window._summary_clicked)
            tab_row_layout.addWidget(window.summary_button)
            window._fit_summary_button()
            window.tab_divider = QtWidgets.QFrame(window.tab_row)
            window.tab_divider.setObjectName("parseReviewTabDivider")
            window.tab_divider.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            window.tab_divider.setFixedWidth(1)
            window.tab_divider.setStyleSheet("background: #d1def2;")
            tab_row_layout.addWidget(window.tab_divider)
            window.task_tabs = QtWidgets.QTabBar(window.tab_row)
            window.task_tabs.setObjectName("parseReviewTaskTabs")
            window.task_tabs.setAccessibleName(labels["overview_heading"])
            window.task_tabs.setExpanding(False)
            window.task_tabs.setUsesScrollButtons(True)
            window.task_tabs.setElideMode(QtCore.Qt.TextElideMode.ElideNone)
            window.task_tabs.setTabsClosable(False)
            window.task_tabs.setIconSize(QtCore.QSize(10, 10))
            window.task_tabs.setDrawBase(False)
            window.task_tabs.tabBarClicked.connect(window._tab_clicked)
            tab_row_layout.addWidget(window.task_tabs, 1)
            from core.gui.shell.tab_scroller import install_tab_scroller
            window._tab_scroller = install_tab_scroller(
                window.task_tabs, QtCore, QtGui, QtWidgets,
                icon_factory=lambda direction: _icon(
                    QtCore, QtGui, f"arrow-{direction}", window._tab_accent, 20
                ),
                object_name_prefix="parseReviewTabScroll",
            )
            window.list_button = QtWidgets.QToolButton(window.tab_row)
            window.list_button.setObjectName("parseReviewTaskList")
            window.list_button.setText("▾")
            window.list_button.setIcon(_icon(QtCore, QtGui, "menu", window._tab_accent, 20))
            window.list_button.setToolButtonStyle(
                QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            )
            window.list_button.setPopupMode(
                QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup
            )
            window.list_button.setAccessibleName(labels["list_all"])
            window.list_button.setToolTip(labels["list_all"])
            window.list_button.setStyleSheet(
                "QToolButton::menu-indicator { image: none; width: 0px; }"
            )
            window.list_menu = QtWidgets.QMenu(window.list_button)
            window.list_menu.setObjectName("parseReviewTaskListMenu")
            window.list_menu.aboutToShow.connect(window._rebuild_list_menu)
            window.list_button.setMenu(window.list_menu)
            tab_row_layout.insertWidget(0, window.list_button)
            tab_row_layout.insertSpacing(1, 6)
            root.addWidget(window.tab_row)
            root.addWidget(window.workspace, 1)

            window.overview_scroll = QtWidgets.QScrollArea(window.workspace)
            window.overview_scroll.setObjectName("parseReviewOverviewScroll")
            window.overview_scroll.setWidgetResizable(True)
            window.overview_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            window.overview_scroll.setHorizontalScrollBarPolicy(
                QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            window.overview_content = QtWidgets.QWidget(window.overview_scroll)
            window.overview_content.setObjectName("parseReviewOverview")
            window.overview_layout = QtWidgets.QVBoxLayout(window.overview_content)
            window.overview_layout.setContentsMargins(18, 8, 18, 16)
            window.overview_layout.setSpacing(12)
            window.overview_heading = QtWidgets.QLabel(
                labels["overview_heading"], window.overview_content
            )
            window.overview_heading.setObjectName("parseReviewOverviewHeading")
            window.overview_heading.setWordWrap(True)
            window.overview_layout.addWidget(window.overview_heading)
            window.filter_row = QtWidgets.QWidget(window.overview_content)
            window.filter_row.setObjectName("parseReviewFilterRow")
            filter_layout = QtWidgets.QHBoxLayout(window.filter_row)
            filter_layout.setContentsMargins(0, 0, 0, 0)
            filter_layout.setSpacing(8)
            window._filter_group = QtWidgets.QButtonGroup(window.filter_row)
            window._filter_group.setExclusive(True)
            window._filter_chips: dict[str, Any] = {}
            for key in ("all", "pending", "decided"):
                chip = QtWidgets.QPushButton(window.filter_row)
                chip.setObjectName(f"parseReviewFilter_{key}")
                chip.setProperty("role", "filterChip")
                chip.setCheckable(True)
                chip.setAutoDefault(False)
                chip.setMinimumWidth(1)
                chip.setChecked(key == window._summary_filter)
                chip.clicked.connect(
                    lambda _checked=False, value=key: window._set_summary_filter(value)
                )
                window._filter_group.addButton(chip)
                window._filter_chips[key] = chip
                filter_layout.addWidget(chip)
            filter_layout.addStretch(1)
            window.overview_layout.addWidget(window.filter_row)
            window.overview_message = QtWidgets.QLabel(
                labels["loading"], window.overview_content
            )
            window.overview_message.setObjectName("parseReviewOverviewMessage")
            window.overview_message.setWordWrap(True)
            window.overview_layout.addWidget(window.overview_message)
            window.overview_layout.addStretch(1)
            window.overview_scroll.setWidget(window.overview_content)

            window.detail_panel = QtWidgets.QWidget(window.workspace)
            window.detail_panel.setObjectName("parseReviewDetailPanel")
            detail_group = QtWidgets.QVBoxLayout(window.detail_panel)
            detail_group.setContentsMargins(18, 0, 18, 0)
            detail_group.setSpacing(10)

            window.compact_navigation = QtWidgets.QWidget(window.detail_panel)
            window.compact_navigation.setObjectName("parseReviewCompactNavigation")
            nav_layout = QtWidgets.QGridLayout(window.compact_navigation)
            nav_layout.setObjectName("parseReviewNavigationGrid")
            nav_layout.setContentsMargins(0, 0, 0, 0)
            nav_layout.setHorizontalSpacing(8)
            nav_layout.setVerticalSpacing(2)
            nav_layout.setColumnStretch(1, 1)
            window._compact_progress_row = -1
            from ..presentation.icons import icon
            window.back_button = QtWidgets.QPushButton(
                labels["back_to_list"], window.compact_navigation
            )
            window.back_button.setObjectName("parseReviewBack")
            from core.gui.shell.navigation import set_back_button_presentation
            set_back_button_presentation(
                window.back_button, QtCore, QtGui,
                label=labels["back_to_list"], text=labels["back_to_list"],
            )
            window.back_button.setToolTip(labels["back_to_list_tip"])
            window.back_button.clicked.connect(window._back_to_overview)
            nav_layout.addWidget(
                window.back_button, 0, 0, QtCore.Qt.AlignmentFlag.AlignLeft
            )
            window.compact_progress = QtWidgets.QLabel(
                "", window.compact_navigation
            )
            window.compact_progress.setObjectName("parseReviewProgress")
            window.compact_progress.setAlignment(
                QtCore.Qt.AlignmentFlag.AlignCenter
            )
            window.next_button = QtWidgets.QPushButton(
                labels["next_task"], window.compact_navigation
            )
            window.next_button.setObjectName("parseReviewNext")
            window.next_button.setAccessibleName(labels["next_task"])
            window.next_button.setToolTip(labels["next_task_tip"])
            window.next_button.setIcon(icon(QtCore, QtGui, "arrow-right"))
            window.next_button.clicked.connect(window._next_task)
            nav_layout.addWidget(
                window.next_button, 0, 2, QtCore.Qt.AlignmentFlag.AlignRight
            )
            detail_group.addWidget(window.compact_navigation)

            window.decision_banner = QtWidgets.QLabel(
                labels["action_required"], window.detail_panel
            )
            window.decision_banner.setObjectName("parseDecisionBanner")
            window.decision_banner.setWordWrap(True)
            window.decision_banner.hide()
            from ..presentation.icons import icon
            warning = QtWidgets.QLabel(window.decision_banner)
            warning.setPixmap(icon(QtCore, QtGui, "warning", "#c9770d", 22).pixmap(22, 22))
            warning.setGeometry(12, 12, 22, 22)
            warning.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            detail_group.addWidget(window.decision_banner)
            scroll = QtWidgets.QScrollArea(window.detail_panel)
            scroll.setObjectName("parseReviewDetailScroll")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(
                QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            window.detail = QtWidgets.QWidget(scroll)
            window.detail.setObjectName("parseReviewDetail")
            detail_policy = window.detail.sizePolicy()
            detail_policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Ignored)
            window.detail.setSizePolicy(detail_policy)
            window.detail.setMinimumWidth(0)
            window.detail_layout = QtWidgets.QVBoxLayout(window.detail)
            window.detail_layout.setContentsMargins(0, 12, 12, 12)
            window.detail_layout.setSpacing(14)
            scroll.setWidget(window.detail)
            window.task_tabs.addTab(labels["loading"])
            detail_group.addWidget(scroll, 1)
            from core.gui.shell.scroll import install_edge_scrollbar
            window._detail_edge_scrollbar = install_edge_scrollbar(
                window, [window.overview_scroll, scroll], QtCore, QtWidgets,
                compact_when=lambda: window.width() < 760,
            )
            footer = QtWidgets.QFrame(window)
            footer.setObjectName("parseDecisionFooter")
            footer_layout = QtWidgets.QHBoxLayout(footer)
            window._footer_layout = footer_layout
            footer_layout.setContentsMargins(18, 16, 18, 16)
            window.footer_prev_button = QtWidgets.QPushButton(
                labels["previous_task"], footer
            )
            window.footer_prev_button.setObjectName("parseReviewPrevious")
            window.footer_prev_button.setFlat(True)
            window.footer_prev_button.setAutoDefault(False)
            window.footer_prev_button.clicked.connect(window._previous_task)
            footer_layout.addWidget(window.footer_prev_button)
            window.status = QtWidgets.QLabel("", footer)
            window.status.setObjectName("parseReviewStatus")
            window.status.setWordWrap(True)
            # Hidden hints keep their space, so switching views never
            # resizes the footer (and the workspace) mid-transition.
            status_policy = window.status.sizePolicy()
            status_policy.setRetainSizeWhenHidden(True)
            window.status.setSizePolicy(status_policy)
            footer_layout.addWidget(window.status, 1)
            actions = QtWidgets.QHBoxLayout()
            window._footer_actions_layout = actions
            actions.addStretch()
            window.retry_button = QtWidgets.QPushButton(labels["refresh"], window)
            window.retry_button.clicked.connect(window._load)
            window.retry_button.hide()
            actions.addWidget(window.retry_button)
            window.resume_button = QtWidgets.QPushButton(labels["resume"], window)
            window.resume_button.setObjectName("parseReviewResume")
            window.resume_button.setEnabled(False)
            window.resume_button.clicked.connect(window._resume)
            window.close_button = QtWidgets.QPushButton(labels["close"], window)
            window.close_button.setToolTip(labels["close_tip"])
            from ..presentation.icons import icon
            window.resume_button.setIcon(icon(QtCore, QtGui, "play"))
            window.close_button.setIcon(icon(QtCore, QtGui, "close"))
            window.close_button.clicked.connect(window.hide)
            actions.addWidget(window.close_button)
            actions.addWidget(window.resume_button)
            footer_layout.addLayout(actions)
            window.footer_next_button = QtWidgets.QPushButton(
                labels["next_task"], footer
            )
            window.footer_next_button.setObjectName("parseReviewFooterNext")
            window.footer_next_button.setAutoDefault(False)
            window.footer_next_button.setToolTip(labels["next_task_tip"])
            window.footer_next_button.clicked.connect(window._next_open_task)
            footer_layout.addWidget(window.footer_next_button)
            root.addWidget(footer)
            window._clear_detail()
            window._install_navigation_shortcuts()
            window.task_tabs.currentChanged.connect(window._select_task)
            window._reflow_compact_layout()
            window._apply_workspace_mode()

    return BuildController
