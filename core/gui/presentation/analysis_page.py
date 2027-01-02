# core/gui/presentation/analysis_page.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Atlante 'New analysis' page: startup card and page skeleton."""
from __future__ import annotations

from .analysis_options_drawer import install_options_drawer
from .analysis_runtime import build_runtime_panel
from .analysis_startup import build_startup_card


def install_analysis(window, tab, source_pane, QtCore, QtWidgets, text):
    from PySide6 import QtGui
    from .icons import icon

    legacy_card = window.paper_drop.parentWidget()
    reused_widgets = (
        window.paper_drop,
        *window.jury_model_buttons.values(),
        window.ai_summary_enabled,
        window.ai_summary_model,
        window.start_button,
        window.resume_latest_button,
        window.new_analysis_button,
        window.open_guided_fetch_button,
        window.open_parse_review_button,
        window.open_run_report_button,
        window.export_run_report_button,
        window.ai_summary_notice,
        window.ai_summary_retry_button,
        window.phase_progress,
        window.current_activity,
        window.cooldown_status,
    )
    legacy_layouts = [
        legacy_card.layout(),
        *legacy_card.findChildren(QtWidgets.QLayout),
    ]
    for widget in reused_widgets:
        for layout in legacy_layouts:
            if layout is not None and layout.indexOf(widget) >= 0:
                layout.removeWidget(widget)
                break

    def tr(key, fallback):
        return text.get(key, fallback)

    def glyph(button, key, size=22):
        button.setProperty("atlasIcon", key)
        button.setProperty("atlasIconSize", size)
        button.setIcon(icon(QtCore, QtGui, key, size=size))
        button.setIconSize(QtCore.QSize(size, size))

    old_layout = tab.layout()
    while old_layout.count():
        item = old_layout.takeAt(0)
        if item.widget():
            item.widget().hide()
    old_splitter = source_pane.parentWidget()
    source_pane.setParent(tab)
    if old_splitter:
        old_splitter.hide()
    workspace = QtWidgets.QWidget(tab)
    workspace.setObjectName("analysisWorkspace")
    page = QtWidgets.QVBoxLayout(workspace)
    page.setContentsMargins(30, 0, 0, 0)
    old_layout.addWidget(workspace)
    window._atlas_analysis_workspace = workspace
    body = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal, workspace)
    body.setObjectName("analysisOptionsSplit")
    body.setChildrenCollapsible(False)
    body.setHandleWidth(8)
    page.addWidget(body, 1)
    analysis_panel = QtWidgets.QWidget(body)
    analysis_panel.setMinimumWidth(0)
    analysis_panel.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                                 QtWidgets.QSizePolicy.Policy.Expanding)
    analysis_panel_layout = QtWidgets.QVBoxLayout(analysis_panel)
    analysis_panel_layout.setContentsMargins(0, 0, 30, 0)
    analysis_panel_layout.setSpacing(0)
    analysis_scroll = QtWidgets.QScrollArea(analysis_panel)
    analysis_scroll.setObjectName("analysisPageScroll")
    analysis_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    analysis_scroll.setWidgetResizable(True)
    analysis_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    class PageContent(QtWidgets.QWidget):
        # The wrapped title makes the page layout height-for-width, so the
        # resizable scroll area would size the page to its preferred height
        # (every table and detail size hint) and scroll the whole page. Report
        # the minimum instead: the page fills the viewport and only grows, and
        # scrolls, once its controls no longer fit. Compact pages (the edge
        # scrollbar's width < 640 or height < 480) keep scrolling as a whole.
        def heightForWidth(self, width):
            layout = self.layout()
            if (layout is None or not layout.hasHeightForWidth()
                    or tab.width() < 640 or tab.height() < 480):
                return super().heightForWidth(width)
            return layout.minimumHeightForWidth(width)

    content = PageContent(analysis_scroll)
    main = QtWidgets.QVBoxLayout(content)
    main.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinAndMaxSize)
    main.setContentsMargins(0, 26, 0, 0)
    main.setSpacing(8)
    content.setMinimumWidth(0)
    content.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Expanding)
    analysis_scroll.setWidget(content)
    analysis_panel_layout.addWidget(analysis_scroll, 1)
    body.addWidget(analysis_panel)
    window._atlas_analysis_scroll = analysis_scroll
    body.setStretchFactor(0, 1)
    title = QtWidgets.QLabel(text["atlas_new_analysis"], content)
    title.setObjectName("pageTitle")
    title.setWordWrap(True)
    heading_row = QtWidgets.QHBoxLayout()
    title_column = QtWidgets.QWidget(content)
    title_column_layout = QtWidgets.QVBoxLayout(title_column)
    title_column_layout.setContentsMargins(0, 0, 0, 0)
    title_column_layout.setSpacing(4)
    title_column_layout.addWidget(title)
    heading_row.addWidget(title_column, 1)
    main.addLayout(heading_row)
    window._atlas_title = title
    window._atlas_heading_row = heading_row
    card = build_startup_card(window, content, QtCore, QtGui, QtWidgets, text, tr, glyph)
    startup, startup_scroll, options_button, reflow_startup = (
        card.startup, card.scroll, card.options_button, card.reflow,
    )
    main.addWidget(startup_scroll, 1)
    runtime = build_runtime_panel(window, source_pane, QtCore, QtWidgets, text, analysis_panel, analysis_panel_layout, analysis_scroll, content, glyph, heading_row, main, page, startup_scroll, title_column, title_column_layout, tr, workspace)
    install_options_drawer(window, tab, source_pane, QtCore, QtWidgets, text, analysis_scroll, body, glyph, options_button, reflow_startup, runtime, startup, startup_scroll, tr, workspace)
