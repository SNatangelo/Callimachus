"""Background load completion, errors and skeleton placeholders for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from core.gui.analysis.activity_text import SnapshotFailure, completed_activity_key


@lru_cache(maxsize=None)
def _backgroundcompletioncontroller_class(QtCore, QtWidgets):
    class BackgroundCompletionController:
        def __init__(self, window, *, QtGui, text):
            self.window = window
            self.QtGui = QtGui
            self.text = text

        def _skeleton_widget(self, parent, kind: str = "generic"):
            from ..presentation.skeleton_outlines import build_skeleton

            return build_skeleton(
                self.window, QtCore, self.QtGui, QtWidgets, parent, kind, text=self.text,
            )

        def _load_completed(self, kind: str, token: int, payload: Any, error: Any):
            window = self.window
            text = self.text
            if window._load_closed or token != window._load_tokens.get(kind):
                return
            if kind.startswith("source_service_check:"):
                window._stop_source_service_check_watchdog(kind, token)
            window._loading_kinds.discard(kind)
            window._load_futures.pop(kind, None)
            from ..presentation.skeleton_rows import release_load_more_rows
            release_load_more_rows(window, kind)
            if kind.startswith("local_cli_check:"):
                provider = kind.partition(":")[2]
                window._complete_local_cli_check(provider, token, payload, error)
                return
            if kind == "report_export":
                window._report_export_completed(payload, error)
                return
            if kind == "settings_inspect":
                window.centralWidget().setEnabled(True)
                window.statusBar().clearMessage()
                path = window._settings_import_path
                window._settings_import_path = None
                if error or not isinstance(payload, Mapping) or not payload.get("ok"):
                    QtWidgets.QMessageBox.warning(window, text["tab_settings"], str(payload.get("error") or text["settings_transfer_failed"]) if isinstance(payload, Mapping) else text["settings_transfer_failed"])
                    return
                from core.gui.settings.transfer import options
                choices = options(window, QtWidgets, text, "import", encrypted=bool(payload["encrypted"]))
                if choices is not None:
                    window._queue_settings_operation("import", {**choices, "path": path})
                else:
                    window.statusBar().clearMessage()
                return
            if kind == "settings_transfer":
                window.centralWidget().setEnabled(True)
                if error or not isinstance(payload, Mapping) or not payload.get("ok"):
                    QtWidgets.QMessageBox.warning(window, text["tab_settings"], str((payload or {}).get("error") if isinstance(payload, Mapping) else "") or text["settings_transfer_failed"])
                    return
                saved = True
                if payload.get("action") in {"import", "reset"}:
                    window._settings_environment_names.update(
                        name for name in payload.get("environment_names", ())
                        if isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
                    )
                    saved = window._apply_transferred_preferences(
                        payload.get("preferences") or {}, reset=payload.get("action") == "reset",
                    )
                    QtCore.QSettings("Callimachus", "Callimachus").setValue(
                        "settings_environment_names", sorted(window._settings_environment_names)
                    )
                    window._settings_dirty.clear()
                    window._settings_replacing.clear()
                    window._settings_loaded = False
                    window._settings_transfer_restore_pending = True
                    window._refresh_static_tabs()
                if not saved:
                    window.statusBar().clearMessage()
                    QtWidgets.QMessageBox.warning(window, text["tab_settings"], text["settings_transfer_not_saved"])
                    return
                window.statusBar().showMessage(text["settings_transfer_done"] + (" " + text["language_restart"] if payload.get("action") in {"import", "reset"} else ""), 12000)
                return
            if kind == "source_filter_counts":
                if not error and isinstance(payload, tuple):
                    run_dir, counts = payload
                    if run_dir == window._run_dir and isinstance(counts, Mapping):
                        from ..presentation.desktop_layout import apply_source_counts
                        apply_source_counts(window, counts)
                return
            if kind in {
                "source_page", "source_refresh",
                "source_query", "source_query_refresh",
            }:
                window._source_paging.complete(kind, payload, error)
                return
            if kind in {"console", "console_older", "console_gap"}:
                window._console_controller.load_completed(kind, payload, error)
                return
            if kind == "llm_preflight":
                window._apply_llm_preflight(payload, error)
                return
            if kind == "jury_readiness":
                window._complete_jury_readiness(payload, error)
                return
            if kind == "jury_startup":
                window._complete_jury_startup(payload, error)
                return
            if kind.startswith("provider_check:"):
                _prefix, _separator, provider_id = kind.partition(":")
                window._apply_provider_check(provider_id, payload, error)
                window._refresh_api_key_actions()
                return
            if kind.startswith("source_service_check:"):
                name = kind.partition(":")[2]
                result = payload if isinstance(payload, Mapping) and not error else {"ok": False, "error": text["provider_check_error"]}
                window._service_check_state[name] = dict(result)
                window._refresh_api_key_actions()
                if not result.get("ok"):
                    window._show_provider_check_warning(str(result.get("error") or text["provider_check_error"]))
                return
            if kind == "snapshot":
                requested = window._snapshot_loading_run
                window._snapshot_loading_run = None
                # A failed load carries no payload: it answers for the run it was asked for.
                run_dir, snapshot = payload if isinstance(payload, tuple) else (requested, None)
                if run_dir != window._run_dir:
                    return
                if error:
                    snapshot = None
                    # A running analysis is read again at the next poll; a new one
                    # that has not started has no data yet.
                    if window._process is None and window._pending_new_analysis_run_dir != run_dir:
                        self._snapshot_failed(run_dir, str(error))
                elif isinstance(snapshot, Mapping):
                    failure, window._snapshot_failure = window._snapshot_failure, None
                    snapshot = window._apply_snapshot(dict(snapshot))
                    if failure is not None and failure.run_dir == run_dir:
                        self._snapshot_read_after_failure(snapshot, failure.outcome)
                    window._snapshot_loaded_run = run_dir
                    if (
                        window._pending_child_source_dir == run_dir
                        and not window._child_database_bootstrap_pending(run_dir)
                    ):
                        window._pending_child_source_dir = None
                    if window._source_page_mode:
                        counts = snapshot.get("progress_counts")
                        source_counts = tuple(
                            counts.get(key) for key in (
                                "sources_total", "resolve_completed", "fetch_completed",
                                "verify_total", "verify_completed",
                            )
                        ) if isinstance(counts, Mapping) else ()
                        signature = (
                            snapshot.get("phase"), snapshot.get("run_status"),
                            snapshot.get("updated_at"), snapshot.get("phase_progress"),
                            snapshot.get("verification_activity_revision"),
                            source_counts,
                        )
                        window._source_paging.overview_updated(
                            window._source_paging_state(),
                            signature,
                            counts.get("sources_total") if isinstance(counts, Mapping) else None,
                        )
                    if not window._source_page_mode:
                        window.source_stack.setCurrentIndex(0 if window.source_table.rowCount() else 2)
                if window._pending_finish is not None:
                    finish = window._pending_finish
                    window._pending_finish = None
                    window._finish_process_after_snapshot(snapshot, *finish)
                return
            if kind == "latest_resume":
                context = (window._run_dir, getattr(window, "_paper_path", ""))
                if (context != getattr(window, "_atlas_latest_resume_context", None)
                        or window._process is not None or window._console_controller.is_running
                        or window.llm_choice_dialog.isVisible()):
                    window._update_run_controls()
                    return
                window._latest_run_row = dict(payload) if isinstance(payload, Mapping) else None
                window._latest_loaded = True
                window._latest_load_error = str(error) if error else None
                window._update_run_controls()
                row, tooltip = window._latest_resume_state()
                if row is not None:
                    window._resume_run_row(row)
                else:
                    QtWidgets.QMessageBox.information(window, text["resume_latest"], tooltip)
                return
            if kind == "latest":
                window._latest_loaded = True
                window._latest_load_error = str(error) if error else None
                window._latest_run_row = dict(payload) if isinstance(payload, Mapping) else None
                window._update_run_controls()
                return
            if error:
                window._show_load_error(kind, str(error))
                return
            if kind in {"history_page", "cache_page"}:
                category = "history" if kind == "history_page" else "cache"
                expected_index = 1 if category == "history" else 2
                if window._page_index != expected_index:
                    return
                offset, page = payload if isinstance(payload, tuple) else (None, None)
                button = window.history_more_button if category == "history" else window.cache_more_button
                button.setEnabled(True)
                if not isinstance(page, Mapping) or not isinstance(page.get("rows"), list):
                    window._show_load_error(category, "invalid inventory page")
                    return
                rows = window._history_rows if category == "history" else window._cache_rows
                if offset != len(rows):
                    return
                combined = [*rows, *page["rows"]]
                if category == "history":
                    window._atlas_history_total = int(page.get("total", len(combined)))
                    window._history_visible_count = len(combined)
                    window._apply_history_rows(combined)
                    window.history_stack.setCurrentIndex(0 if window.history_table.rowCount() else 2)
                    window._queue_history_details()
                else:
                    window._atlas_cache_total = int(page.get("total", len(combined)))
                    window._cache_visible_count = len(combined) + len(window._library_import_rows)
                    window._apply_cache_rows(combined)
                    window.cache_stack.setCurrentIndex(0 if window.cache_table.rowCount() else 2)
                button.setText(text["atlas_load_more_count"].format(
                    loaded=len(combined), total=page.get("total", len(combined)),
                ))
                button.setVisible(bool(page.get("has_more")))
                return
            if kind == "history_brief" and window._page_index == 1:
                window._apply_history_rows(payload)
                window.history_stack.setCurrentIndex(0 if window.history_table.rowCount() else 2)
                window._queue_history_details()
            elif kind == "history_details" and window._page_index == 1:
                updates = payload if isinstance(payload, Mapping) else {}
                window._apply_history_rows([
                    {**row, **updates.get(str(row.get("run_dir") or ""), {})}
                    for row in window._history_rows
                ])
                window._queue_history_details()
            elif kind == "history" and window._page_index == 1:
                window._apply_history_rows(payload)
                window.history_stack.setCurrentIndex(0 if window.history_table.rowCount() else 2)
            elif kind == "cache" and window._page_index == 2:
                window._apply_cache_rows(payload)
                window.cache_stack.setCurrentIndex(0 if window.cache_table.rowCount() else 2)
            elif kind == "settings" and (window._page_index == 3 or window.llm_choice_dialog.isVisible()):
                window._apply_settings_payload(payload or {})
                window.settings_stack.setCurrentIndex(0)
            elif kind == "docs" and window._page_index == 5:
                window._render_documentation(payload or {"README.md": text["no_documentation"]})
                window.docs_stack.setCurrentIndex(0)
            elif kind == "detail" and window._detail_dialog is not None:
                _dialog, view, row, stack = window._detail_dialog
                details = payload if isinstance(payload, Mapping) else {}
                row["details"] = details
                row.pop("_detail_retries", None)
                # A panel already on show is only brought up to date: keep the
                # reader where they were.
                bar = view.verticalScrollBar()
                position = bar.value() if stack.currentIndex() == 0 else 0
                window._render_source_summary(view, row)
                stack.setCurrentIndex(0)
                if position:
                    bar.setValue(position)
            elif kind == "claim_results":
                run_dir, signature, results = (
                    payload if isinstance(payload, tuple) and len(payload) == 3
                    else (None, None, None)
                )
                if run_dir == window._run_dir:
                    window._apply_claim_results(results, run_dir, signature)

        def _snapshot_failed(self, run_dir: str, reason: str):
            """Say that a run cannot be read, unless the window already says how it ended."""
            window = self.window
            if window._snapshot_failure is not None and window._snapshot_failure.run_dir == run_dir:
                window.source_stack.setCurrentIndex(0 if window.source_table.rowCount() else 2)
                return
            window._show_load_error("snapshot", reason)
            window._snapshot_failure = SnapshotFailure(run_dir, window.phase_label.text())

        def _snapshot_read_after_failure(self, snapshot: Mapping[str, Any], outcome):
            """Drop the reading error; how the process ended stays on show."""
            window = self.window
            text = self.text
            if outcome is None:
                window._set_error_state(False)
                window.phase_label.setToolTip("")
                window.current_activity.setText(text["current_activity"].format(
                    activity=text[completed_activity_key(snapshot)]
                    if snapshot.get("phase") == "done" else window.phase_label.text()
                ))
                return
            label, tooltip, enabled, warning = outcome
            window.phase_label.setText(label)
            window.phase_label.setToolTip(tooltip)
            window._set_error_state(enabled, warning=warning)
            window._show_phase_activity()

        def _detail_load_failed(self, record, message: str):
            """Try the open source panel again before giving up on its data.

            The run may be writing at that moment, and nothing else would ask for
            the same source again: the panel would stay on the error.
            """
            window = self.window
            dialog, view, row, stack = record
            retries = row.get("_detail_retries", 0)
            if row.get("details") is None or retries >= 3:
                view.setPlainText(message)
                stack.setCurrentIndex(0)
            if retries >= 3:
                return
            row["_detail_retries"] = retries + 1

            def retry():
                if (
                    window._detail_dialog is record and not window._load_closed
                    and "detail" not in window._loading_kinds
                ):
                    dialog.reload_source_detail()

            QtCore.QTimer.singleShot(1000 * (retries + 1), retry)

        def _show_load_error(self, kind: str, reason: str):
            window = self.window
            text = self.text
            if kind in {"source_page", "source_query"}:
                window._cancel_source_detail_next()
            message = text["load_failed"].format(reason=reason)
            if kind == "snapshot":
                window.phase_label.setText(message)
                window._set_error_state(True)
                window.source_stack.setCurrentIndex(0 if window.source_table.rowCount() else 2)
            elif kind in {"source_page", "source_query", "source_refresh"}:
                window.source_table.setRowCount(1)
                window.source_table.setItem(0, 1, QtWidgets.QTableWidgetItem(message))
                window.source_more_button.hide()
                window.source_stack.setCurrentIndex(0 if window.source_table.rowCount() else 2)
            elif kind in {"history", "history_brief", "history_details", "history_page"}:
                window.history_more_button.setEnabled(True)
                window.history_table.setRowCount(1)
                window.history_table.setItem(0, 2, QtWidgets.QTableWidgetItem(message))
                window.history_stack.setCurrentIndex(0 if window.history_table.rowCount() else 2)
            elif kind in {"cache", "cache_page"}:
                window.cache_more_button.setEnabled(True)
                window._library_skeleton_effects.clear()
                if window._library_import_rows or window._cache_rows:
                    window._render_cache()
                    window.library_progress.setText(message)
                else:
                    window.cache_table.setRowCount(1)
                    window.cache_table.setItem(0, 1, QtWidgets.QTableWidgetItem(message))
                window.cache_stack.setCurrentIndex(0 if window.cache_table.rowCount() else 2)
                if kind == "cache_page":
                    window.cache_more_button.setText(text.get("atlas_retry", "Retry"))
                    window.cache_more_button.setToolTip(message)
                    window.cache_more_button.show()
            elif kind == "docs":
                window.docs_view.setPlainText(message)
                window.docs_stack.setCurrentIndex(0)
            elif kind == "detail" and window._detail_dialog is not None:
                self._detail_load_failed(window._detail_dialog, message)
            elif kind == "claim_results":
                window._claim_results_request_signature = None
                window.claim_results_note.setText(message)
            elif kind == "settings":
                window._settings_loaded = False
                window._refresh_signing_key_controls()
                window.phase_label.setText(message)
                window.settings_stack.setCurrentIndex(0)
            if kind in {"snapshot", "settings"}:
                window._show_phase_activity()

    return BackgroundCompletionController


def build_background_completion_controller(window, QtCore, QtWidgets, **dependencies):
    return _backgroundcompletioncontroller_class(QtCore, QtWidgets)(window, **dependencies)
