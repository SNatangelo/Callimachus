# core/gui/guided/open_source_upload_drop.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch open-source, upload and drop handling (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
from typing import Mapping


@lru_cache(maxsize=None)
def build_open_source_upload_drop_controller(QtCore, QtGui, QtWidgets, ack_task_capture, pending_task_captures, queue_identity_review, queue_task_capture, extension_status, open_task_source, request_guided_fulltext):
    class OpenSourceUploadDropController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def retry_browser_capture_completion(self):
            window = self._window
            labels = self._labels
            if not window._browser_capture_completion_pending:
                return True
            try:
                pending = pending_task_captures(
                    window._run_dir, service=window._browser_capture_service
                )
            except Exception as exc:
                window.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_capture_confirm_retry",
                        "Captured source answer acknowledgement will retry: {error}",
                    ).format(error=exc), 15_000
                )
                return False
            by_id = {
                capture.get("capture_id"): capture
                for capture in pending
                if isinstance(capture, dict) and isinstance(capture.get("capture_id"), str)
            }
            for ref_id, capture_id in list(window._browser_capture_ids_by_ref.items()):
                capture = by_id.get(capture_id)
                if capture is None:
                    window._browser_capture_ids_by_ref.pop(ref_id, None)
                    continue
                try:
                    if capture.get("status") == "awaiting_desktop_stage":
                        ack_task_capture(
                            capture_id, "staged", service=window._browser_capture_service
                        )
                    ack_task_capture(
                        capture_id, "answered", service=window._browser_capture_service
                    )
                except Exception as exc:
                    window.statusBar().showMessage(
                        labels.get(
                            "guided_fetch_capture_confirm_retry",
                            "Captured source answer acknowledgement will retry: {error}",
                        ).format(error=exc), 15_000
                    )
                    return False
                window._browser_capture_ids_by_ref.pop(ref_id, None)
            window._browser_capture_completion_pending = False
            window.close()
            return True

        def system_browser_url(self, ref_id: str):
            window = self._window
            try:
                url = window._model.browser_url(ref_id)
            except ValueError:
                return None
            parsed = QtCore.QUrl(url, QtCore.QUrl.ParsingMode.StrictMode)
            if (
                not parsed.isValid()
                or parsed.scheme().casefold() not in {"http", "https"}
                or not parsed.host()
                or "@" in parsed.authority()
            ):
                return None
            return parsed

        def open_system_browser(self):
            window = self._window
            labels = self._labels
            ref_id = window._current_ref_id
            if ref_id is None or window._proceed_preparing:
                return
            url = window._system_browser_url(ref_id)
            if url is None:
                return
            if QtGui.QDesktopServices.openUrl(url):
                window.statusBar().showMessage(
                    labels["guided_fetch_system_browser_opened"], 10_000
                )
            else:
                window.statusBar().showMessage(
                    labels["guided_fetch_system_browser_failed"], 10_000
                )

        def has_existing_source(self, ref_id: str) -> bool:
            window = self._window
            return (
                window._model.row(ref_id).status in {"fulltext", "abstract"}
                or ref_id in window._queued_sources
                or ref_id in window._staged_source_records
            )

        def confirm_source_replacement(self, ref_id: str) -> bool:
            window = self._window
            labels = self._labels
            if not window._has_existing_source(ref_id):
                return True
            return window._application_modal_question(
                labels["guided_fetch_replace_source_title"],
                labels["guided_fetch_replace_source_question"],
            )

        def source_drop_path(self, mime_data):
            window = self._window
            urls = mime_data.urls()
            if len(urls) != 1 or not urls[0].isLocalFile() or window._current_ref_id is None:
                return None
            path = Path(urls[0].toLocalFile())
            if path.suffix.casefold() not in {".pdf", ".txt", ".html", ".htm", ".xhtml"} or not path.is_file():
                return None
            return str(path)

        def set_source_drop_active(self, active):
            window = self._window
            for button in (window.upload_source_button, window.supplied_source_card):
                if bool(button.property("dropActive")) == active:
                    continue
                button.setProperty("dropActive", active)
                button.style().unpolish(button)
                button.style().polish(button)
                button.update()

        def upload_source_file(self, _checked=False, *, source_path=None, expected_ref_id=None):
            window = self._window
            labels = self._labels
            ref_id = window._current_ref_id
            if (
                ref_id is None or window._proceed_preparing
                or (source_path is not None and (
                    ref_id != expected_ref_id or not window.upload_source_button.isEnabled()
                ))
                or window._preflight_busy()
                or window._source_mutation_for_ref(ref_id) is not None
                or window._model.identity_review(ref_id) is not None
            ):
                return
            row = window._model.row(ref_id)
            can_submit = window._model.can_submit_source(ref_id)
            replace_existing = not can_submit and row.status == "fulltext"
            can_request = (
                window._model.can_request_fulltext(
                    ref_id, replace_existing=True,
                    allow_flagged_no_text=True,
                )
                if replace_existing
                else window._model.can_request_fulltext(
                    ref_id, allow_flagged_no_text=True,
                )
            )
            if not can_submit and not can_request:
                return
            if not window._confirm_source_replacement(ref_id):
                return
            path = source_path
            if path is None:
                path, _selected_filter = QtWidgets.QFileDialog.getOpenFileName(
                    window,
                    labels["guided_fetch_upload_source_title"],
                    "",
                    labels["guided_fetch_upload_source_filter"],
                )
            if not path:
                return
            options = [(labels["fulltext"], "fulltext")]
            if row.status != "fulltext":
                options.append((labels["abstract"], "abstract"))
            tier_labels = [label for label, _tier in options]
            selected_label, accepted = QtWidgets.QInputDialog.getItem(
                window,
                labels["guided_fetch_upload_source_title"],
                labels["guided_fetch_upload_source_prompt"],
                tier_labels,
                0,
                False,
            )
            if not accepted:
                return
            tier = next(
                (value for label, value in options if label == selected_label),
                None,
            )
            if tier is None:
                return
            window._queue_preflight(
                "local_source",
                path,
                tier,
                ref_id=ref_id,
                replace_existing=replace_existing,
            )
            window.upload_source_button.setEnabled(False)

        def open_capture_request(self):
            window = self._window
            labels = self._labels
            ref_id = window._current_ref_id
            if ref_id is None or window._proceed_preparing:
                return
            review = window._model.identity_review(ref_id)
            row = window._model.row(ref_id)
            can_submit = window._model.can_submit_source(ref_id)
            start_fulltext_request = review is None and not can_submit
            replace_existing = start_fulltext_request and row.status == "fulltext"
            if review is not None:
                if not window._identity_review_allowed:
                    window._application_modal_warning(
                        labels.get(
                            "guided_fetch_operator_required_title",
                            "Human operator required",
                        ),
                        labels.get(
                            "guided_fetch_operator_required_text",
                            "A separately authenticated human operator must review this "
                            "identity decision.",
                        ),
                    )
                    return
                queue = queue_identity_review
            else:
                can_request = (
                    window._model.can_request_fulltext(
                        ref_id, replace_existing=True,
                        allow_flagged_no_text=True,
                    )
                    if replace_existing
                    else window._model.can_request_fulltext(
                        ref_id, allow_flagged_no_text=True,
                    )
                )
                if start_fulltext_request and not can_request:
                    window._application_modal_information(
                        labels.get("guided_fetch_no_action_title", "No Fetch action"),
                        labels.get(
                            "guided_fetch_no_action_text",
                            "Callimachus is not requesting a source for this reference.",
                        ),
                    )
                    return
                queue = queue_task_capture
            try:
                status = extension_status(service=window._browser_capture_service)
                extension_available = (
                    status.get("status") == "connected"
                    or status.get("extension_installed") is True
                )
                application = QtWidgets.QApplication.instance()
                run_key = os.path.normcase(str(Path(window._run_dir).resolve()))
                instructed_runs = application.property("guidedFetchChromeInstructedRuns") or []
                if extension_available and run_key not in instructed_runs:
                    if not window._confirm_chrome_launch(
                        replacing_source=review is None and window._has_existing_source(ref_id),
                    ):
                        return
                    application.setProperty(
                        "guidedFetchChromeInstructedRuns", [*instructed_runs, run_key],
                    )
                elif review is None and not window._confirm_source_replacement(ref_id):
                    return
                if window._current_ref_id != ref_id or window._proceed_preparing:
                    return
                if start_fulltext_request:
                    if replace_existing:
                        request_guided_fulltext(
                            window._run_dir, ref_id, replace_existing=True,
                        )
                    elif window._model.flagged_no_text_request_available(ref_id):
                        request_guided_fulltext(
                            window._run_dir, ref_id, allow_flagged_no_text=True,
                        )
                    else:
                        request_guided_fulltext(window._run_dir, ref_id)
                    window._refresh_inventory_preserving_navigation(
                        window._inventory_loader(window._run_dir)
                    )
                request = queue(
                    window._run_dir, ref_id, service=window._browser_capture_service,
                    navigation_url=window._model.browser_url(ref_id),
                )
                window._open_queued_browser_request(request, status=status)
            except Exception as exc:
                window._application_modal_warning(
                    labels.get("guided_fetch_browser_request_title", "Browser request"), str(exc)
                )

        def open_queued_browser_request(self, request, *, status):
            window = self._window
            labels = self._labels
            if not isinstance(request, dict) or not isinstance(request.get("request_id"), str):
                raise ValueError("browser capture request did not return a valid request id")
            if (
                status.get("host_registered") is False
                and status.get("extension_installed") is True
            ):
                window._install_browser_extension(
                    show_instructions=False,
                    repair_only=True,
                    after_install=lambda result: window._open_queued_browser_source(
                        request, status, result,
                    ),
                )
                return
            settings = QtCore.QSettings("Callimachus", "Callimachus")
            dont_ask = settings.value("browser_capture/dont_ask_again", False, type=bool)
            install = False
            if (
                status.get("status") != "connected"
                and status.get("extension_installed") is not True
                and not dont_ask
            ):
                box = QtWidgets.QMessageBox(window)
                box.setIcon(QtWidgets.QMessageBox.Icon.Information)
                box.setWindowTitle(labels["guided_fetch_extension_prompt_title"])
                box.setText(labels["guided_fetch_extension_prompt"])
                yes = box.addButton(
                    labels["guided_fetch_extension_install_yes"],
                    QtWidgets.QMessageBox.ButtonRole.AcceptRole,
                )
                no = box.addButton(
                    labels["guided_fetch_extension_install_no"],
                    QtWidgets.QMessageBox.ButtonRole.RejectRole,
                )
                dont = box.addButton(
                    labels["guided_fetch_extension_dont_ask"],
                    QtWidgets.QMessageBox.ButtonRole.ActionRole,
                )
                window._prepare_browser_modal(box)
                box.exec()
                clicked = box.clickedButton()
                box.deleteLater()
                if clicked is yes:
                    install = True
                elif clicked is dont:
                    settings.setValue("browser_capture/dont_ask_again", True)
                elif clicked is not no:
                    return
            if install:
                window._install_browser_extension(
                    show_instructions=True,
                    after_install=lambda result: window._open_queued_browser_source(
                        request, status, result,
                    ),
                )
                return
            window._open_queued_browser_source(request, status, None)

        def open_queued_browser_source(self, request, fallback_status, install_result):
            window = self._window
            labels = self._labels
            if (
                isinstance(install_result, Mapping)
                and install_result.get("registered") is not True
            ):
                window.statusBar().showMessage(
                    labels["guided_fetch_extension_registration_failed"], 10_000,
                )
                return
            if isinstance(install_result, Mapping) and install_result.get("install_reason") in {
                "cancelled", "permission_denied", "failed", "authorization_unavailable", "authorization_failed",
            }:
                return
            if (
                isinstance(install_result, Mapping)
                and install_result.get("opened") is not True
                and install_result.get("extension_installed") is not True
            ):
                return
            try:
                status = fallback_status
                if isinstance(install_result, Mapping):
                    status = window._refresh_browser_extension_status() or fallback_status
                    if status.get("host_registered") is not True:
                        window.statusBar().showMessage(
                            labels["guided_fetch_extension_registration_failed"], 10_000,
                        )
                        return
                extension_available = (
                    status.get("status") == "connected"
                    or status.get("extension_installed") is True
                )
                open_outcome = open_task_source(
                    request["request_id"], service=window._browser_capture_service,
                )
                if isinstance(open_outcome, Mapping) and open_outcome.get("opened") is False:
                    raise RuntimeError(labels.get(
                        "guided_fetch_chrome_not_opened",
                        "Google Chrome did not open the Guided fetch source.",
                    ))
                window._begin_extension_status_ack_wait()
                window.statusBar().showMessage(
                    labels["guided_fetch_capture_opened" if extension_available else "guided_fetch_article_opened"],
                    10_000,
                )
            except Exception as exc:
                window._set_extension_status_failure(
                    "guided_fetch_connection_open_failed_detail", exc,
                )
                window._application_modal_warning(
                    labels.get(
                        "guided_fetch_browser_not_opened_title",
                        "Browser could not be opened",
                    ),
                    str(exc),
                )

        def is_current_guided_fetch_link(self, status):
            window = self._window
            if (
                not isinstance(status, Mapping)
                or status.get("status") != "connected"
                or status.get("host_registered") is not True
            ):
                return False
            proof = status.get("guided_fetch")
            if (
                not isinstance(proof, Mapping)
                or proof.get("linked") is not True
                or proof.get("session_id") != window._guided_session_id
            ):
                return False
            run_dir = proof.get("run_dir")
            if not isinstance(run_dir, str) or not run_dir.strip():
                return False
            try:
                proof_run = Path(run_dir).expanduser()
                if not proof_run.is_absolute():
                    return False
                expected_run = os.path.normcase(
                    str(Path(window._run_dir).expanduser().resolve())
                )
                proven_run = os.path.normcase(
                    str(proof_run.resolve())
                )
            except (OSError, RuntimeError, TypeError, ValueError):
                return False
            return proven_run == expected_run

    return OpenSourceUploadDropController
