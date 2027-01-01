# core/gui/presentation/analysis_runtime.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Atlante 'New analysis' page: runtime progress card, source table and detail pane."""
from __future__ import annotations

from .source_columns import fit_source_columns, install_source_column_fit
from .source_outcomes import install_source_badges, make_outcome_distribution_bar
from .source_overlay import DetailHeader, install_source_detail_overlay


def _phase_rail(window, runtime, QtCore, QtWidgets, tr):
    """The five phases of a run, side by side in the page heading."""
    window._atlas_steps = QtWidgets.QFrame(runtime)
    window._atlas_steps.setObjectName("phaseRail")
    rail = QtWidgets.QHBoxLayout(window._atlas_steps)
    rail.setContentsMargins(0, 0, 0, 0)
    rail.setSpacing(6)
    window._atlas_step_labels = []
    for index, label in enumerate((tr("atlas_step_parse", "Analysis"), tr("atlas_step_resolve", "Identity"), tr("atlas_step_fetch", "Retrieval"), tr("atlas_step_verify", "Verification"), "Report")):
        badge = QtWidgets.QLabel(str(index+1),window._atlas_steps)
        badge.setObjectName("phaseBadge")
        badge.setFixedSize(32,32)
        badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        badge.setToolTip(label)
        badge.setAccessibleName(label)
        name = QtWidgets.QLabel(label,window._atlas_steps)
        name.setObjectName("phaseStep")
        name.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        rail.addWidget(badge)
        rail.addWidget(name)
        if index < 4:
            connector = QtWidgets.QFrame(window._atlas_steps)
            connector.setFrameShape(QtWidgets.QFrame.Shape.HLine)
            connector.setObjectName("phaseConnector")
            connector.setMinimumWidth(16)
            connector.setMaximumWidth(32)
            rail.addWidget(connector, 1)
        window._atlas_step_labels.append(name)
        if not hasattr(window,"_atlas_step_badges"):
            window._atlas_step_badges=[]
        window._atlas_step_badges.append(badge)
    return window._atlas_steps


def _pause_banner(window, runtime, QtCore, QtWidgets, text):
    """The notice of a run waiting for its reference review."""
    pause_banner = QtWidgets.QFrame(runtime)
    pause_banner.setObjectName("parsePauseBanner")
    pause_row = QtWidgets.QHBoxLayout(pause_banner)
    pause_row.setContentsMargins(16, 12, 16, 12)
    pause_row.setSpacing(14)
    pause_icon = QtWidgets.QLabel(pause_banner)
    pause_icon.setObjectName("parsePauseIcon")
    pause_icon.setFixedSize(22, 22)
    pause_row.addWidget(pause_icon, 0, QtCore.Qt.AlignmentFlag.AlignTop)
    pause_copy = QtWidgets.QVBoxLayout()
    pause_copy.setSpacing(2)
    pause_title = QtWidgets.QLabel(pause_banner)
    pause_title.setObjectName("parsePauseTitle")
    pause_title.setWordWrap(True)
    pause_subtitle = QtWidgets.QLabel(text["parse_pause_subtitle"], pause_banner)
    pause_subtitle.setObjectName("pageSubtitle")
    pause_subtitle.setWordWrap(True)
    pause_copy.addWidget(pause_title)
    pause_copy.addWidget(pause_subtitle)
    pause_row.addLayout(pause_copy, 1)
    pause_button = QtWidgets.QPushButton(pause_banner)
    pause_button.setObjectName("parsePauseReviewButton")

    def pause_action():
        if window._run_dir:
            window._open_parse_review(window._run_dir)

    pause_button.clicked.connect(pause_action)
    pause_row.addWidget(pause_button, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
    pause_banner.hide()
    window._atlas_parse_pause_banner = pause_banner
    window._atlas_parse_pause_icon = pause_icon
    window._atlas_parse_pause_title = pause_title
    window._atlas_parse_pause_subtitle = pause_subtitle
    window.parse_pause_review_button = pause_button
    return pause_banner


def _outcome_summary(window, runtime, QtCore, QtGui, QtWidgets):
    """The bar and legend that count the outcomes of a finished run."""
    outcome_summary = QtWidgets.QFrame(runtime)
    outcome_summary.setObjectName("outcomeSummary")
    outcome_layout = QtWidgets.QVBoxLayout(outcome_summary)
    outcome_layout.setContentsMargins(0, 0, 0, 0)
    outcome_layout.setSpacing(8)
    window._atlas_outcome_bar = make_outcome_distribution_bar(
        QtCore, QtGui, QtWidgets, outcome_summary,
    )
    window._atlas_outcome_bar.setObjectName("outcomeDistributionBar")
    window._atlas_outcome_legend = QtWidgets.QLabel(outcome_summary)
    window._atlas_outcome_legend.setObjectName("outcomeLegend")
    window._atlas_outcome_legend.setTextFormat(QtCore.Qt.TextFormat.RichText)
    window._atlas_outcome_legend.setWordWrap(True)
    window._atlas_outcome_legend.setMinimumWidth(0)
    window._atlas_outcome_legend.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
    )
    outcome_layout.addWidget(window._atlas_outcome_bar)
    outcome_layout.addWidget(window._atlas_outcome_legend)
    outcome_summary.hide()
    window._atlas_outcome_summary = outcome_summary
    return outcome_summary


def _detail_header(window, details, QtCore, QtGui, QtWidgets, text, tr):
    """Back, title, Split and Next above the source detail."""
    from .icons import icon
    detail_header = QtWidgets.QWidget(details)
    detail_header.setObjectName("sourceDetailHeader")
    detail_header_layout = QtWidgets.QHBoxLayout(detail_header)
    detail_header_layout.setContentsMargins(0, 0, 0, 0)
    detail_header_layout.setSpacing(8)
    detail_back = QtWidgets.QToolButton(detail_header)
    detail_back.setObjectName("sourceDetailBack")
    detail_back.setAccessibleName(text.get("back", "Back"))
    detail_back.setToolTip(detail_back.accessibleName())
    detail_back.setIcon(icon(QtCore, QtGui, "arrow-left", size=20))
    detail_back.setIconSize(QtCore.QSize(20, 20))
    detail_back.setFixedSize(44, 44)
    detail_back.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
    detail_back.hide()
    detail_header_layout.addWidget(detail_back, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
    detail_title = QtWidgets.QLabel(tr("atlas_source_detail", "Source details"), details)
    detail_title.setObjectName("sectionTitle")
    detail_header_layout.addWidget(detail_title, 1)
    detail_header_layout.addStretch(1)
    # Compact overlay: the open summary's Split action joins this row
    # (back | Split | Next) instead of keeping a row of its own. It shares the
    # summary button's object name for its stylesheet rule.
    detail_split = QtWidgets.QPushButton(detail_header)
    detail_split.setObjectName("splitSourceDetailButton")
    detail_split.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    detail_split.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
    detail_split.hide()
    detail_header_layout.addWidget(detail_split)

    def split_open_source():
        current = getattr(window, "_detail_dialog", None)
        split = None if current is None else current[0].findChild(
            QtWidgets.QPushButton, "splitSourceDetailButton",
        )
        if split is not None:
            split.click()

    detail_split.clicked.connect(split_open_source)
    detail_next = QtWidgets.QToolButton(detail_header)
    detail_next.setObjectName("sourceDetailNext")
    detail_next_label = text.get("source_detail_next", "Next source")
    detail_next.setAccessibleName(detail_next_label)
    detail_next.setToolTip(detail_next_label)
    detail_next.setIcon(icon(QtCore, QtGui, "arrow-right", size=20))
    detail_next.setIconSize(QtCore.QSize(20, 20))
    detail_next.setText(text.get("guided_fetch_next_unresolved", "Next"))
    detail_next.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    detail_next.setMinimumHeight(44)
    detail_next.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
    detail_next.hide()
    detail_header_layout.addWidget(detail_next)
    detail_back.clicked.connect(window._source_detail_back)
    detail_next.clicked.connect(window._show_next_source_detail)
    window._atlas_source_detail_back_button = detail_back
    window._atlas_source_detail_next_button = detail_next
    return detail_header, DetailHeader(
        layout=detail_header_layout, back=detail_back, title=detail_title,
        split=detail_split, next=detail_next,
    )


def _empty_detail(details, QtCore, QtGui, QtWidgets, tr):
    """What the detail pane shows until a source is chosen."""
    from .icons import icon
    empty = QtWidgets.QWidget(details)
    empty_layout = QtWidgets.QVBoxLayout(empty)
    empty_layout.addStretch()
    empty_icon = QtWidgets.QLabel(empty)
    empty_icon.setPixmap(icon(QtCore, QtGui, "analysis", size=68).pixmap(68,68))
    empty_layout.addWidget(empty_icon, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
    empty_text = QtWidgets.QLabel(tr("atlas_source_detail_empty", "Select a source to see its details."), empty)
    empty_text.setObjectName("fieldCaption")
    empty_text.setWordWrap(True)
    empty_text.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    empty_layout.addWidget(empty_text)
    empty_note = QtWidgets.QLabel(tr("atlas_source_detail_lazy", "The preview loads when you request it."), empty)
    empty_note.setObjectName("mutedText")
    empty_note.setWordWrap(True)
    empty_note.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    empty_layout.addWidget(empty_note)
    empty_layout.addStretch()
    return empty


def _configure_source_table(window, QtCore, QtGui, QtWidgets, text, tr):
    """Columns, badges and rows of the source inventory."""
    # Secondary metadata stays in the lazy detail; the inventory is readable.
    for column in (2,3,5,8):
        window.source_table.setColumnHidden(column,True)
    header = window.source_table.horizontalHeader()
    header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
    header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Fixed)
    window.source_table.setColumnWidth(0, 42)
    number_header = window.source_table.horizontalHeaderItem(0)
    # Empty header, still clickable for sorting; keep an accessible name.
    number_header.setText("")
    number_header.setToolTip(text["source_number"])
    number_header.setData(QtCore.Qt.ItemDataRole.AccessibleTextRole, text["source_number"])
    window.source_table.horizontalHeaderItem(6).setText(tr("atlas_source_review", "Review"))
    for column, width in ((4,126),(6,126),(7,120)):
        header.setSectionResizeMode(column,QtWidgets.QHeaderView.ResizeMode.Fixed)
        window.source_table.setColumnWidth(column,width)
    from core.gui.shell.resize import install_table_resize
    install_table_resize(
        window.source_table, QtCore, QtWidgets, stretch_last_section=True
    )
    install_source_badges(window,QtCore,QtGui,QtWidgets,text)
    install_source_column_fit(window, QtCore)
    window.source_table.verticalHeader().setDefaultSectionSize(64)
    window.source_table.setWordWrap(False)
    window.source_table.setTextElideMode(QtCore.Qt.TextElideMode.ElideRight)
    window.source_table.setShowGrid(False)


def _stack_crowded_rows(rows, QtWidgets):
    """Stack the controls of each row that is wider than its space."""
    for row, available in rows:
        if row is None:
            continue
        controls = [row.itemAt(index).widget() for index in range(row.count())
                    if row.itemAt(index).widget() is not None
                    and not row.itemAt(index).widget().isHidden()]
        required = sum(control.sizeHint().width() for control in controls)
        required += row.spacing() * max(0, len(controls) - 1)
        row.setDirection(QtWidgets.QBoxLayout.Direction.TopToBottom
                         if required > available else QtWidgets.QBoxLayout.Direction.LeftToRight)


def build_runtime_panel(window, source_pane, QtCore, QtWidgets, text, analysis_panel, analysis_panel_layout, analysis_scroll, content, glyph, heading_row, main, page, startup_scroll, title_column, title_column_layout, tr, workspace):
    from PySide6 import QtGui
    from .icons import icon
    runtime = QtWidgets.QFrame(content)
    runtime.setObjectName("runtimeCard")
    status = QtWidgets.QVBoxLayout(runtime)
    status.setContentsMargins(0, 0, 0, 0)
    status.setSpacing(12)
    window._atlas_manuscript = QtWidgets.QLabel(title_column)
    window._atlas_manuscript.setObjectName("pageSubtitle")
    window._atlas_manuscript.setWordWrap(True)
    window._atlas_manuscript.setMinimumWidth(0)
    window._atlas_manuscript.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
    )
    window._atlas_manuscript.hide()
    title_column_layout.addWidget(window._atlas_manuscript)
    phase_rail = _phase_rail(window, runtime, QtCore, QtWidgets, tr)
    heading_row.addWidget(phase_rail, 2)
    progress_card = QtWidgets.QFrame(runtime)
    progress_card.setObjectName("analysisProgressCard")
    progress_card.setMinimumHeight(max(56, int(getattr(window, "_font_size", 16) * 2.5)))
    progress_row = QtWidgets.QHBoxLayout(progress_card)
    # Flush with the title, search box and table edges (no inner inset).
    progress_row.setContentsMargins(0, 0, 0, 0)
    progress_row.setSpacing(14)
    window.phase_label.hide()
    window.phase_units_label = QtWidgets.QLabel(progress_card)
    window.phase_units_label.setObjectName("phaseUnitsLabel")
    window.phase_units_label.hide()
    # Never widen the sources column: the label may clip, the detail pane stays.
    window.phase_units_label.setMinimumWidth(1)
    progress_row.addWidget(window.phase_units_label, 0)
    progress_row.addWidget(window.current_activity, 2)
    progress_row.addWidget(window.phase_progress, 3)
    progress_row.addWidget(window.phase_progress_percent, 0)
    status.addWidget(_pause_banner(window, runtime, QtCore, QtWidgets, text))
    status.addWidget(progress_card)
    window._atlas_progress_card = progress_card
    # Completed run: the outcome distribution replaces the global progress bar.
    status.addWidget(_outcome_summary(window, runtime, QtCore, QtGui, QtWidgets))
    status.addWidget(window.cooldown_status)
    status.addWidget(window.ai_summary_notice)
    status.addWidget(
        window.ai_summary_retry_button, 0,
        QtCore.Qt.AlignmentFlag.AlignLeft,
    )
    actions = QtWidgets.QHBoxLayout()
    actions.setContentsMargins(0, 0, 0, 0)
    actions.setSpacing(10)
    for widget, key in ((window.open_guided_fetch_button,"browser"),
                        (window.open_run_report_button,"external"), (window.export_run_report_button,"download"),
                        (window.new_analysis_button,"analysis")):
        glyph(widget, key)
        widget.setMinimumHeight(42)
        widget.setMaximumWidth(16777215)
        actions.addWidget(widget)
    actions.addStretch()
    window._atlas_runtime_resume = QtWidgets.QPushButton(text["resume_latest"], runtime)
    def resume_current():
        if window._process is not None:
            window._resume_latest_or_stop()
        elif window._run_dir:
            window._resume_run_row({"run_dir": window._run_dir,
                                    "phase": "parse" if window._parse_review_available else getattr(window,"_atlas_current_phase", ""),
                                    "run_status": "paused"})
    window._atlas_runtime_resume.clicked.connect(resume_current)
    window._atlas_runtime_actions = actions
    status.addLayout(actions)
    for button in (window.open_run_report_button, window.export_run_report_button):
        actions.setStretch(actions.indexOf(button), 1)
    source_pane.setObjectName("analysisSourceCard")
    source_layout = source_pane.layout()
    if source_layout is not None:
        # Reserve the window footer's height so the last row or the load-more
        # strip never sits underneath the bottom bar.
        window._atlas_source_footer_reserve = 44
        source_layout.setContentsMargins(0, 0, 0, window._atlas_source_footer_reserve)
        source_layout.setSpacing(12)
        source_layout.insertWidget(0, runtime)
    window.source_stack.setObjectName("analysisSourceStack")
    window.source_stack.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    source_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal, content)
    source_splitter.setObjectName("atlasSourceSplit")
    source_splitter.setChildrenCollapsible(False)
    source_splitter.addWidget(source_pane)
    details = QtWidgets.QFrame(source_splitter)
    details.setObjectName("sourceDetailPane")
    details.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
    details_layout = QtWidgets.QVBoxLayout(details)
    details_layout.setContentsMargins(24, 0, 0, 0)
    detail_header, detail_controls = _detail_header(
        window, details, QtCore, QtGui, QtWidgets, text, tr,
    )
    details_layout.addWidget(detail_header)
    window._atlas_detail_stack = QtWidgets.QStackedWidget(details)
    window._atlas_detail_stack.addWidget(
        _empty_detail(details, QtCore, QtGui, QtWidgets, tr)
    )
    details_layout.addWidget(window._atlas_detail_stack,1)
    source_splitter.addWidget(details)
    source_splitter.setStretchFactor(0, 55)
    source_splitter.setStretchFactor(1, 45)
    source_splitter.setSizes([670,550])
    main.addWidget(source_splitter, 1)
    window._atlas_source_splitter = source_splitter
    window._atlas_detail_host = details
    # Esc closes the open source detail like its X (Guided fetch parity).
    close_detail_shortcut = QtGui.QShortcut(
        QtGui.QKeySequence(QtCore.Qt.Key.Key_Escape), source_splitter,
    )
    close_detail_shortcut.setContext(
        QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut
    )

    def close_source_detail_on_escape():
        detail = window._detail_dialog
        close = None if detail is None else detail[0].findChild(
            QtWidgets.QToolButton, "sourceDetailClose",
        )
        if close is not None and close.isVisible():
            close.click()

    close_detail_shortcut.activated.connect(close_source_detail_on_escape)
    overlay = install_source_detail_overlay(
        window, viewport=analysis_scroll.viewport(), splitter=source_splitter,
        pane=details, header=detail_controls, text=text,
        QtCore=QtCore, QtGui=QtGui, QtWidgets=QtWidgets,
    )
    _configure_source_table(window, QtCore, QtGui, QtWidgets, text, tr)
    if window._background_loading:
        window.source_table.cellClicked.connect(window._show_source_details)
    window.source_search.addAction(icon(QtCore, QtGui, "search"), QtWidgets.QLineEdit.ActionPosition.LeadingPosition)

    runtime_footer = QtWidgets.QWidget(analysis_panel)
    runtime_footer.setObjectName("analysisFooter")
    footer_layout = QtWidgets.QHBoxLayout(runtime_footer)
    footer_layout.setContentsMargins(0, 8, 0, 8)
    footer_layout.addStretch(1)
    glyph(window.open_parse_review_button, "file")
    footer_layout.addWidget(window.open_parse_review_button)
    window._atlas_runtime_resume.setObjectName("runtimeContinue")
    window._atlas_runtime_resume.setMinimumHeight(40)
    footer_layout.addWidget(window._atlas_runtime_resume)
    window._atlas_runtime_footer_layout = footer_layout
    analysis_panel_layout.addWidget(runtime_footer)
    window._atlas_runtime_footer = runtime_footer

    def fit_page_height():
        # Startup already owns a scrollable form. Let that viewport absorb
        # height changes instead of also scrolling its outer page.
        if not startup_scroll.isHidden():
            main.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetNoConstraint)
            # The previous MinAndMax constraint left its width floor on the
            # page; the form must shrink to the viewport, not overflow it.
            content.setMinimumWidth(0)
            content.setFixedHeight(analysis_scroll.viewport().height())
        elif main.sizeConstraint() != QtWidgets.QLayout.SizeConstraint.SetMinAndMaxSize:
            content.setMinimumHeight(0)
            content.setMaximumHeight(16777215)
            main.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinAndMaxSize)
            main.invalidate()
            main.activate()

    def set_page_margins():
        compact_page = workspace.width() < 700
        options_drawer = getattr(window, "_atlas_options_drawer", None)
        options_overlay = bool(getattr(window, "_atlas_options_overlay", False))
        docked_drawer_visible = bool(
            options_drawer is not None
            and options_drawer.isVisible()
            and not options_overlay
        )
        page.setContentsMargins(8 if compact_page else 30, 0, 0, 0)
        # The start form keeps part of the page's right inset inside its scrolled
        # card, so its controls never touch the vertical scrollbar (compact pages
        # float it over the window edge); a docked drawer shares its edge.
        inset = 8 if compact_page else 30
        form_gap = 24 if docked_drawer_visible else (20 if compact_page else 12)
        startup_page = not startup_scroll.isHidden()
        panel_right = 0 if docked_drawer_visible else inset
        if startup_page and not docked_drawer_visible:
            panel_right = max(0, inset - form_gap)
        analysis_panel_layout.setContentsMargins(0, 0, panel_right, 0)
        main.setContentsMargins(0, 8 if compact_page else 26, 0, 0)
        startup = getattr(window, "_atlas_startup", None)
        if startup is not None:
            margins = startup.layout().contentsMargins()
            if margins.right() != form_gap:
                startup.layout().setContentsMargins(
                    margins.left(), margins.top(), form_gap, margins.bottom())
                # The select widths depend on this margin; refit them to it.
                window._atlas_reflow_startup()

    def reflow_analysis():
        width = analysis_scroll.viewport().width()
        fit_page_height()
        set_page_margins()
        overlay.set_compact(width < 700)
        if source_splitter.orientation() != QtCore.Qt.Orientation.Horizontal:
            source_splitter.setOrientation(QtCore.Qt.Orientation.Horizontal)
        rows = ((heading_row, width),
                (actions, min(width, source_pane.width())),
                (footer_layout, width),
                (getattr(window, "_atlas_source_toolbar", None), min(width, source_pane.width())))
        _stack_crowded_rows(rows, QtWidgets)
        fit_source_columns(window)

    window._atlas_reflow_analysis = reflow_analysis
    return runtime
