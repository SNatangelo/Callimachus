"""Run snapshot progress and run controls for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import math
import sqlite3
import time
from collections.abc import Mapping
from functools import lru_cache
from importlib import import_module
from typing import Any


@lru_cache(maxsize=None)
def _runprogresscontroller_class(QtCore, QtWidgets):
    class RunProgressController:
        def __init__(self, window, *, QtGui, snapshot_loader, text):
            self.window = window
            self.QtGui = QtGui
            self.snapshot_loader = snapshot_loader
            self.text = text

        def _apply_snapshot(self, snapshot: Mapping[str, Any]):
            window = self.window
            text = self.text
            window._snapshot_report_run = window._run_dir
            path = snapshot.get("report_html_path")
            window._snapshot_report_path = path if snapshot.get("report_html_present") and isinstance(path, str) and path else None
            correction_pending = bool(snapshot.get("source_correction_pending"))
            correction_unresolved = int(snapshot.get("source_correction_unresolved") or 0)
            window.source_correction_status.setVisible(correction_pending or bool(correction_unresolved))
            if correction_pending:
                window.source_correction_status.setText(
                    text["source_correction_updating"] if snapshot.get("run_status") == "active"
                    else text["source_correction_incomplete"]
                )
            elif correction_unresolved:
                window.source_correction_status.setText(text["source_correction_unresolved"].format(count=correction_unresolved))
            window._display_run_done = bool(
                snapshot.get("phase") == "done" and snapshot.get("run_status") == "completed"
            )
            window._display_references_only = snapshot.get("references_only") if isinstance(
                snapshot.get("references_only"), bool
            ) else None
            window._guided_fetch_available = bool(
                snapshot.get("phase") == "fetch"
                and (
                    snapshot.get("fetch_paused")
                    or (snapshot.get("paused") and snapshot.get("action_required"))
                )
            )
            pause_view_before = (
                window._parse_pause_banner_active(), window._parse_review_ref_ids,
            )
            window._parse_review_pending = int(snapshot.get("parse_review_pending") or 0)
            window._fetch_pending_ref_ids = frozenset(
                str(ref_id) for ref_id in snapshot.get("fetch_pending_ref_ids") or ()
            )
            window._fetch_pending_count = len(window._fetch_pending_ref_ids)
            self._auto_open_guided_fetch()
            window._parse_review_ref_ids = frozenset(
                str(ref_id) for ref_id in snapshot.get("parse_review_ref_ids") or ()
            )
            window._parse_review_available = bool(
                snapshot.get("phase") == "parse"
                and (
                    snapshot.get("paused")
                    or snapshot.get("run_status") == "paused"
                )
            )
            if (
                pause_view_before
                != (window._parse_pause_banner_active(), window._parse_review_ref_ids)
                and window._source_rows
            ):
                window._render_sources()
            phase = snapshot.get("phase")
            window._atlas_current_phase = phase
            counts = snapshot.get("progress_counts")
            claim_signature = (
                phase, snapshot.get("run_status"), snapshot.get("phase_progress"),
                snapshot.get("verification_activity_revision"),
                snapshot.get("source_correction_pending"),
                snapshot.get("source_correction_unresolved"),
                tuple(counts.get(key) for key in (
                    "verify_total", "verify_completed",
                )) if isinstance(counts, Mapping) else (),
            )
            previous_claim_signature = getattr(
                window, "_last_claim_snapshot_signature", None,
            )
            window._last_claim_snapshot_signature = claim_signature
            if (
                window._run_dir
                and window.analysis_results_pages.currentIndex() == 1
            ):
                if window._claim_results_loaded_run != window._run_dir:
                    window._request_claim_results()
                elif (
                    window._claim_results_signature != claim_signature
                    and previous_claim_signature != claim_signature
                ):
                    window._request_claim_results(force=True)
            if isinstance(phase, str) and phase:
                phase_text = {
                    "parse": text["phase_parse"],
                    "resolve": text["phase_resolve"],
                    "fetch": text["phase_fetch"],
                    "gaps": text["phase_verify"],
                    "style": text["phase_verify"],
                    "verify": text["phase_verify"],
                    "web_research": text["phase_web_research"],
                    "report": text["phase_report"],
                }.get(phase, phase.replace("_", " ").title())
                window.phase_label.setText(phase_text)
            progress = snapshot.get("phase_progress")
            if not isinstance(progress, int) or isinstance(progress, bool):
                progress = None
                counts = snapshot.get("progress_counts")
                unit_keys = {
                    "resolve": ("resolve_completed", "sources_total"),
                    "fetch": ("fetch_completed", "sources_total"),
                    "gaps": ("verify_completed", "verify_total"),
                    "style": ("verify_completed", "verify_total"),
                    "verify": ("verify_completed", "verify_total"),
                    "web_research": ("verify_completed", "verify_total"),
                }.get(phase)
                if phase == "done" and snapshot.get("run_status") == "completed":
                    progress = 100
                elif isinstance(counts, Mapping) and unit_keys is not None:
                    completed = counts.get(unit_keys[0])
                    total = counts.get(unit_keys[1])
                    if (
                        isinstance(completed, int)
                        and not isinstance(completed, bool)
                        and isinstance(total, int)
                        and not isinstance(total, bool)
                        and total > 0
                    ):
                        progress = round(max(0, min(total, completed)) * 100 / total)

            if progress is not None:
                window._last_phase_progress = max(0, min(100, progress))
                window.phase_progress.setRange(0, 100)
                window.phase_progress.setValue(window._last_phase_progress)
                window.phase_progress_percent.setText(f"{window._last_phase_progress}%")
                counts = snapshot.get("progress_counts")
                unit_keys = {
                    "resolve": ("resolve_completed", "sources_total"),
                    "fetch": ("fetch_completed", "sources_total"),
                    "gaps": ("verify_completed", "verify_total"),
                    "style": ("verify_completed", "verify_total"),
                    "verify": ("verify_completed", "verify_total"),
                    "web_research": ("verify_completed", "verify_total"),
                }.get(phase)
                if isinstance(counts, Mapping) and unit_keys is not None:
                    completed = counts.get(unit_keys[0])
                    total = counts.get(unit_keys[1])
                    if (
                        isinstance(completed, int)
                        and not isinstance(completed, bool)
                        and isinstance(total, int)
                        and not isinstance(total, bool)
                        and total > 0
                    ):
                        window.phase_progress.setFormat(
                            text["phase_progress"] if phase in {"resolve", "fetch"}
                            else text["phase_progress_units"].format(
                                phase=phase_text,
                                completed=max(0, min(total, completed)),
                                total=total,
                                percent="%p%",
                            )
                        )
                    else:
                        window.phase_progress.setFormat(text["phase_progress"])
                else:
                    window.phase_progress.setFormat(text["phase_progress"])
            else:
                window.phase_progress.setRange(0, 0)
                window.phase_progress.setFormat(text["phase_progress"])
                window.phase_progress_percent.setText("—")
            units_label = getattr(window, "phase_units_label", None)
            if units_label is not None:
                units_text = ""
                if phase in {"parse", "resolve"}:
                    units_text = (
                        text["phase_parse"] if phase == "parse"
                        else text["phase_resolve_name"]
                    )
                    counts = snapshot.get("progress_counts")
                    if phase == "resolve" and isinstance(counts, Mapping):
                        completed = counts.get("resolve_completed")
                        total = counts.get("sources_total")
                        if (
                            isinstance(completed, int) and not isinstance(completed, bool)
                            and isinstance(total, int) and not isinstance(total, bool)
                            and total > 0
                        ):
                            units_text = text["phase_resolve_progress"].format(
                                completed=max(0, min(total, completed)), total=total,
                            )
                elif phase == "fetch":
                    counts = snapshot.get("progress_counts")
                    if isinstance(counts, Mapping):
                        completed = counts.get("fetch_completed")
                        total = counts.get("sources_total")
                        if (
                            isinstance(completed, int) and not isinstance(completed, bool)
                            and isinstance(total, int) and not isinstance(total, bool)
                            and total > 0
                        ):
                            units_text = text["phase_fetch_progress"].format(
                                completed=max(0, min(total, completed)), total=total,
                            )
                units_label.setText(units_text)
                units_label.setVisible(bool(units_text))
            if phase == "done" and snapshot.get("references_only"):
                window.phase_label.setText(text["phase_references_only_done"])
                window.phase_progress.setFormat(text["progress_references_only_done"])
            refs = snapshot.get("references") or snapshot.get("source_inventory") or []
            if window._source_page_mode:
                window._update_run_controls()
                return snapshot
            source_rows = [row for row in refs if isinstance(row, Mapping)]
            rows_changed = source_rows != window._source_rows
            if source_rows:
                window._source_rows = source_rows
                if window._pending_child_source_dir == window._run_dir:
                    window._pending_child_source_dir = None
            elif window._pending_child_source_dir != window._run_dir or phase in {"done", "failed"}:
                window._source_rows = []
                window._source_visible_count = 0
                window._pending_child_source_dir = None
            if (not window._background_loading or window._page_index == 0) and rows_changed:
                window._render_sources()
            window._update_run_controls()
            return snapshot

        def _refresh_snapshot(self):
            window = self.window
            snapshot_loader = self.snapshot_loader
            if not window._run_dir:
                return None
            try:
                snapshot = dict(snapshot_loader(window._run_dir) or {})
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError):
                return None
            return window._apply_snapshot(snapshot)

        def _set_error_state(self, enabled: bool, *, warning: bool = False):
            window = self.window
            for widget in (
                window.phase_label, window.phase_progress, window.current_activity,
                window.phase_progress_percent,
            ):
                widget.setProperty("error", enabled)
                widget.setProperty("warning", warning)
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.update()
            if (enabled or warning) and window.phase_progress.maximum() == 0:
                window.phase_progress.setRange(0, 100)
                value = window._last_phase_progress
                window.phase_progress.setValue(value if value is not None else 0)
                window.phase_progress_percent.setText(
                    f"{value}%" if value is not None else "—"
                )

        def _show_phase_activity(self):
            window = self.window
            text = self.text
            window.current_activity.setText(
                text["current_activity"].format(activity=window.phase_label.text())
            )
            if window.phase_label.toolTip():
                window.current_activity.setToolTip(
                    window.current_activity.text() + "\n" + window.phase_label.toolTip()
                )

        def _auto_open_guided_fetch(self):
            """A run paused at Fetch never shows the intermediate analysis page.

            Opened once per selection: closing the page keeps the "Open Guided
            fetch" action as the way back, later refreshes do not reopen it.
            """
            window = self.window
            if (
                not window._fetch_pause_banner_active()
                or window._process is not None
                or window._guided_window is not None
                or window._parse_review_host.is_kept
                or window.skip_manual_checks.isChecked()
                or getattr(window, "_guided_auto_opened_run", None) == window._run_dir
            ):
                return
            run_dir = window._run_dir
            window._guided_auto_opened_run = run_dir

            def open_if_still_current():
                if (
                    window._load_closed or window._run_dir != run_dir
                    or window._guided_window is not None or window._process is not None
                ):
                    return
                window.navigation.setCurrentRow(0)
                window._open_guided_fetch(run_dir)

            QtCore.QTimer.singleShot(0, open_if_still_current)

        def _parse_pause_banner_active(self) -> bool:
            """Fail closed: paused in Parse AND at least one pending decision."""
            window = self.window
            return bool(
                window._run_dir and window._parse_review_available
                and window._parse_review_pending > 0
            )

        def _fetch_pause_banner_active(self) -> bool:
            """Fail closed: paused in Fetch AND at least one pending manual task."""
            window = self.window
            return bool(
                window._run_dir and window._guided_fetch_available
                and getattr(window, "_fetch_pending_count", 0) > 0
            )

        def _advance_spinner(self):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            _spinner_icon = import_module("core.gui.desktop")._spinner_icon
            window._spinner_frame = (window._spinner_frame + 1) % 12
            opacity = 0.35 + 0.5 * (1 + math.sin(time.monotonic() * 4)) / 2
            for effect in window._library_skeleton_effects:
                effect.setOpacity(opacity)
            window._console_controller.advance_spinner(window._spinner_frame)
            # No-op unless the AI summary notice shows the busy state.
            window._ai_summary_notice_controller._advance_ai_summary_spinner(window._spinner_frame)
            window._update_cooldown_status()
            if hasattr(window,"_atlas_history_spinner") and window._atlas_history_spinner.isVisible():
                window._atlas_history_spinner.setPixmap(_spinner_icon(QtCore,QtGui,window._spinner_frame, color="#7ab4ff" if window._dark else "#175fe6").pixmap(22,22))
                window.history_table.viewport().update()
            if window._page_index == 2 and "cache_page" in window._loading_kinds:
                window.cache_table.viewport().update()
            if window._report_export_spinner is not None:
                color = "#7ab4ff" if window._dark else "#175fe6"
                window._report_export_spinner.setPixmap(
                    _spinner_icon(QtCore, QtGui, window._spinner_frame, color=color).pixmap(24, 24)
                )
            if window._process is not None:
                window.start_button.setIcon(_spinner_icon(QtCore, QtGui, window._spinner_frame))
            if window._background_loading:
                for index in range(window.source_table.rowCount()):
                    source_item = window.source_table.item(index, 0)
                    row = source_item.data(QtCore.Qt.ItemDataRole.UserRole) if source_item else None
                    if isinstance(row, Mapping) and str(row.get("status") or "").casefold() == "in_corso":
                        status_item = window.source_table.item(index, 3)
                        if status_item is not None:
                            status_item.setText(f"{'◐◓◑◒'[window._spinner_frame % 4]} {text['status_running']}")
            elif any(
                str(row.get("status") or "").casefold() == "in_corso"
                for row in window._source_rows
            ):
                window._render_sources()

        def _update_cooldown_status(self):
            window = self.window
            text = self.text
            if window._process is None or window._cooldown_until is None:
                window.cooldown_status.hide()
                return
            remaining = math.ceil(window._cooldown_until - time.monotonic())
            if remaining <= 0:
                window._cooldown_until = None
                window.cooldown_status.hide()
                return
            window.cooldown_status.setText(
                text["provider_cooldown"].format(
                    seconds=remaining, activity=window._cooldown_activity
                )
            )
            window.cooldown_status.show()

        def _update_run_controls(self):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            _spinner_icon = import_module("core.gui.desktop")._spinner_icon
            active = window._process is not None
            commands_active = window._console_controller.is_running
            review_open = window._guided_window is not None or window._parse_review_host.is_kept
            reset_pending = window._new_analysis_reset_pending
            has_analysis_state = bool(
                window._run_dir or getattr(window, "_paper_path", "")
            )
            window.start_button.setEnabled(
                not active and not review_open and not commands_active and not reset_pending
                and window._jury_readiness_request is None
                and window._jury_startup_request is None
                and window._library_store_ready
            )
            library_tip = "" if window._library_store_ready else text["library_legacy_blocked"]
            window.start_button.setToolTip(library_tip)
            window.start_button.setAccessibleDescription(library_tip)
            window.skip_manual_checks.setEnabled(
                not active and not review_open and not commands_active and not reset_pending
            )
            window.skip_parse_review.setEnabled(
                not active and not review_open and not commands_active and not reset_pending
            )
            commands_button = getattr(window, "commands_run_button", None)
            if commands_button is not None:
                commands_button.setEnabled(
                    not active and not review_open and not commands_active and not reset_pending
                    and window._library_store_ready
                )
                commands_button.setToolTip(library_tip)
                commands_button.setAccessibleDescription(library_tip)
            new_analysis_tip = text[
                "new_analysis_pending_tip" if reset_pending or window._stopping
                else "new_analysis_stop_tip" if active
                else "new_analysis_tip"
            ]
            new_analysis_label = text["new_analysis_stop" if active else "new_analysis"]
            window.new_analysis_button.setText(new_analysis_label)
            # "Stop and clear" carries the bin glyph; the document glyph
            # belongs to "New analysis" only.
            icon_wanted = "trash" if active else "analysis"
            if window.new_analysis_button.property("atlasIcon") != icon_wanted:
                window.new_analysis_button.setProperty("atlasIcon", icon_wanted)
                if icon_wanted is None:
                    window.new_analysis_button.setIcon(QtGui.QIcon())
                else:
                    from ..presentation.icons import icon as atlas_icon
                    window.new_analysis_button.setIcon(atlas_icon(
                        QtCore, QtGui, icon_wanted,
                        "#afbfdb" if window._dark else "#455374", 22,
                    ))
            window.new_analysis_button.setAccessibleName(new_analysis_label)
            window.new_analysis_button.setToolTip(new_analysis_tip)
            window.new_analysis_button.setAccessibleDescription(new_analysis_tip)
            window.new_analysis_button.setEnabled(
                (active or has_analysis_state)
                and not review_open and not commands_active and not window._stopping
                and not reset_pending
            )
            window.start_button.setText("" if active else text["start"])
            window.start_button.setIcon(_spinner_icon(QtCore, QtGui, window._spinner_frame) if active else QtGui.QIcon())
            if active:
                window.resume_latest_button.setObjectName("runStopButton")
                window.resume_latest_button.setText(text["stopping"] if window._stopping else text["stop"])
                window.resume_latest_button.setEnabled(not window._stopping)
            else:
                window.resume_latest_button.setObjectName("runResumeButton")
                window.resume_latest_button.setText(text["atlas_finding_latest"] if "latest_resume" in window._loading_kinds else text["resume_latest"])
                row, tooltip = window._latest_resume_state()
                checking_jury = (
                    window._jury_startup_request is not None
                    or window._jury_readiness_request is not None
                )
                tooltip = library_tip or (
                    text["resume_jury_checking"] if checking_jury else tooltip
                )
                window.resume_latest_button.setToolTip(tooltip)
                window.resume_latest_button.setAccessibleDescription(tooltip)
                window.resume_latest_button.setEnabled(
                    not review_open and not commands_active and not reset_pending
                    and not checking_jury and row is not None and "latest_resume" not in window._loading_kinds
                    and window._library_store_ready
                )
            window.resume_latest_button.style().unpolish(window.resume_latest_button)
            window.resume_latest_button.style().polish(window.resume_latest_button)
            window._balance_run_button_geometry()
            guided_fetch_entry = bool(
                window._run_dir and window._guided_fetch_available
                and not active and not review_open and not commands_active
            )
            # Guided Fetch opens by itself at a Fetch pause; this is the way back.
            window.open_guided_fetch_button.setVisible(guided_fetch_entry)
            parse_review_entry = bool(
                window._run_dir and window._parse_review_available
                and not active and not commands_active
                and window._guided_window is None
                and window._parse_review_host.can_open(str(window._run_dir))
            )
            # The pause banner is the single entry point while it is shown.
            window.open_parse_review_button.setVisible(
                parse_review_entry and not window._parse_pause_banner_active()
            )
            pause_review_button = getattr(window, "parse_pause_review_button", None)
            if pause_review_button is not None:
                pause_review_button.setEnabled(parse_review_entry)
            window.open_parse_review_button.setText(
                text["open_parse_review_count"].format(
                    count=window._parse_review_pending
                ).replace("\n", " ")
                if window._parse_review_pending else text["resume"]
            )
            parse_resume_blocked = not window._parse_review_pending and not window._library_store_ready
            window.open_parse_review_button.setEnabled(not parse_resume_blocked)
            window.open_parse_review_button.setToolTip(library_tip if parse_resume_blocked else "")
            window.open_parse_review_button.setAccessibleDescription(
                library_tip if parse_resume_blocked else ""
            )
            previous_report = window._previous_report_path()
            report_visible = bool(
                window._current_report_path()
                and not active and not review_open and not commands_active
            ) or bool(previous_report)
            if report_visible:
                window.open_guided_fetch_button.hide()
            window.open_run_report_button.setVisible(report_visible)
            window.open_run_report_button.setText(text["open_previous_report"] if previous_report else text["open_report"])
            window.export_run_report_button.setVisible(report_visible)
            window.export_run_report_button.setEnabled(
                not previous_report and not active and not review_open and not commands_active
                and window._current_run_exportable()
            )
            window._refresh_ai_summary_controls(active=active)
            from ..presentation.desktop_layout import update_analysis
            update_analysis(window, text)
            from ..presentation.desktop_layout import refresh_source_filters
            refresh_source_filters(window, QtWidgets, text)

        def _balance_run_button_geometry(self):
            window = self.window
            # Start and "Resume latest" (or Stop) share one size: the wider of
            # the two hints, and the taller of the two heights.
            buttons = (window.start_button, window.resume_latest_button)
            for button in buttons:
                button.setMinimumSize(0, 0)
                button.ensurePolished()
            width = max(button.sizeHint().width() for button in buttons)
            height = max(44, *(button.sizeHint().height() for button in buttons))
            for button in buttons:
                button.setMinimumSize(width, height)
                button.updateGeometry()

        def _move_phase_rail(self, destination, parent=None):
            # Detach explicitly: implicit QLayout transfers leave a borrowed
            # QWidgetItem alive in the binding cache after Qt deletes it.
            window = self.window
            old_parent = window._atlas_steps.parentWidget()
            if old_parent is not None:
                for layout in old_parent.findChildren(QtWidgets.QLayout):
                    if layout.indexOf(window._atlas_steps) >= 0:
                        layout.removeWidget(window._atlas_steps)
                        break
            if parent is not None:
                window._atlas_steps.setParent(parent)
            destination.addWidget(window._atlas_steps, 2)

    return RunProgressController


def build_run_progress_controller(window, QtCore, QtWidgets, **dependencies):
    return _runprogresscontroller_class(QtCore, QtWidgets)(window, **dependencies)
