# core/gui/guided/footer_proceed.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch footer and proceed flow (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=None)
def build_footer_proceed_controller(QtCore, QtWidgets, ProceedWorker):
    class FooterProceedController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def schedule_pending_proceed_resume(self):
            window = self._window
            if (
                not window._pending_proceed_after_library_refresh
                or window._pending_proceed_resume_scheduled
                or window._library_refresh_closing
                or window._source_mutation_close_when_finished
                or window._source_stage_busy()
            ):
                return
            window._pending_proceed_resume_scheduled = True
            QtCore.QTimer.singleShot(0, window, window._resume_pending_proceed)

        def resume_pending_proceed(self):
            window = self._window
            window._pending_proceed_resume_scheduled = False
            if (
                not window._pending_proceed_after_library_refresh
                or window._library_refresh_closing
                or window._source_mutation_close_when_finished
                or window._proceed_preparing
                or window._proceed_thread is not None
                or window._ocr_thread is not None
                or window._preflight_busy()
                or window._identity_operation_busy()
                or window._source_stage_busy()
                or not window.isEnabled()
                or QtWidgets.QApplication.activeModalWidget() is not None
            ):
                return
            window._pending_proceed_after_library_refresh = False
            window._proceed_clicked()

        def update_proceed_button(self):
            window = self._window
            labels = self._labels
            pending = window._pending_identity_reviews()
            source_mutation_blocks_proceed = (
                window._source_stage_busy()
                and not window._background_library_refresh_only()
            ) or window._pending_proceed_after_library_refresh
            window.proceed_button.setEnabled(
                not window._proceed_preparing
                and window._ocr_thread is None
                and not window._preflight_busy()
                and not window._identity_operation_busy()
                and not source_mutation_blocks_proceed
                and not pending
            )
            ocr_count = len(window._ocr_jobs())
            if ocr_count:
                window.proceed_button.setText(labels["ocr_skip_button"])
            else:
                window.proceed_button.setText(labels["guided_fetch_continue"])
            blocked_explanation = ""
            if not pending:
                window.proceed_button.setToolTip(labels["guided_fetch_continue_tooltip"])
            else:
                numbers = ", ".join(
                    f"[{number}]" if number is not None else f"[{ref_id}]"
                    for ref_id, number, _review in pending
                )
                blocked_explanation = labels[
                    "guided_fetch_sources_need_extension_decision"
                ].format(numbers=numbers)
                window.proceed_button.setToolTip(blocked_explanation)
            window.proceed_guidance.setText(blocked_explanation)
            window.proceed_guidance.setVisible(bool(blocked_explanation))
            window._update_partial_report_button()

        def invoke_proceed(self, *, skip_remaining_confirmed: bool = False):
            window = self._window
            labels = self._labels
            if (
                window._proceed_preparing or window._proceed_thread is not None
                or window._source_stage_busy()
            ):
                return False
            if skip_remaining_confirmed and window._prepare_proceed is None:
                window._application_modal_critical(
                    labels.get("guided_fetch_proceed_failed_title", "Unable to proceed"),
                    labels.get(
                        "guided_fetch_proceed_skip_not_saved",
                        "The confirmed skip decision cannot be saved by this Guided fetch window. "
                        "Close and reopen it with the current desktop launcher.",
                    ),
                )
                return False
            window._proceed_preparing = True
            window._update_partial_report_button()
            for widget in (
                window.open_in_browser_button,
                window.open_in_system_browser_button,
                window.upload_source_button,
                window.install_extension_button,
                window.discard_source_button,
                window.withdraw_answer_button,
                window.ocr_button,
                window.proceed_button,
            ):
                widget.setEnabled(False)
            if window._prepare_proceed is None:
                return window._finish_proceed()
            window.statusBar().showMessage(
                labels.get(
                    "guided_fetch_proceed_preparing",
                    "Preparing Fetch continuation. You can keep navigating.",
                ), 0
            )
            thread = QtCore.QThread(window)
            worker = ProceedWorker(
                window._prepare_proceed,
                skip_remaining_confirmed=skip_remaining_confirmed,
            )
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            window._connect_gui_signal(worker.finished, window._proceed_worker_finished)
            worker.finished.connect(thread.quit)
            window._connect_gui_signal(thread.finished, window._proceed_thread_finished)
            thread.finished.connect(worker.deleteLater)
            window._proceed_thread = thread
            window._proceed_worker = worker
            thread.start()
            return True

        def proceed_thread_finished(self):
            window = self._window
            labels = self._labels
            window._join_worker_thread(window._proceed_thread)
            outcome = window._proceed_outcome
            window._proceed_thread = None
            window._proceed_worker = None
            window._proceed_outcome = None
            window.statusBar().clearMessage()
            if not isinstance(outcome, dict) or outcome.get("error") is not None:
                window._proceed_preparing = False
                window._selected(preserve_tab=True)
                window._update_ocr_button()
                window._update_proceed_button()
                error = (
                    outcome.get("error") if isinstance(outcome, dict)
                    else labels.get(
                        "guided_fetch_proceed_no_result",
                        "Proceed preparation did not return a result.",
                    )
                )
                window._application_modal_critical(
                    labels.get("guided_fetch_proceed_failed_title", "Unable to proceed"), str(error)
                )
                return
            window._finish_proceed()

        def proceed_worker_finished(self, outcome):
            window = self._window
            window._proceed_outcome = outcome

        def finish_proceed(self):
            window = self._window
            labels = self._labels
            window.statusBar().clearMessage()
            try:
                result = window._proceed()
            except Exception as exc:
                window._proceed_preparing = False
                window._selected(preserve_tab=True)
                window._update_ocr_button()
                window._update_proceed_button()
                window._application_modal_critical(
                    labels.get("guided_fetch_proceed_failed_title", "Unable to proceed"), str(exc)
                )
                return False
            if isinstance(result, dict) and result.get("proceeded") is False:
                window._proceed_preparing = False
                window._selected(preserve_tab=True)
                window._update_ocr_button()
                window._update_proceed_button()
                window._application_modal_critical(
                    labels.get("guided_fetch_proceed_failed_title", "Unable to proceed"),
                    labels.get(
                        "guided_fetch_proceed_not_admitted",
                        "Guided fetch did not admit its staged answers.",
                    ),
                )
                return False
            window._browser_capture_completion_pending = bool(
                window._browser_capture_ids_by_ref
            )
            if window._browser_capture_completion_pending:
                window._proceed_preparing = True
                window._update_proceed_button()
                window._retry_browser_capture_completion()
                return True
            window.close()
            return True

        def proceed_clicked(self):
            window = self._window
            labels = self._labels
            if (
                window._proceed_preparing
                or window._ocr_thread is not None
                or window._preflight_busy()
                or window._identity_operation_busy()
            ):
                return
            if window._source_stage_busy():
                if (
                    window._background_library_refresh_only()
                    and not window._pending_proceed_after_library_refresh
                ):
                    window._pending_proceed_after_library_refresh = True
                    request = window._source_mutation_active_request
                    if request is not None:
                        request["reload_inventory"] = True
                    window.statusBar().showMessage(
                        labels.get(
                            "guided_fetch_proceed_after_refresh",
                            "Finishing the current source refresh before proceeding.",
                        ),
                        10_000,
                    )
                    window._update_proceed_button()
                return
            window._pending_proceed_after_library_refresh = False
            window._pending_proceed_resume_scheduled = False
            pending_reviews = window._pending_identity_reviews()
            if pending_reviews:
                source_numbers = ", ".join(
                    f"[{number}]" if number is not None else f"[{ref_id}]"
                    for ref_id, number, _review in pending_reviews
                )
                window._application_modal_warning(
                    labels.get(
                        "guided_fetch_proceed_identity_title", "Identity review required"
                    ),
                    labels.get(
                        "guided_fetch_proceed_identity_text",
                        "Complete the pending identity decisions for sources {numbers} in the "
                        "browser extension before proceeding.",
                    ).format(numbers=source_numbers),
                )
                return
            all_fetch_answers_staged = all(
                not window._model.can_submit_source(row.ref_id)
                or row.ref_id in window._queued_sources
                for row in window._model.rows()
            )
            manual_work_resolved = (
                all_fetch_answers_staged
                and not window._ocr_jobs()
                and not pending_reviews
            )
            ocr_count = len(window._ocr_jobs())
            question = labels.get(
                "guided_fetch_proceed_short",
                "Continue with the available sources? Remaining sources and unresolved "
                "identities will stay unverified.",
            )
            if ocr_count:
                note = labels["ocr_skip_note_one" if ocr_count == 1 else "ocr_skip_note"]
                question += "\n\n" + note.format(count=ocr_count)
            confirmed_skip_remaining = False
            if not manual_work_resolved and not window._application_modal_question(
                labels["guided_fetch_proceed_dialog_title"], question
            ):
                window._update_proceed_button()
                return
            if not manual_work_resolved:
                confirmed_skip_remaining = True
            if (
                window._proceed_preparing
                or window._ocr_thread is not None
                or window._preflight_busy()
                or window._identity_operation_busy()
                or window._source_stage_busy()
            ):
                window._update_proceed_button()
                window.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_proceed_check_started",
                        "A source check started while the confirmation was open. Finish or "
                        "cancel it before continuing.",
                    ),
                    10_000,
                )
                return
            invoked = window._invoke_proceed(
                skip_remaining_confirmed=confirmed_skip_remaining,
            )
            if invoked is False:
                window._update_proceed_button()

    return FooterProceedController
