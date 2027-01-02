# core/gui/reviews/parse_tasks.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Task projection: choice state, labels, raw targets, saved-answer text and draft payloads."""
from __future__ import annotations

from typing import Any, Mapping


def make_task_controller(labels):
    """Return the tasks section controller class bound to one dialog's inputs."""

    class TaskController:
        """Task projection: choice state, labels, raw targets, saved-answer text and draft payloads.

        State stays on the window.
        """

        def __init__(self, window):
            self.window = window

        def _task_choice_state(self, task: Mapping[str, Any]) -> str:
            window = self.window
            task_id = str(task.get("task_id") or "")
            target_hash = task.get("target_sha256")
            if window._task_status(task) == "answered":
                answer = task.get("answer")
                if not isinstance(answer, Mapping):
                    return "unknown"
                action = answer.get("action")
                if (
                    not isinstance(target_hash, str) or not target_hash
                    or answer.get("target_sha256") != target_hash
                ):
                    return "unknown"
                if action == "skip_review":
                    return (
                        "unresolved"
                        if isinstance(answer.get("reason"), str)
                        and answer["reason"].strip()
                        else "unknown"
                    )
                draft = {
                    "target_sha256": answer.get("target_sha256"),
                    "action": action,
                    "candidate_id": answer.get(
                        "ref_id" if action == "select_reference"
                        else "claim_id" if action == "select_claim" else ""
                    ),
                    "fields": {
                        key: answer.get(key) for key in ("title", "doi", "reason")
                    },
                    "source_texts": answer.get("source_texts"),
                }
                if window._draft_payload(task, draft) is None:
                    return "unknown"
                if action in {"keep_unresolved", "keep_ambiguous"}:
                    return "unresolved"
                return "selected"
            if window._task_status(task) != "pending":
                return "unknown"
            draft = window._drafts.get(task_id)
            if draft is None or not isinstance(target_hash, str) or not target_hash:
                return "pending"
            if draft.get("target_sha256") != target_hash:
                return "pending"
            payload = window._draft_payload(task, draft)
            if payload is None:
                return "pending"
            if payload.get("action") in {"keep_unresolved", "keep_ambiguous"}:
                return "unresolved"
            return "selected"

        def _task_state(self, task: Mapping[str, Any]) -> str:
            """decided = saved choice, draft = unsaved choice, else pending."""
            window = self.window
            if window._task_choice_state(task) in {"selected", "unresolved"}:
                return (
                    "decided" if window._task_status(task) == "answered" else "draft"
                )
            return "pending"

        def _task_states(self) -> list[str]:
            """Per task, in tab order: ``decided``, ``draft`` or ``pending``."""
            window = self.window
            return [window._task_state(task) for task in window._tasks]

        def _task_name(self, task: Mapping[str, Any], index: int | None) -> str:
            kinds = {
                "citation_reference_review": "kind_citation",
                "reference_claim_review": "kind_inverse",
                "footnote_source_review": "kind_footnote",
                "reference_identity_review": "kind_identity",
            }
            kind = labels.get(kinds.get(str(task.get("review_kind")), "task"), labels["task"])
            number = task.get("ref_number", task.get("note_number"))
            suffix = f" [{number}]" if number is not None else ""
            return f"{kind}{suffix}" if index is None else f"{index}. {kind}{suffix}"

        def _task_type_label(self, task: Mapping[str, Any]) -> str:
            kind = task.get("review_kind")
            if kind == "citation_reference_review":
                marker = task.get("marker_raw")
                text = labels["tab_citation"]
                if isinstance(marker, str) and marker.strip():
                    marker = " ".join(marker.split())
                    if len(marker) > 24:
                        marker = marker[:23].rstrip() + "…"
                    text += f" {marker}"
                return text
            if kind == "reference_claim_review":
                number = task.get("ref_number")
                suffix = f" [{number}]" if number is not None else ""
                return labels["tab_source"] + suffix
            if kind == "footnote_source_review":
                number = task.get("note_number")
                suffix = f" {number}" if number is not None else ""
                return labels["tab_note"] + suffix
            if kind == "reference_identity_review":
                return labels["tab_identity"]
            return labels["task"]

        def _task_label(self, task: Mapping[str, Any], index: int) -> str:
            window = self.window
            return f"{index} · {window._task_type_label(task)}"

        def _task_tooltip(self, task: Mapping[str, Any]) -> str:
            window = self.window
            choice_state = window._task_choice_state(task)
            if choice_state == "unknown":
                status = labels["task_status_unknown"]
            elif window._task_status(task) == "answered":
                status = labels["saved"]
            elif str(task.get("task_id") or "") in window._drafts:
                status = labels["draft"]
            else:
                status = labels["pending"]
            return f"{status} · {window._raw_target(task)}"

        def _raw_target(self, task: Mapping[str, Any]) -> str:
            window = self.window
            kind = task.get("review_kind")
            if kind == "citation_reference_review":
                return labels["citation_target"].format(
                    marker=(window._recorded_text(task, "marker_raw")
                            or labels["missing_citation_marker"]),
                    claim=(window._recorded_text(task, "claim_text")
                           or labels["missing_claim_text"]),
                )
            if kind == "reference_claim_review":
                return labels["reference_target"].format(
                    number=task.get("ref_number", "?"),
                    entry=(window._recorded_text(task, "raw_entry", "title")
                           or labels["missing_reference_text"]),
                )
            if kind == "footnote_source_review":
                return labels["note_target"].format(
                    number=task.get("note_number", "?"),
                    note=(window._recorded_text(task, "raw_note")
                          or labels["missing_footnote_text"]),
                )
            return labels["identity_target"].format(
                number=task.get("ref_number", "?"),
                title=(window._recorded_text(task, "raw_entry", "title")
                       or labels["missing_reference_text"]),
            )

        def _candidate_display_text(
            self, candidate: Mapping[str, Any], identifier: str,
        ) -> str:
            window = self.window
            label = window._recorded_text(candidate, "label")
            if label is not None and label != identifier:
                return label
            return (
                window._recorded_text(candidate, "raw_entry", "claim_text", "title")
                or labels["missing_candidate_text"]
            )

        def _saved_answer_summary(self, task: Mapping[str, Any]) -> str:
            window = self.window
            answer = task.get("answer")
            if not isinstance(answer, Mapping):
                answer = {}
            action = str(answer.get("action") or "")
            action_label = labels.get(action, action or labels["saved_answer"])
            lines = [f"{labels['selected_by_user']}: {action_label}"]
            selected_key = (
                "ref_id" if action == "select_reference"
                else "claim_id" if action == "select_claim" else None
            )
            selected_id = answer.get(selected_key) if selected_key else None
            if selected_id:
                candidate = next((
                    item for item in task.get("candidates") or ()
                    if isinstance(item, dict) and item.get("id") == selected_id
                ), None)
                lines.append(
                    window._candidate_display_text(candidate, str(selected_id))
                    if candidate else labels["missing_candidate_text"]
                )
            source_texts = answer.get("source_texts")
            if isinstance(source_texts, list):
                lines.append(labels["saved_source_count"].format(count=len(source_texts)))
            for key, label_key in (("title", "title_field"), ("doi", "doi_field")):
                value = answer.get(key)
                if value:
                    lines.append(f"{labels[label_key]}: {value}")
            reason = answer.get("reason")
            if reason:
                lines.append(f"{labels['reason']}: {reason}")
            return "\n".join(lines)

        def _draft_payload(
            self, task: Mapping[str, Any], draft: Mapping[str, Any],
        ) -> dict[str, Any] | None:
            action = draft.get("action")
            kind = task.get("review_kind")
            if action == "keep_unresolved" and kind in {
                "citation_reference_review", "reference_claim_review",
            }:
                pass
            elif action == "keep_ambiguous" and kind in {
                "footnote_source_review", "reference_identity_review",
            }:
                pass
            elif kind == "citation_reference_review" and action == "select_reference":
                candidate_id = draft.get("candidate_id")
                if not any(
                    isinstance(candidate, Mapping)
                    and candidate.get("id") == candidate_id
                    for candidate in task.get("candidates") or ()
                ):
                    return None
            elif kind == "reference_claim_review" and action == "select_claim":
                candidate_id = draft.get("candidate_id")
                if not any(
                    isinstance(candidate, Mapping)
                    and candidate.get("id") == candidate_id
                    for candidate in task.get("candidates") or ()
                ):
                    return None
            elif kind == "footnote_source_review" and action == "no_sources":
                pass
            elif kind == "footnote_source_review" and action == "split_sources":
                source_texts = draft.get("source_texts")
                if (
                    not isinstance(source_texts, list)
                    or len(source_texts) < 2
                    or any(not isinstance(value, str) or not value.strip() for value in source_texts)
                ):
                    return None
            elif kind == "reference_identity_review" and action == "correct_identity":
                fields = draft.get("fields")
                if not isinstance(fields, Mapping) or not (
                    str(fields.get("title") or "").strip()
                    or str(fields.get("doi") or "").strip()
                ):
                    return None
            else:
                return None

            fields = draft.get("fields")
            if not isinstance(fields, Mapping):
                fields = {}
            payload: dict[str, Any] = {
                "action": action,
                "target_sha256": task.get("target_sha256"),
                "reason": str(fields.get("reason") or "").strip(),
            }
            if action == "select_reference":
                payload["ref_id"] = draft.get("candidate_id")
            elif action == "select_claim":
                payload["claim_id"] = draft.get("candidate_id")
            elif action == "split_sources":
                payload["source_texts"] = list(draft["source_texts"])
            elif action == "correct_identity":
                title = str(fields.get("title") or "").strip()
                doi = str(fields.get("doi") or "").strip()
                payload.update(title=title or None, doi=doi or None)
            return payload

    return TaskController
