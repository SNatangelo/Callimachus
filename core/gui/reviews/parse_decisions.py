# core/gui/reviews/parse_decisions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Drafts, split-source actions, action selection and the Resume submission."""
from __future__ import annotations

from typing import Any, Mapping


def make_decision_controller(QtWidgets, labels, review_text, on_split_source, list_split_sources, answer_task, skip_remaining, on_complete):
    """Return the decisions section controller class bound to one dialog's inputs."""

    class DecisionController:
        """Drafts, split-source actions, action selection and the Resume submission.

        State stays on the window.
        """

        def __init__(self, window):
            self.window = window

        def _remember_draft(self):
            window = self.window
            task = window._current
            if task is None or window._task_status(task) != "pending":
                return
            task_id = str(task["task_id"])
            candidate = window._candidate_group.checkedButton() if window._candidate_group else None
            draft = {
                "target_sha256": task.get("target_sha256"),
                "action": window._selected_action(),
                "candidate_id": candidate.property("candidate_id") if candidate else None,
                "fields": {key: field.text() for key, field in window._fields.items()},
                "source_texts": [field.toPlainText() for field in window._source_fields],
            }
            default_action = {
                "citation_reference_review": "select_reference",
                "reference_claim_review": "select_claim",
                "reference_identity_review": "correct_identity",
            }.get(task.get("review_kind"))
            changed = (
                draft["action"] != default_action or draft["candidate_id"] is not None
                or any(draft["fields"].values()) or any(draft["source_texts"])
                or len(draft["source_texts"]) > 2
            )
            if changed:
                window._drafts[task_id] = draft
            else:
                window._drafts.pop(task_id, None)
            index = next((i for i, item in enumerate(window._tasks)
                          if item["task_id"] == task_id), None)
            if index is not None:
                window._refresh_tab(index)
            window._refresh_overview_cards(task_id)
            window._update_review_status()

        def _restore_draft(self, task: Mapping[str, Any]):
            window = self.window
            draft = window._drafts.get(str(task["task_id"]))
            if draft is None or draft["target_sha256"] != task.get("target_sha256"):
                return
            button = window._action_buttons.get(draft["action"])
            if button is not None:
                button.setChecked(True)
            if window._candidate_group is not None:
                for candidate in window._candidate_group.buttons():
                    if candidate.property("candidate_id") == draft["candidate_id"]:
                        candidate.setChecked(True)
                        break
            for key, value in draft["fields"].items():
                if key in window._fields:
                    window._fields[key].setText(value)
            if window._source_box is not None:
                while len(window._source_fields) < len(draft["source_texts"]):
                    window._add_source_field()
                for field, value in zip(window._source_fields, draft["source_texts"]):
                    field.setPlainText(value)

        def _split_assignment_source(self):
            window = self.window
            task = window._current
            if not isinstance(task, Mapping) or not window._current_is_pending:
                return
            window._remember_draft()
            kind = task.get("review_kind")
            if kind == "reference_claim_review":
                ref_id = task.get("ref_id")
                origin = "orphan_reference_claim_review"
            else:
                candidate = window._candidate_group.checkedButton() if window._candidate_group else None
                ref_id = candidate.property("candidate_id") if candidate is not None else None
                origin = "orphan_citation_reference_review"
            if not ref_id:
                window._set_status((review_text or {}).get("split_source_select", "Select a source to split."))
                return
            on_split_source(str(ref_id), origin, str(task["task_id"]))

        def _split_any_source(self):
            window = self.window
            task = window._current
            if not isinstance(task, Mapping) or not window._current_is_pending:
                return
            window._remember_draft()
            try:
                sources = list_split_sources()
                if not sources:
                    raise ValueError((review_text or {}).get("split_source_select", "No sources are available."))
                labels_by_index = [str(item["label"]) for item in sources]
                selected, accepted = QtWidgets.QInputDialog.getItem(
                    window, (review_text or {}).get("split_source", "Split source"),
                    (review_text or {}).get("split_source_all", "All sources…"), labels_by_index, 0, False,
                )
                if accepted:
                    index = labels_by_index.index(selected)
                    on_split_source(str(sources[index]["id"]), "orphan_citation_reference_review", str(task["task_id"]))
            except (OSError, RuntimeError, ValueError, KeyError) as exc:
                window._set_status(str(exc))

        def _action_changed(self, *_args):
            window = self.window
            action = window._selected_action()
            if window._candidate_container is not None:
                # The candidate cards remain available so choosing one after
                # "Keep unresolved" naturally returns to assignment mode.
                window._candidate_container.setEnabled(True)
                if action == "keep_unresolved" and window._candidate_group is not None:
                    selected = window._candidate_group.checkedButton()
                    if selected is not None:
                        window._candidate_group.setExclusive(False)
                        selected.setChecked(False)
                        window._candidate_group.setExclusive(True)
            if window._source_box is not None:
                window._source_box.setVisible(action == "split_sources")
            if "title" in window._fields:
                window._fields["title"].setEnabled(action == "correct_identity")
                window._fields["doi"].setEnabled(action == "correct_identity")
            window._remember_draft()

        def _selected_action(self) -> str | None:
            window = self.window
            button = window._action_group.checkedButton() if window._action_group else None
            return button.property("action") if button is not None else None

        def _candidate_selected(self, *_args):
            window = self.window
            if window._candidate_target_field == "ref_id":
                action = "select_reference"
            else:
                action = "select_claim"
            button = window._action_buttons.get(action)
            if button is not None:
                button.setChecked(True)
            window._remember_draft()

        def _resume(self):
            window = self.window
            window._remember_draft()
            pending = [
                task for task in window._tasks
                if window._task_status(task) == "pending"
            ]
            submissions = []
            unresolved = []
            for task in pending:
                task_id = str(task.get("task_id") or "")
                draft = window._drafts.get(task_id)
                if (
                    not task_id or draft is None
                    or draft.get("target_sha256") != task.get("target_sha256")
                ):
                    unresolved.append(task)
                    continue
                payload = window._draft_payload(task, draft)
                if payload is None:
                    unresolved.append(task)
                else:
                    submissions.append((task_id, payload))
            explicit_unresolved = [
                (task_id, payload) for task_id, payload in submissions
                if payload.get("action") in {"keep_unresolved", "keep_ambiguous"}
            ]
            missing = unresolved
            if unresolved or explicit_unresolved:
                reply = QtWidgets.QMessageBox.question(
                    window, labels["resume"],
                    labels["skip_confirm"].format(
                        count=len(missing) + len(explicit_unresolved)
                    ),
                    QtWidgets.QMessageBox.StandardButton.Yes
                    | QtWidgets.QMessageBox.StandardButton.Cancel,
                    QtWidgets.QMessageBox.StandardButton.Cancel,
                )
                if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                    return
            window._set_resume_ready(False)
            try:
                for task_id, payload in submissions:
                    answer_task(task_id, payload)
                    window._drafts.pop(task_id, None)
                if missing:
                    skip_remaining()
            except Exception as exc:
                window._status_after_load = (
                    labels["submit_error"].format(reason=exc), "error",
                )
                window._refresh_after_answer = True
                window._load()
                return
            try:
                on_complete()
            except Exception as exc:
                window._status_after_load = (
                    labels["error"].format(reason=exc), "error",
                )
                window._refresh_after_answer = True
                window._load()

    return DecisionController
