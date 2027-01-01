# core/gui/guided/answer_withdrawal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch action that takes back a recorded answer (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=None)
def build_answer_withdrawal_controller():
    class AnswerWithdrawalController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def recorded_answer(self, ref_id: str | None):
            """The answer the button would take back, or None."""
            window = self._window
            if window._withdraw_answer is None or not ref_id or ref_id in window._queued_sources:
                return None
            return (window._model.entry(ref_id).get("fetch") or {}).get("recorded_answer")

        def update_button(self, ref_id: str):
            window = self._window
            window.withdraw_answer_button.setVisible(self.recorded_answer(ref_id) is not None)
            window.withdraw_answer_button.setEnabled(
                window._source_mutation_for_ref(ref_id) is None
                and not window._identity_operation_busy()
                and not window._proceed_preparing
            )

        def withdraw_clicked(self):
            window = self._window
            labels = self._labels
            ref_id = window._current_ref_id
            answer = self.recorded_answer(ref_id)
            if answer is None:
                return
            question = labels["guided_fetch_withdraw_answer_question"]
            if answer["reference_count"] > 1:
                question += "\n\n" + labels["guided_fetch_withdraw_answer_group"].format(
                    count=answer["reference_count"]
                )
            if not window._application_modal_question(
                labels["guided_fetch_withdraw_answer"], question
            ):
                return
            # The dialog runs the event loop: the row may have changed under it.
            if (
                self.recorded_answer(ref_id) != answer
                or window._source_mutation_for_ref(ref_id) is not None
                or window._identity_operation_busy()
                or window._proceed_preparing
            ):
                window.statusBar().showMessage(
                    labels["guided_fetch_withdraw_answer_changed"], 10_000
                )
                return
            window._next_source_mutation_id += 1
            window._source_mutation_queue.append({
                "request_id": window._next_source_mutation_id,
                "action": "withdraw", "ref_id": ref_id,
                "task_id": answer["task_id"],
                "task_generation": answer["task_generation"],
            })
            window._start_next_source_mutation()
            window._refresh_source_mutation_ui()

        def withdrawal_finished(self, outcome):
            window = self._window
            labels = self._labels
            if outcome.get("inventory") is not None:
                window._refresh_inventory_preserving_navigation(outcome["inventory"])
            else:
                window._library_inventory_refresh_pending = True
            error = outcome.get("error")
            if error is not None:
                reason = error.partition(": ")[2] or error
                if outcome.get("withdrawal_unconfirmed"):
                    window._application_modal_warning(
                        labels["guided_fetch_withdraw_answer"],
                        labels["guided_fetch_withdraw_answer_unconfirmed"].format(error=reason),
                    )
                    return
                window._application_modal_critical(
                    labels["guided_fetch_withdraw_answer_failed"], reason
                )
                return
            done = labels["guided_fetch_withdraw_answer_done"]
            window.statusBar().showMessage(done, 10_000)
            notes = []
            if outcome.get("draft_error"):
                notes.append(labels["guided_fetch_withdraw_answer_draft_left"].format(
                    error=outcome["draft_error"]
                ))
            for folder, names, unchecked in outcome.get("resume_checks", ()):
                if names:
                    notes.append(labels["guided_fetch_withdraw_answer_resume_files"].format(
                        folder=folder, files=", ".join(names)
                    ))
                if unchecked:
                    notes.append(
                        labels["guided_fetch_withdraw_answer_resume_unchecked"].format(folder=folder)
                    )
            if notes:
                window._application_modal_warning(
                    labels["guided_fetch_withdraw_answer"], "\n\n".join([done, *notes]),
                )

    return AnswerWithdrawalController
