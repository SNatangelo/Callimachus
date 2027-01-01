"""Library import task lifecycle, pending reviews and identity review for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..reviews.library_reasons import library_recovery_reason_text


@lru_cache(maxsize=None)
def _librarypendingcontroller_class(QtCore, QtWidgets):
    class LibraryPendingController:
        def __init__(self, window, *, cache_loader, create_library_review_dialog, library_identity_callback, library_import_callback, library_pending_loader, library_reason_text, library_save_callback, library_transfer_callback, open_path_callback, text):
            self.window = window
            self.cache_loader = cache_loader
            self.create_library_review_dialog = create_library_review_dialog
            self.library_identity_callback = library_identity_callback
            self.library_import_callback = library_import_callback
            self.library_pending_loader = library_pending_loader
            self.library_reason_text = library_reason_text
            self.library_save_callback = library_save_callback
            self.library_transfer_callback = library_transfer_callback
            self.open_path_callback = open_path_callback
            self.text = text

        def _review_library_pending(self):
            window = self.window
            library_pending_loader = self.library_pending_loader
            if (
                window._library_busy or window._process is not None
                or window._console_controller.is_running or window._library_pool is None
                or library_pending_loader is None
            ):
                return
            if window._raise_existing_library_dialog():
                return
            window._library_operation = "pending"
            if not window._begin_library_task():
                return
            window._submit_library_task("pending", library_pending_loader)

        def _raise_existing_library_dialog(self):
            window = self.window
            dialog = window._library_dialog
            if dialog is None or not dialog.isVisible():
                return False
            dialog.raise_()
            dialog.activateWindow()
            return True

        def _clear_library_dialog(self, dialog):
            window = self.window
            if window._library_dialog is dialog:
                window._library_dialog = None
            dialog.deleteLater()

        def _begin_library_task(self) -> bool:
            window = self.window
            if not window._ensure_library_store_ready():
                return False
            window._set_library_busy(True)
            return True

        def _submit_library_task(self, kind: str, operation: Callable[[], Any]):
            window = self.window
            library_pending_loader = self.library_pending_loader
            recount = kind in {"import", "save", "archive_import"} and library_pending_loader is not None
            if recount or kind == "pending":
                window._library_pending_generation = getattr(window, "_library_pending_generation", 0) + 1
            generation = getattr(window, "_library_pending_generation", 0)
            def work():
                try:
                    result, error = operation(), None
                except Exception as exc:
                    params = getattr(exc, "reason_params", {})
                    result, error = None, {
                        "reason_code": getattr(exc, "reason_code", None),
                        "reason_params": dict(params) if isinstance(params, Mapping) else {},
                    }
                    if kind in {"archive_import", "archive_export"}:
                        import errno
                        cause, seen = exc, set()
                        while cause is not None and id(cause) not in seen:
                            seen.add(id(cause))
                            if (isinstance(cause, PermissionError)
                                    or getattr(cause, "errno", None) in {errno.EACCES, errno.EPERM}
                                    or getattr(cause, "winerror", None) == 5):
                                error = {"reason_code": kind + "_permission_denied", "reason_params": {}}
                                break
                            cause = cause.__cause__ or cause.__context__
                pending_count = None
                if recount:
                    try:
                        pending_count = sum(isinstance(row, Mapping) for row in (library_pending_loader() or ()))
                    except Exception:
                        pass  # The count is unknown; never substitute the selected rows.
                try:
                    if recount:
                        window._library_signals.completed.emit(
                            "pending_count", {"generation": generation, "count": pending_count}, None,
                        )
                    window._library_signals.completed.emit(kind, result, error)
                except RuntimeError:
                    pass
            window._library_pool.submit(work)

        def _library_error_message(self, error: Any) -> str:
            library_reason_text = self.library_reason_text
            text = self.text
            if isinstance(error, Mapping):
                reason_code = error.get("reason_code")
                reason_params = error.get("reason_params")
            else:
                reason_code = getattr(error, "reason_code", None)
                reason_params = getattr(error, "reason_params", None)
            if reason_code and f"library_reason_{reason_code}" in text:
                return library_reason_text(text, reason_code, reason_params)
            return text["library_operation_failed"]

        def _set_library_busy(self, busy: bool):
            window = self.window
            library_import_callback = self.library_import_callback
            library_pending_loader = self.library_pending_loader
            library_transfer_callback = self.library_transfer_callback
            text = self.text
            window._library_busy = bool(busy)
            window.library_import_button.setEnabled(
                not busy and library_import_callback is not None
            )
            window.library_pending_button.setEnabled(
                not busy and library_pending_loader is not None
            )
            for button in (window.library_archive_import_button, window.library_archive_export_button,
                           window.bibliography_export_button, window.library_folder_button):
                button.setEnabled(not busy and library_transfer_callback is not None)
            if busy:
                progress_key = {
                    "inspect": "library_inspecting",
                    "pending": "library_loading_pending",
                    "save": "library_saving",
                    "identity": "library_validating_identity",
                    "identity_confirm": "library_confirming_identity",
                    "archive_import": "library_archive_importing",
                    "archive_export": "library_archive_exporting",
                    "legacy_move": "library_legacy_moving",
                    "legacy_delete": "library_legacy_deleting",
                }.get(getattr(window, "_library_operation", ""), "library_working")
                progress_message = text.get(progress_key, text["library_working"])
                window.library_progress.setText(progress_message)
                window.library_progress_bar.setRange(0, 0)
                window.library_progress_bar.show()
            else:
                window.library_progress.setText("")
                window.library_progress_bar.hide()
            if window._library_dialog is not None:
                window._library_dialog.set_busy(busy)
                if busy:
                    window._library_dialog.set_message(progress_message)

        def _library_progress_updated(self, kind: str, event: Mapping[str, Any]):
            window = self.window
            text = self.text
            if not window._library_busy or (kind == "import") != (window._library_operation == "inspect"):
                return
            stage = str(event.get("stage") or "")
            total = int(event.get("total") or 0)
            completed = int(event.get("completed") or 0)
            window.library_progress_bar.setRange(0, total)
            window.library_progress_bar.setValue(completed)
            activity = text.get(f"library_activity_{stage}", text["library_working"])
            filename = Path(str(event.get("file") or "")).name
            message = text["library_current_file"].format(activity=activity, file=filename) if filename else activity
            window.library_progress.setText(message)
            if kind == "save" and window._library_dialog is not None:
                window._library_dialog.set_progress(completed, total, message)
            if kind != "import":
                return
            if stage == "queued":
                window._library_import_rows = [
                    {"file": str(path), "stage": "queued"} for path in event.get("files", ())
                ]
                window._cache_visible_count = window._page_batch_size(window.cache_table)
                window.cache_stack.setCurrentIndex(0 if window.cache_table.rowCount() else 2)
                window._render_cache()
                window.cache_table.scrollToTop()
            elif stage not in {"scanning", "finalizing"}:
                index = int(event.get("index", -1))
                if 0 <= index < len(window._library_import_rows):
                    window._library_import_rows[index]["stage"] = stage
                    item = window.cache_table.item(index, 2)
                    if item is not None:
                        item.setText(activity)
                        item.setToolTip(activity)
                    if stage == "processed":
                        widget = window.cache_table.cellWidget(index, 3)
                        if widget is not None:
                            effect = widget.graphicsEffect()
                            if effect in window._library_skeleton_effects:
                                window._library_skeleton_effects.remove(effect)
                            window.cache_table.removeCellWidget(index, 3)

        def _library_completed(self, kind: str, result: Any, error: Any):
            window = self.window
            cache_loader = self.cache_loader
            create_library_review_dialog = self.create_library_review_dialog
            library_identity_callback = self.library_identity_callback
            library_save_callback = self.library_save_callback
            text = self.text
            if kind == "pending_count":
                if (isinstance(result, Mapping)
                        and result.get("generation") == getattr(window, "_library_pending_generation", 0)):
                    from ..presentation.library_history import set_pending_count
                    set_pending_count(window, result.get("count"))
                return  # A badge refresh must not finish another active operation.
            window._set_library_busy(False)
            if kind == "legacy_recovery":
                details = result if isinstance(result, Mapping) else {}
                action = str(details.get("action") or "")
                if error is not None:
                    message = error.get("message") if isinstance(error, Mapping) else error
                    QtWidgets.QMessageBox.warning(
                        window, text["library_legacy_title"],
                        text["library_legacy_recovery_failed"].format(
                            reason=library_recovery_reason_text(text, error, str(message)),
                        ),
                    )
                    window._update_run_controls()
                    return
                recovered_status, recovered_error = window._inspect_library_store()
                if not window._library_store_ready:
                    reason = (
                        recovered_error
                        or library_recovery_reason_text(
                            text, recovered_status,
                            getattr(recovered_status, "reason", "") or text["unavailable"],
                        )
                    )
                    QtWidgets.QMessageBox.warning(
                        window, text["library_legacy_title"],
                        text["library_legacy_recovery_failed"].format(reason=reason),
                    )
                    window._update_run_controls()
                    return
                window._queue_initial_llm_preflight()
                if action == "move":
                    QtWidgets.QMessageBox.information(
                        window, text["library_legacy_title"],
                        text.get(
                            "library_legacy_move_complete",
                            "The previous library/cache folder was moved to:\n"
                            "{path}\n\nA new empty library is ready.",
                        ).format(path=details.get("path") or ""),
                    )
                else:
                    QtWidgets.QMessageBox.information(
                        window, text["library_legacy_title"],
                        text["library_legacy_delete_complete"],
                    )
                return
            if kind in {"bibliography_import", "bibliography_export"}:
                if error:
                    params = error.get("reason_params") or {}
                    window._show_library_transfer_notice(
                        text["bibliography_identity_conflict"].format(
                            record=params.get("record", ""), field=params.get("field", ""), value=params.get("value", ""))
                        if error.get("reason_code") == "bibliography_identity_conflict"
                        else text["bibliography_failed"])
                else:
                    summary = result if isinstance(result, Mapping) else {}
                    window.library_progress.setText(text["bibliography_done"].format(count=summary.get("records", summary.get("count", summary.get("imported", summary.get("exported", 0))))))
                    window._refresh_cache_after_mutation()
                return
            if kind in {"archive_import", "archive_export"}:
                if error:
                    code = error.get("reason_code") if isinstance(error, Mapping) else None
                    message = (
                        text["library_reason_" + code]
                        if code in {"archive_import_permission_denied", "archive_export_permission_denied"}
                        else text["library_archive_failed"]
                    )
                    window.library_progress.setText(message)
                    window._show_library_transfer_notice(message)
                    return
                summary = result if isinstance(result, Mapping) else {}
                if kind == "archive_import":
                    message = text["library_archive_import_done"].format(
                        originals=summary.get("originals", 0), texts=summary.get("texts", 0),
                        skipped=summary.get("skipped", 0),
                    )
                else:
                    webtexts = summary.get("webtexts", 0)
                    web_suffix = text["library_archive_export_web_suffix"].format(webtexts=webtexts) if webtexts else ""
                    message = text["library_archive_export_done"].format(
                        fulltexts=summary.get("fulltexts", 0), abstracts=summary.get("abstracts", 0),
                        web_suffix=web_suffix,
                    )
                if kind == "archive_import":
                    window._refresh_cache_after_mutation()
                issues = [dict(issue) for issue in summary.get("issues", ()) if isinstance(issue, Mapping)]
                if issues:
                    message += "\n" + text["library_archive_issues"].format(count=len(issues))
                window.library_progress.setText(message)
                if issues:
                    details = []
                    for issue in issues[:50]:
                        name = str(issue.get("name") or "?").replace("\n", " ").replace("\r", " ")[:300]
                        reason = text.get("library_archive_issue_" + str(issue.get("reason_code") or ""), text["library_archive_issue_other"])
                        details.append(f"{name}: {reason}")
                    if len(issues) > 50:
                        details.append(text["library_archive_issues_more"].format(count=len(issues) - 50))
                    window._show_library_transfer_notice(message, details="\n".join(details))
                return
            if kind == "import":
                window._library_import_rows = []
                window._render_cache()
            if kind == "identity":
                if window._library_dialog is not None:
                    window._library_dialog.apply_identity_result(
                        result if isinstance(result, Mapping) else None,
                        window._library_error_message(error) if error else None,
                    )
                return
            if kind in {"import", "pending"}:
                if error:
                    window.library_progress.setText(window._library_error_message(error))
                    QtWidgets.QMessageBox.warning(
                        window, text["tab_cache"], window._library_error_message(error)
                    )
                    return
                rows = [dict(row) for row in (result or ()) if isinstance(row, Mapping)]
                if kind == "pending":
                    from ..presentation.library_history import set_pending_count
                    set_pending_count(window, len(rows))
                if not rows:
                    empty_key = "library_no_pending" if kind == "pending" else "library_no_documents"
                    window.library_progress.setText(text[empty_key])
                    return
                window._library_dialog = create_library_review_dialog(
                    QtCore, QtWidgets, text, rows, window
                )
                window._library_dialog.set_dark_theme(window._dark)
                window._library_dialog.set_save_enabled(library_save_callback is not None)
                window._library_dialog.set_identity_enabled(library_identity_callback is not None)
                window._library_dialog.save_requested.connect(window._save_library_rows)
                window._library_dialog.identity_requested.connect(window._review_library_identity)
                window._library_dialog.file_open_requested.connect(window._open_library_review_file)
                dialog = window._library_dialog
                dialog.finished.connect(
                    lambda _result, dialog=dialog: window._clear_library_dialog(dialog)
                )
                dialog.show()
                dialog.raise_()
                dialog.activateWindow()
                return
            if error:
                message = text["library_save_error"].format(
                    reason=window._library_error_message(error)
                )
                window.library_progress.setText(message)
                if window._library_dialog is not None:
                    window._library_dialog.set_message(message)
                return
            outcomes = [dict(row) for row in (result or ()) if isinstance(row, Mapping)]
            if not outcomes:
                window.library_progress.setText(text["library_save_no_results"])
                return
            if window._library_dialog is not None:
                window._library_dialog.apply_saved(outcomes)
            stored_count = sum(
                str(row.get("status") or "").casefold() in {"stored", "saved"}
                for row in outcomes
            )
            failed_count = len(outcomes) - stored_count
            message = text["library_save_done"].format(count=stored_count, failed=failed_count)
            window.library_progress.setText(message)
            if window._library_dialog is not None:
                window._library_dialog.set_message(message)
            if stored_count:
                if window._background_loading:
                    window._invalidate_load("cache")
                    if window._page_index == 2:
                        # Reload by pages: one full load would leave the old
                        # row count and total behind.
                        window._refresh_cache_after_mutation()
                else:
                    try:
                        window._apply_cache_rows(cache_loader() or ())
                    except Exception as exc:
                        window.library_progress.setText(
                            text["library_refresh_error"].format(reason=window._library_error_message(exc))
                        )

        def _open_library_review_file(self, path: str):
            window = self.window
            open_path_callback = self.open_path_callback
            text = self.text
            try:
                if open_path_callback(path) is not False:
                    return
                reason = text["open_path_unavailable"]
            except (OSError, RuntimeError, ValueError) as exc:
                reason = str(exc)
            QtWidgets.QMessageBox.warning(
                window._library_dialog or window, text["library_open_file"],
                text["library_open_file_failed"].format(path=path, reason=reason),
            )

        def _review_library_identity(self, row: Mapping[str, Any], scheme: str, identifier: str):
            window = self.window
            library_identity_callback = self.library_identity_callback
            if (
                window._library_busy or window._process is not None
                or window._console_controller.is_running or window._library_pool is None
                or library_identity_callback is None
            ):
                return
            window._library_operation = "identity_confirm" if row.get("_operator_attested") is True else "identity"
            if not window._begin_library_task():
                return
            window._submit_library_task(
                "identity", lambda: library_identity_callback(dict(row), scheme, identifier)
            )

        def _save_library_rows(self, rows: Sequence[Mapping[str, Any]]):
            window = self.window
            library_save_callback = self.library_save_callback
            if (
                window._library_busy or window._process is not None
                or window._console_controller.is_running or window._library_pool is None
                or library_save_callback is None
            ):
                return
            window._library_pending_rows = [dict(row) for row in rows]
            pending_rows = window._library_pending_rows
            if not pending_rows:
                return
            if not window._begin_library_task():
                return
            if window._library_dialog is not None:
                window._library_dialog.accept()
            window._library_operation = "save"
            window._submit_library_task(
                "save", lambda: library_save_callback(
                    pending_rows,
                    lambda event: window._library_signals.progress.emit("save", dict(event)),
                )
            )

    return LibraryPendingController


def build_library_pending_controller(window, QtCore, QtWidgets, **dependencies):
    return _librarypendingcontroller_class(QtCore, QtWidgets)(window, **dependencies)
