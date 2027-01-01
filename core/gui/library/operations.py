"""Library folder and import pickers, store startup recovery, and cache deletion for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.infra.platforms.paths.windows import physical_path

from ..reviews.library_reasons import library_recovery_reason_text


@lru_cache(maxsize=None)
def _libraryoperationscontroller_class(QtCore, QtWidgets):
    class LibraryOperationsController:
        def __init__(self, window, *, QtGui, _document_file_filter, clear_cache_callback, delete_cache_callback, library_import_callback, library_store_recovery_callback, library_transfer_callback, text):
            self.window = window
            self.QtGui = QtGui
            self._document_file_filter = _document_file_filter
            self.clear_cache_callback = clear_cache_callback
            self.delete_cache_callback = delete_cache_callback
            self.library_import_callback = library_import_callback
            self.library_store_recovery_callback = library_store_recovery_callback
            self.library_transfer_callback = library_transfer_callback
            self.text = text

        def _confirm_library_action(self, message: str, *, icon_name="trash", title=None) -> bool:
            window = self.window
            QtGui = self.QtGui
            text = self.text
            from ..shell.messages import compact_message_dialog
            dialog = compact_message_dialog(
                window, QtCore, QtGui, QtWidgets,
                title=title or text["tab_cache"], message=message, dark=window._dark,
                confirm_label=text["guided_fetch_confirm_action"],
                cancel_label=text["cancel_action"], icon_name=icon_name,
                object_name="libraryActionConfirmation",
            )
            try:
                return dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
            finally:
                dialog.deleteLater()

        def _open_library_folder(self):
            window = self.window
            QtGui = self.QtGui
            library_transfer_callback = self.library_transfer_callback
            text = self.text
            if library_transfer_callback is None or not window._ensure_library_store_ready():
                return
            try:
                result = library_transfer_callback("folder", "")
                if not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(physical_path(Path(str(result["path"])))))):
                    raise OSError(text["library_open_failed"])
            except (OSError, RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(window, text["tab_cache"], str(exc))

        def _library_row_menu(self, row):
            """Build the ⋯ / right-click menu: document actions, then Delete last."""
            window = self.window
            QtGui = self.QtGui
            text = self.text
            menu = QtWidgets.QMenu(window)
            menu.setObjectName("libraryRowMenu")
            for key, open_label, copy_label in (
                ("originals", "library_open_original", "library_copy_original_path"),
                ("contents", "library_open_parsed", "library_copy_parsed_path"),
            ):
                documents = [
                    str(path) for document in row.get(key) or ()
                    for path in (document.get("path") or document.get("stored_path"),)
                    if path and Path(str(path)).is_file()
                ]
                for number, path in enumerate(documents, 1):
                    # Internal storage names mean nothing to the user: several
                    # documents of one kind are told apart by a number.
                    suffix = f" ({number})" if len(documents) > 1 else ""
                    menu.addAction(text[open_label] + suffix, lambda _checked=False, p=path: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(physical_path(Path(p))))))
                    menu.addAction(text[copy_label] + suffix, lambda _checked=False, p=path: QtWidgets.QApplication.clipboard().setText(p))
            if not menu.isEmpty():
                menu.addSeparator()
            delete = menu.addAction(
                text.get("library_delete_row", "Delete…"),
                lambda _checked=False, target=dict(row): self._delete_cache_rows([target]),
            )
            delete.setObjectName("libraryRowDelete")
            menu.setDefaultAction(delete)
            menu.setStyleSheet(
                "QMenu::item:default { color: %s; font-weight: 400; }"
                % ("#ff9e99" if getattr(window, "_dark", False) else "#cf3030")
            )
            return menu

        def _library_show_row_menu(self, row, anchor):
            """Open the row menu under its ⋯ button."""
            window = self.window
            menu = self._library_row_menu(row)
            menu.exec(anchor.mapToGlobal(QtCore.QPoint(anchor.width() - menu.sizeHint().width(), anchor.height())))
            menu.deleteLater()

        def _library_document_menu(self, position):
            window = self.window
            item = window.cache_table.itemAt(position)
            row = item.data(QtCore.Qt.ItemDataRole.UserRole) if item else None
            if not isinstance(row, Mapping):
                return
            menu = self._library_row_menu(row)
            menu.exec(window.cache_table.viewport().mapToGlobal(position))
            menu.deleteLater()

        def _export_selected_bibliography(self):
            """Export only the checked Library papers through the whole-library path."""
            window = self.window
            work_ids = [
                str(row["work_id"]) for row in window._checked_cache_rows()
                if row.get("work_id")
            ]
            if work_ids:
                self._choose_bibliography("export", work_ids=work_ids)

        def _choose_bibliography(self, action, work_ids=None):
            window = self.window
            library_transfer_callback = self.library_transfer_callback
            text = self.text
            if window._library_busy or window._process is not None or window._console_controller.is_running or library_transfer_callback is None:
                return
            if action == "export":
                path, selected = QtWidgets.QFileDialog.getSaveFileName(window, text["bibliography_export"], "Callimachus.bib", "BibTeX (*.bib);;RIS (*.ris)")
                if path and not Path(path).suffix:
                    path += ".ris" if "RIS" in selected else ".bib"
            else:
                path, _ = QtWidgets.QFileDialog.getOpenFileName(window, text["bibliography_import"], filter="BibTeX / RIS (*.bib *.ris)")
            if path:
                kind = "bibliography_" + action
                window._library_operation = kind
                if not window._begin_library_task():
                    return
                if work_ids is None:
                    window._submit_library_task(kind, lambda: library_transfer_callback(kind, path))
                else:
                    window._submit_library_task(kind, lambda: library_transfer_callback(kind, path, work_ids))

        def _choose_library_archive(self, action: str):
            window = self.window
            library_transfer_callback = self.library_transfer_callback
            text = self.text
            if (
                window._library_busy or window._process is not None
                or window._console_controller.is_running or window._library_pool is None
                or library_transfer_callback is None
            ):
                return
            if window._raise_existing_library_dialog():
                return
            if action == "export":
                path, _ = QtWidgets.QFileDialog.getSaveFileName(
                    window, text["library_archive_export"], "Callimachus-library.zip",
                    text["library_archive_filter"],
                )
            else:
                path, _ = QtWidgets.QFileDialog.getOpenFileName(
                    window, text["library_archive_import"], filter=text["library_archive_filter"],
                )
            if not path:
                return
            if action == "import" and not window._confirm_library_action(
                text["library_archive_confirm"], icon_name="library",
                title=text["library_archive_import"],
            ):
                return
            window._library_operation = "archive_" + action
            if not window._begin_library_task():
                return
            window._submit_library_task(
                "archive_" + action, lambda: library_transfer_callback(action, path),
            )

        def _choose_library_documents(self):
            window = self.window
            _document_file_filter = self._document_file_filter
            library_import_callback = self.library_import_callback
            text = self.text
            if window._library_busy or library_import_callback is None:
                return
            paths, _selected = QtWidgets.QFileDialog.getOpenFileNames(
                window, text["library_choose_documents"],
                filter=_document_file_filter(text["library_document_filter"]),
            )
            if paths:
                window._start_library_import(paths)

        def _choose_library_folder(self):
            window = self.window
            library_import_callback = self.library_import_callback
            text = self.text
            if window._library_busy or library_import_callback is None:
                return
            path = QtWidgets.QFileDialog.getExistingDirectory(
                window, text["library_choose_folder"]
            )
            if path:
                window._start_library_import([path])

        def _start_library_import(self, paths: Sequence[str]):
            window = self.window
            library_import_callback = self.library_import_callback
            if (
                window._library_busy or window._process is not None
                or window._console_controller.is_running or window._library_pool is None
                or library_import_callback is None
            ):
                return
            if window._raise_existing_library_dialog():
                return
            window._library_operation = "inspect"
            window._library_import_rows = []
            if not window._begin_library_task():
                return
            window._submit_library_task(
                "import", lambda: library_import_callback(
                    [str(path) for path in paths],
                    lambda event: window._library_signals.progress.emit("import", dict(event)),
                )
            )

        def _inspect_library_store(self):
            window = self.window
            library_store_recovery_callback = self.library_store_recovery_callback
            if (
                window._library_busy
                and getattr(window, "_library_operation", "") in {
                    "legacy_move", "legacy_delete",
                }
            ):
                return None, None
            status = None
            error = None
            ready = library_store_recovery_callback is None
            if library_store_recovery_callback is not None:
                try:
                    status = library_store_recovery_callback("inspect")
                    ready = status.state in {"fresh", "current"}
                except Exception as exc:
                    error = library_recovery_reason_text(self.text, exc, str(exc))
            changed = ready != window._library_store_ready
            window._library_store_ready = ready
            if changed and hasattr(window, "history_resume_button"):
                window._update_run_controls()
                window._update_history_actions()
            return status, error

        def _finish_library_startup(self):
            window = self.window
            window._library_prompt_allowed = True
            if not window._library_store_ready:
                window._ensure_library_store_ready()

        def _ensure_library_store_ready(self, *, allow_recovered: bool = True) -> bool:
            window = self.window
            text = self.text
            if (
                window._library_busy
                and getattr(window, "_library_operation", "") in {
                    "legacy_move", "legacy_delete",
                }
            ):
                if window.isVisible():
                    QtWidgets.QMessageBox.warning(
                        window, text["library_legacy_title"], text["library_legacy_busy"],
                    )
                return False
            status, error = window._inspect_library_store()
            if not window._library_prompt_allowed:
                return False
            if window._library_store_ready:
                window._queue_initial_llm_preflight()
                return True
            if not window.isVisible():
                return False
            if error is not None:
                QtWidgets.QMessageBox.warning(
                    window, text["library_legacy_title"],
                    text["library_legacy_unavailable"].format(reason=error),
                )
                return False
            opaque_recovery = bool(
                status is not None
                and status.state == "blocked"
                and getattr(status, "_opaque_recovery", False)
            )
            if status.state != "legacy" and not opaque_recovery:
                QtWidgets.QMessageBox.warning(
                    window, text["library_legacy_title"],
                    text["library_legacy_unavailable"].format(
                        reason=library_recovery_reason_text(
                            text, status, status.reason or text["unavailable"],
                        ),
                    ),
                )
                return False
            if (
                window._library_busy or window._process is not None
                or window._console_controller.is_running
            ):
                QtWidgets.QMessageBox.warning(
                    window, text["library_legacy_title"],
                    text["library_legacy_busy"],
                )
                return False

            dialog = QtWidgets.QMessageBox(window)
            dialog.setWindowTitle(text["library_legacy_title"])
            dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            if opaque_recovery:
                opaque_body = text.get(
                    f"library_recovery_body_{getattr(status, 'reason_code', None)}",
                ) or text.get(
                    "library_legacy_opaque_body",
                    "This library cannot be used.\n"
                    "Move it to keep its contents, or delete it. "
                    "Either choice starts an empty library.",
                )
                dialog.setText(opaque_body.format(
                    path=status.root, reason=status.reason or text["unavailable"],
                ))
            else:
                dialog.setText(text["library_legacy_body"].format(
                    version=status.schema_version, path=status.root,
                ))
            delete_button = dialog.addButton(
                text["library_legacy_delete"],
                QtWidgets.QMessageBox.ButtonRole.DestructiveRole,
            )
            move_button = dialog.addButton(
                text.get("library_legacy_move", "Move library…"),
                QtWidgets.QMessageBox.ButtonRole.AcceptRole,
            )
            cancel_button = dialog.addButton(
                text["cancel_action"], QtWidgets.QMessageBox.ButtonRole.RejectRole,
            )
            cancel_button.setObjectName("dangerButton")
            dialog.setDefaultButton(cancel_button)
            dialog.setEscapeButton(cancel_button)
            dialog.exec()
            selected = dialog.clickedButton()
            dialog.deleteLater()
            if selected is cancel_button or selected is None:
                return False

            destination_parent = None
            if selected is move_button:
                destination_parent = QtWidgets.QFileDialog.getExistingDirectory(
                    window,
                    text.get(
                        "library_legacy_move_destination",
                        text["library_legacy_title"],
                    ),
                    str(status.root.parent),
                )
                if not destination_parent:
                    return False
                action = "move"
            elif selected is delete_button:
                action = "delete"
            else:
                return False
            if action == "delete":
                confirm = QtWidgets.QMessageBox(window)
                confirm.setWindowTitle(text["library_legacy_delete_confirm_title"])
                confirm.setIcon(QtWidgets.QMessageBox.Icon.Warning)
                confirm.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                confirm.setText(text["library_legacy_delete_confirm_body"].format(
                    path=status.root,
                ))
                yes_button = confirm.addButton(
                    QtWidgets.QMessageBox.StandardButton.Yes,
                )
                no_button = confirm.addButton(
                    QtWidgets.QMessageBox.StandardButton.No,
                )
                confirm.setDefaultButton(no_button)
                confirm.setEscapeButton(no_button)
                confirm.exec()
                confirmed = confirm.clickedButton() is yes_button
                confirm.deleteLater()
                if not confirmed:
                    return False
            return window._start_legacy_library_recovery(
                action, status, destination_parent=destination_parent,
            )

        def _start_legacy_library_recovery(
            self, action: str, expected: Any, *, destination_parent: str | None,
        ) -> bool:
            window = self.window
            library_store_recovery_callback = self.library_store_recovery_callback
            text = self.text
            if (
                window._library_busy or window._process is not None
                or window._console_controller.is_running
            ):
                QtWidgets.QMessageBox.warning(
                    window, text["library_legacy_title"], text["library_legacy_busy"],
                )
                return False
            if window._library_pool is None or library_store_recovery_callback is None:
                QtWidgets.QMessageBox.warning(
                    window, text["library_legacy_title"],
                    text["library_legacy_unavailable"].format(
                        reason=text["unavailable"],
                    ),
                )
                return False

            window._library_operation = "legacy_" + action
            window._set_library_busy(True)
            window._update_run_controls()

            def work():
                try:
                    options = {"expected": expected}
                    if destination_parent is not None:
                        options["destination_parent"] = destination_parent
                    path = library_store_recovery_callback(action, **options)
                    result, error = {"action": action, "path": path}, None
                except Exception as exc:
                    code = getattr(exc, "reason_code", None)
                    params = getattr(exc, "reason_params", {})
                    if code is None and isinstance(exc, OSError):
                        code, params = "file_error", {"detail": str(exc)}
                    result, error = {"action": action}, {
                        "message": str(exc), "reason_code": code, "reason_params": params,
                    }
                try:
                    window._library_signals.completed.emit(
                        "legacy_recovery", result, error,
                    )
                except RuntimeError:
                    pass

            window._library_pool.submit(work)
            return False

        def _delete_selected_cache(self):
            self._delete_cache_rows(self.window._cache_delete_targets())

        def _delete_cache_rows(self, rows):
            window = self.window
            delete_cache_callback = self.delete_cache_callback
            text = self.text
            if window._library_busy or window._process is not None or window._console_controller.is_running:
                return
            if not window._ensure_library_store_ready():
                return
            confirmed = rows and window._confirm_library_action(text["confirm_delete_cache"])
            if confirmed and delete_cache_callback is not None:
                try:
                    result = delete_cache_callback(rows)
                    if isinstance(result, Mapping) and result.get("cleanup_pending"):
                        raise RuntimeError(text["library_cleanup_pending"])
                except (OSError, RuntimeError, ValueError) as exc:
                    QtWidgets.QMessageBox.warning(
                        window, text["tab_cache"], str(exc)
                    )
                finally:
                    window._refresh_cache_after_mutation()

        def _clear_cache(self):
            window = self.window
            clear_cache_callback = self.clear_cache_callback
            text = self.text
            if window._library_busy or window._process is not None or window._console_controller.is_running:
                return
            if not window._ensure_library_store_ready():
                return
            confirmed = window._confirm_library_action(text["confirm_clear_cache"])
            if confirmed and clear_cache_callback is not None:
                try:
                    result = clear_cache_callback()
                    if isinstance(result, Mapping) and result.get("cleanup_pending"):
                        raise RuntimeError(text["library_cleanup_pending"])
                except (OSError, RuntimeError, ValueError) as exc:
                    QtWidgets.QMessageBox.warning(
                        window, text["tab_cache"], str(exc)
                    )
                finally:
                    window._refresh_cache_after_mutation()

    return LibraryOperationsController


def build_library_operations_controller(window, QtCore, QtWidgets, **dependencies):
    return _libraryoperationscontroller_class(QtCore, QtWidgets)(window, **dependencies)
