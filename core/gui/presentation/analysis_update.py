# core/gui/presentation/analysis_update.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Analysis page refresh from the live window state."""
from __future__ import annotations

from .manuscript_drop import sync_manuscript_card
from .source_outcomes import OUTCOME_LABEL_KEYS, update_outcome_summary


def update_analysis(window, text):
    if not hasattr(window, "_atlas_startup"):
        return
    from pathlib import Path
    from PySide6 import QtCore, QtGui, QtWidgets
    from .icons import icon
    operational = bool(window._run_dir or window._process is not None)
    paper = str(getattr(window, "_paper_path", "") or "")
    sync_manuscript_card(window, text)
    latest = getattr(window, "_latest_run_row", None) or next(iter(getattr(window,"_history_rows",())), {})
    window._atlas_manuscript.setText(Path(paper).name if paper else str(latest.get("paper") or ""))
    window._atlas_manuscript.setToolTip(window._atlas_manuscript.text())
    window._atlas_manuscript.setVisible(operational)
    window._atlas_startup.setVisible(not operational)
    window._atlas_startup_scroll.setVisible(not operational)
    window._atlas_runtime.setVisible(operational)
    window._atlas_runtime_footer.setVisible(operational)
    window._atlas_sources.setVisible(operational)
    window._atlas_source_splitter.setVisible(operational)
    window._atlas_steps.setVisible(operational)
    guided = getattr(window, "_guided_window", None)
    if guided is not None and getattr(guided, "_atlas_embedded", False):
        # Guided Fetch lists the same sources: its page replaces this column.
        window._atlas_analysis_workspace.hide()
    complete = bool(window._current_report_path())
    pause_banner = getattr(window, "_atlas_parse_pause_banner", None)
    # Only the Parse pause keeps an in-page banner. A Fetch pause opens Guided
    # Fetch itself; the header action is the way back once it is closed.
    pause_active = bool(
        pause_banner is not None and operational and not complete
        and window._parse_pause_banner_active()
    )
    if pause_banner is not None:
        if pause_active:
            count = int(window._parse_review_pending)
            one = count == 1
            window._atlas_parse_pause_title.setText(
                text["parse_pause_title_one"] if one
                else text["parse_pause_title"].format(count=count)
            )
            window._atlas_parse_pause_subtitle.setText(text["parse_pause_subtitle"])
            window.parse_pause_review_button.setText(
                text["parse_pause_review_one"] if one
                else text["parse_pause_review"].format(count=count)
            )
            window._atlas_parse_pause_icon.setPixmap(icon(
                QtCore, QtGui, "warning",
                "#ffc457" if window._dark else "#9a6500", 22,
            ).pixmap(22, 22))
        pause_banner.setVisible(pause_active)
    window._atlas_progress_card.setVisible(not complete and not pause_active)
    update_outcome_summary(window, text)
    footer_layout = window._atlas_runtime_footer_layout
    top_actions = window._atlas_runtime_actions
    report_buttons = (window.export_run_report_button, window.open_run_report_button)
    if complete:
        # Completed run: like the other phases the actions live in the footer,
        # "New analysis" on the left, then Export and the primary Open report.
        if footer_layout.indexOf(window.new_analysis_button) != 0:
            top_actions.removeWidget(window.new_analysis_button)
            footer_layout.removeWidget(window.new_analysis_button)
            footer_layout.insertWidget(0, window.new_analysis_button)
        for button in report_buttons:
            if footer_layout.indexOf(button) < 0:
                top_actions.removeWidget(button)
                footer_layout.addWidget(button)
    else:
        for button in report_buttons:  # inserted export first, open lands before it
            if footer_layout.indexOf(button) >= 0:
                footer_layout.removeWidget(button)
                button.setMinimumHeight(42)
                button.setMaximumHeight(16777215)
                anchor = top_actions.indexOf(window.open_guided_fetch_button)
                top_actions.insertWidget(anchor + 1, button, 1)
        if footer_layout.indexOf(window.new_analysis_button) < 0 or (
            footer_layout.indexOf(window.new_analysis_button) == 0
        ):
            top_actions.removeWidget(window.new_analysis_button)
            footer_layout.removeWidget(window.new_analysis_button)
            parse_review_index = footer_layout.indexOf(window.open_parse_review_button)
            if parse_review_index < 0:
                parse_review_index = footer_layout.indexOf(window._atlas_runtime_resume)
            if parse_review_index < 0:
                parse_review_index = footer_layout.count()
            footer_layout.insertWidget(parse_review_index, window.new_analysis_button)
    if complete:
        window._atlas_runtime_footer_layout.removeWidget(window.open_parse_review_button)
        if window._atlas_runtime_actions.indexOf(window.open_parse_review_button) < 0:
            action_index = window._atlas_runtime_actions.indexOf(window.new_analysis_button)
            if action_index < 0:
                action_index = max(0, window._atlas_runtime_actions.count() - 1)
            window._atlas_runtime_actions.insertWidget(action_index, window.open_parse_review_button)
    else:
        window._atlas_runtime_actions.removeWidget(window.open_parse_review_button)
        if window._atlas_runtime_footer_layout.indexOf(window.open_parse_review_button) < 0:
            control_index = window._atlas_runtime_footer_layout.indexOf(window._atlas_runtime_resume)
            if control_index < 0:
                control_index = window._atlas_runtime_footer_layout.count()
            window._atlas_runtime_footer_layout.insertWidget(control_index, window.open_parse_review_button)
    phase = getattr(window, "_atlas_current_phase", "parse")
    show_results = complete or phase in {"verify", "gaps", "style", "web_research", "report"}
    fetching = not complete and phase == "fetch"
    window.source_table.setColumnHidden(6, show_results or fetching)
    window.source_table.setColumnHidden(7, not show_results)
    # Before Fetch there is no source text: hide the "Text" column and name
    # the last column after the Resolve state it shows.
    before_fetch = not complete and phase in {"parse", "resolve"}
    window.source_table.setColumnHidden(4, before_fetch)
    # During Fetch the "Text" column shows icon + state label: fit the
    # longest label instead of truncating it (126px is the end-of-run pill).
    # Column widths are frozen after the first layout, so the "Source" column
    # gives (and later takes back) the difference; a hidden column reports
    # width 0, hence the widening is tracked instead of measured.
    widened = getattr(window, "_atlas_fetch_text_width", None)
    wide_text = fetching or complete
    if wide_text:
        metrics = window.source_table.fontMetrics()
        labels = [text.get(key, "") for key in (
            "fulltext", "abstract", "no_text",
            "source_text_queued", "source_text_to_provide",
        )]
        required = max(126, max(metrics.horizontalAdvance(label) for label in labels) + 64)
        # Column 4 is visible here, so its width is real; it may also be the
        # stretched last section, which a later layout pass can narrow again.
        shortfall = required - window.source_table.columnWidth(4)
        if shortfall > 0:
            window.source_table.setColumnWidth(
                1, max(120, window.source_table.columnWidth(1) - shortfall)
            )
            window.source_table.setColumnWidth(4, required)
        window._atlas_fetch_text_width = required
    elif not wide_text and widened is not None:
        window.source_table.setColumnWidth(1, window.source_table.columnWidth(1) + widened - 126)
        window.source_table.setColumnWidth(4, 126)
        window._atlas_fetch_text_width = None
    # Completed run: the "Outcome" column shows icon + label; fit the longest
    # outcome label the same way (the Source column gives the difference back
    # when the run view is left).
    outcome_widened = getattr(window, "_atlas_outcome_width", None)
    if complete:
        metrics = window.source_table.fontMetrics()
        required = max(120, max(
            metrics.horizontalAdvance(text.get(key, "")) for key in OUTCOME_LABEL_KEYS
        ) + 64)
        shortfall = required - window.source_table.columnWidth(7)
        if shortfall > 0:
            window.source_table.setColumnWidth(
                1, max(120, window.source_table.columnWidth(1) - shortfall)
            )
            window.source_table.setColumnWidth(7, required)
        window._atlas_outcome_width = required
    elif outcome_widened is not None:
        window.source_table.setColumnWidth(
            1, window.source_table.columnWidth(1) + outcome_widened - 120
        )
        window.source_table.setColumnWidth(7, 120)
        window._atlas_outcome_width = None
    result_header = window.source_table.horizontalHeaderItem(7)
    if result_header is not None:
        result_text = text["outcome_column"] if complete else text["result"]
        if result_header.text() != result_text:
            result_header.setText(result_text)
    review_header = window.source_table.horizontalHeaderItem(6)
    if review_header is not None:
        header_text = (
            text["source_resolution_header"]
            if not complete and phase == "resolve"
            else text.get("atlas_source_review", "Review")
        )
        if review_header.text() != header_text:
            review_header.setText(header_text)
    window._atlas_title.setText(text.get("atlas_complete_title", "Verification complete") if complete else text.get("atlas_running_title", "Manuscript analysis") if operational else text["atlas_new_analysis"])
    current = {"parse":0,"resolve":1,"fetch":2,"verify":3,"gaps":3,"style":3,"web_research":3,"report":4}.get(phase,0)
    for index, label in enumerate(window._atlas_step_labels):
        label.setProperty("active", index == current or complete and index == 4)
        label.style().unpolish(label); label.style().polish(label)
        badge=window._atlas_step_badges[index]
        done=index < current or complete
        badge.setProperty("active", index == current)
        badge.setProperty("done", done)
        if done:
            badge.setPixmap(icon(QtCore,QtGui,"tick","#ffffff",20).pixmap(20,20))
        else:
            badge.setPixmap(QtGui.QPixmap())
            badge.setText(str(index+1))
        badge.style().unpolish(badge);badge.style().polish(badge)
    control = window._atlas_runtime_resume
    control.setProperty("stopping", window._process is not None)
    control.setObjectName("runtimeContinue")
    key = "stop" if window._process is not None else "resume"
    control_color = ("#ff9e99" if window._dark else "#d53030") if window._process is not None else ("#7ab4ff" if window._dark else "#175fe6")
    control.setIcon(icon(QtCore, QtGui, key, control_color, 22))
    control.setIconSize(QtCore.QSize(22, 22))
    window.resume_latest_button.setIcon(icon(
        QtCore, QtGui, "stop" if window._process is not None else "history", control_color, 20,
    ))
    control.style().unpolish(control)
    control.style().polish(control)
    window._atlas_runtime_resume.setText(window.resume_latest_button.text() if window._process is not None else text["resume"])
    footer_buttons = tuple(
        button for button in (
            window.new_analysis_button, window.open_parse_review_button, control,
            *report_buttons,
        )
        if window._atlas_runtime_footer_layout.indexOf(button) >= 0
    )
    for button in footer_buttons:
        button.setMinimumHeight(0)
        button.setMaximumHeight(16777215)
        button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Fixed)
    footer_height = max(44, *(button.sizeHint().height() for button in footer_buttons))
    for button in footer_buttons:
        button.setFixedHeight(footer_height)
    window._atlas_runtime_resume.setEnabled(window.resume_latest_button.isEnabled() if window._process is not None else bool(window._run_dir and not window._display_run_done and window._guided_window is None and not window._parse_review_host.is_kept and window._console_controller.active_process is None and not window._new_analysis_reset_pending))
    window._atlas_runtime_resume.setVisible(operational and not window._current_report_path())
    window.start_button.setEnabled(window.start_button.isEnabled() and bool(getattr(window, "_paper_path", "")))
    if operational and window._atlas_options_button.isChecked():
        window._atlas_options_button.setChecked(False)
    window._atlas_reflow_analysis()
