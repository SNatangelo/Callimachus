# core/gui/parse_review.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional PySide6 dialog for explicit, closed-choice manual Parse reviews.

The dialog owns presentation only. Callers provide durable task loading,
validated answer admission, and the continuation action.
"""
from __future__ import annotations

import html  # noqa: F401 - name this module has always exposed

from typing import Any, Callable, Mapping

from ..presentation.desktop_layout import stylesheet as atlante_stylesheet  # noqa: F401 - name this module has always exposed
from .parse_widgets import make_review_widgets
from .parse_tasks import make_task_controller
from .parse_decisions import make_decision_controller
from .parse_detail import make_detail_controller
from .parse_overview import make_overview_controller
from .parse_navigation import make_navigation_controller
from .parse_layout import make_layout_controller
from .parse_loading import make_loading_controller, make_load_task
from .parse_build import make_build_controller
from .parse_theme import make_theme_controller


_TEXT = {
    "title": "Callimachus: Parse review",
    "loading": "Loading pending Parse reviews…",
    "load_error": "Could not load pending reviews: {reason}",
    "refresh": "Retry",
    "empty": "No pending Parse reviews.",
    "task": "Review task",
    "target": "Raw target",
    "choice": "Choose an action",
    "candidate": "Choose a candidate",
    "reason": "Optional note",
    "resume": "Resume analysis",
    "close": "Review later",
    "close_tip": "Hide this window and leave analysis paused. Your selections stay in this app session until you resume.",
    "skip_confirm": "Reviews without a choice: {count}. They stay unresolved and the analysis resumes.",
    "submit_error": "Could not submit the Parse review decisions: {reason}",
    "error": "Could not resume analysis: {reason}",
    "refresh_error": "Decisions were recorded, but pending reviews could not be refreshed: {reason}",
    "kind_citation": "Citation to reference",
    "kind_inverse": "Reference to claim",
    "kind_footnote": "Footnote sources",
    "kind_identity": "Reference identity",
    "saved": "Saved",
    "saved_answer": "Saved decision",
    "selected_by_user": "Selected by user",
    "saved_source_count": "{count} exact source texts recorded",
    "original_title": "Original title",
    "original_doi": "Original DOI",
    "claim_text": "Cited claim",
    "missing_claim_text": "Claim text is unavailable.",
    "missing_reference_text": "Reference text is unavailable.",
    "missing_candidate_text": "Candidate source text is unavailable.",
    "missing_citation_marker": "Citation marker is unavailable.",
    "missing_footnote_text": "Footnote text is unavailable.",
    "select_reference": "Assign citation to this reference",
    "keep_unresolved": "Keep unresolved",
    "select_claim": "Assign reference to this claim",
    "no_sources": "Record that this note contains no sources",
    "split_sources": "Enter exact separate source texts",
    "keep_ambiguous": "Keep ambiguous",
    "correct_identity": "Correct reference identity",
    "correct_identity_effect": "Enter a title or DOI you can confirm.",
    "keep_ambiguous_effect": "The source continues uncorrected; the report records the uncertainty you kept.",
    "add_source": "Add source field",
    "remove_source": "Remove last source field",
    "title_field": "Correct title",
    "doi_field": "Correct DOI",
    "action_required": "Choose an action before submitting.",
    "candidate_required": "Choose a listed candidate or keep unresolved.",
    "source_required": "Enter at least two non-empty source texts.",
    "identity_required": "Enter a corrected title and/or DOI.",
    "identity_target": "Reference [{number}] · {title}",
    "citation_target": "Citation {marker} · claim {claim}",
    "reference_target": "Reference [{number}] · {entry}",
    "note_target": "Footnote {number} · {note}",
    "candidate_label": "{identifier} · {origin} · {score}",
    "exact_source_field": "Exact source text {number}",
    "review_progress": "Review {current} of {total}",
    "pending": "To review",
    "draft": "Unsaved selection",
    "ready_to_resume": "All decisions saved. Resume analysis when ready.",
    "choices_ready": "All reviews have a choice. Resume analysis to save them and continue.",
    "choices_pending": "{count} review(s) still need a choice. Resume analysis will ask before leaving them unresolved.",
    "guidance_citation": "Check the citation against the listed references. Select one reference, or leave the citation unresolved.",
    "guidance_inverse": "Check whether this reference supports one of the listed claims. Select one claim, or leave the reference unresolved.",
    "guidance_footnote": "Decide whether this footnote contains separate sources. If it does, enter each source exactly as written.",
    "guidance_identity": "Correct the reference title or DOI if you can confirm it, or keep the identity ambiguous.",
    "candidate_references": "References under consideration",
    "candidate_claims": "Claims under consideration",
    "candidate_option": "Option {number}",
    "overview_heading": "Review tasks",
    "back_to_list": "All reviews",
    "back_to_list_tip": "Return to the review list",
    "next_task": "Next",
    "next_task_tip": "Open the next review task",
    "task_selected": "Selected",
    "task_unresolved": "Unresolved",
    "task_status_unknown": "Saved decision needs review",
    "question_citation": "Which source is cited by this sentence?",
    "question_inverse": "Which sentence in the paper cites this reference?",
    "skip_review": "Skip as unresolved",
    "summary": "Summary",
    "filter_all": "All",
    "filter_pending": "To review",
    "filter_decided": "Decided",
    "list_all": "List all reviews",
    "previous_task": "Previous",
    "decided_subtitle": "{decided} of {total} decided",
    "progress_strip": "Review progress",
    "legend_saved": "{count} saved",
    "legend_unsaved": "{count} unsaved",
    "legend_pending": "{count} to review",
    "tab_citation": "Citation",
    "tab_source": "Source",
    "tab_note": "Note",
    "tab_identity": "Identity",
}


def create_parse_review_window(
    run_dir: str,
    *,
    load_tasks: Callable[[], list[dict[str, Any]]],
    answer_task: Callable[[str, dict[str, Any]], Any],
    skip_remaining: Callable[[], Any],
    on_complete: Callable[[], Any],
    on_dismiss: Callable[[], Any] | None = None,
    review_text: Mapping[str, str] | None = None,
    on_split_source: Callable[[str, str, str], Any] | None = None,
    list_split_sources: Callable[[], list[dict[str, str]]] | None = None,
):
    """Create a lazily loaded Parse review dialog; callbacks own all mutations.

    The task list is read when the dialog opens and again after each accepted
    answer. Candidate choices start unselected; the positive action is shown
    first for binary decisions. Closing releases the projected tasks and detail
    widgets so reopening re-reads current durable state.
    """
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ModuleNotFoundError as exc:
        if exc.name == "PySide6":
            raise RuntimeError("PySide6 is required for Parse review") from exc
        raise

    provided_text = {
        key.removeprefix("parse_review_"): value
        for key, value in (review_text or {}).items()
        if key.startswith("parse_review_")
    }
    if isinstance(review_text, Mapping) and isinstance(review_text.get("close"), str):
        provided_text["close"] = review_text["close"]
    labels = {**_TEXT, **provided_text}

    LoadTask = make_load_task(QtCore, load_tasks)
    OverviewTaskCard, CandidateRow, CitedPassage = make_review_widgets(QtCore, QtGui, QtWidgets)
    TaskController = make_task_controller(labels)
    DecisionController = make_decision_controller(QtWidgets, labels, review_text, on_split_source, list_split_sources, answer_task, skip_remaining, on_complete)
    DetailController = make_detail_controller(QtCore, QtWidgets, labels, review_text, on_split_source, list_split_sources, CandidateRow, CitedPassage)
    OverviewController = make_overview_controller(QtCore, QtGui, QtWidgets, labels, OverviewTaskCard)
    NavigationController = make_navigation_controller(QtCore, QtGui, labels)
    LayoutController = make_layout_controller(QtCore, QtWidgets)
    LoadingController = make_loading_controller(QtCore, labels, LoadTask)
    BuildController = make_build_controller(QtCore, QtGui, QtWidgets, labels)
    ThemeController = make_theme_controller(QtCore, QtGui, labels)

    class ParseReviewWindow(QtWidgets.QDialog):
        def __init__(self):
            super().__init__()
            self._tasks_ctl = TaskController(self)
            self._decisions_ctl = DecisionController(self)
            self._detail_ctl = DetailController(self)
            self._overview_ctl = OverviewController(self)
            self._navigation_ctl = NavigationController(self)
            self._layout_ctl = LayoutController(self)
            self._loading_ctl = LoadingController(self)
            self._build_ctl = BuildController(self)
            self._theme_ctl = ThemeController(self)
            # Standalone callers own the dialog lifecycle by default. The
            # desktop keeps it alive explicitly so Review later and title-bar
            # close preserve drafts for this app session.
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, True)
            self.setObjectName("parseReviewDialog")
            self.setWindowTitle(labels["title"])
            self.setMinimumSize(480, 430)
            self.resize(980, 680)
            self._run_dir = run_dir
            self._generation = 0
            self._open = False
            self._tasks: list[dict[str, Any]] = []
            self._current: dict[str, Any] | None = None
            self._refresh_after_answer = False
            self._next_task_id: str | None = None
            self._drafts: dict[str, dict[str, Any]] = {}
            self._status_after_load: tuple[str, str] | None = None
            self._compact_source_fit_pending = False
            self._compact_mode = self.width() < 760
            self._compact_detail_open = False
            self._compact_transition_target = False
            self._compact_animation = None
            self._overview_cards: list[Any] = []
            self._overview_focus_task_id: str | None = None
            self._overview_scroll_value = 0
            self._summary_open = False
            self._summary_filter = "all"
            self._list_filter: str | None = None
            self._tab_accent = "#175fe6"
            self._dot_icons: dict[tuple[str, str], Any] = {}
            self._build()
            self._pulse = QtCore.QTimer(self)
            self._pulse.setInterval(450)
            self._pulse.timeout.connect(self._pulse_loading)
            self._pulse_frame = 0

        def _build(self):
            return self._build_ctl._build()

        def eventFilter(self, watched, event):  # noqa: N802 - Qt API name
            if (
                watched is self.workspace
                and event.type() == QtCore.QEvent.Type.Resize
            ):
                if self._compact_animation is not None:
                    self._stop_compact_animation()
                    self._apply_workspace_mode()
                else:
                    self._workspace_resized()
            return super().eventFilter(watched, event)

        def _workspace_resized(self):
            return self._layout_ctl._workspace_resized()

        def _apply_workspace_mode(self):
            return self._layout_ctl._apply_workspace_mode()

        def _rebuild_overview(self):
            return self._overview_ctl._rebuild_overview()

        def _overview_layout_insert_card(self, card):
            return self._overview_ctl._overview_layout_insert_card(card)

        def _refresh_overview_card(self, card, task):
            return self._overview_ctl._refresh_overview_card(card, task)

        def _refresh_overview_cards(self, task_id: str | None=None):
            return self._overview_ctl._refresh_overview_cards(task_id)

        def _update_overview_selection(self):
            return self._overview_ctl._update_overview_selection()

        def _task_choice_state(self, task: Mapping[str, Any]) -> str:
            return self._tasks_ctl._task_choice_state(task)

        def _update_compact_navigation(self):
            return self._navigation_ctl._update_compact_navigation()

        def _open_compact_task(self, row: int):
            return self._navigation_ctl._open_compact_task(row)

        def _back_to_overview(self):
            return self._navigation_ctl._back_to_overview()

        def _next_task(self):
            return self._navigation_ctl._next_task()

        def _summary_visible(self) -> bool:
            return self._navigation_ctl._summary_visible()

        def _sync_wide_view(self):
            return self._navigation_ctl._sync_wide_view()

        def _fit_summary_button(self):
            return self._navigation_ctl._fit_summary_button()

        def _progress_strip_tooltip(self, index: int) -> str:
            return self._overview_ctl._progress_strip_tooltip(index)

        def _sync_progress_strip(self, states: list[str] | None=None):
            return self._overview_ctl._sync_progress_strip(states)

        def _update_view_chrome(self):
            return self._navigation_ctl._update_view_chrome()

        def _summary_clicked(self):
            return self._navigation_ctl._summary_clicked()

        def _open_summary(self):
            return self._navigation_ctl._open_summary()

        def _open_task_index(self, index: int):
            return self._navigation_ctl._open_task_index(index)

        def _tab_clicked(self, index: int):
            return self._navigation_ctl._tab_clicked(index)

        def _previous_task(self):
            return self._navigation_ctl._previous_task()

        def _next_open_task(self):
            return self._navigation_ctl._next_open_task()

        def _install_navigation_shortcuts(self):
            return self._navigation_ctl._install_navigation_shortcuts()

        def _cycle_view(self, step: int):
            return self._navigation_ctl._cycle_view(step)

        def _task_state(self, task: Mapping[str, Any]) -> str:
            return self._tasks_ctl._task_state(task)

        def _task_states(self) -> list[str]:
            return self._tasks_ctl._task_states()

        @staticmethod
        def _filter_matches(state: str, key: str) -> bool:
            if key == "pending":
                return state == "pending"
            if key == "decided":
                return state != "pending"
            return True

        def _status_dot_icon(self, state: str):
            return self._overview_ctl._status_dot_icon(state)

        @staticmethod
        def _plain_menu_text(text: str, limit: int = 60) -> str:
            text = " ".join(str(text).split())
            if len(text) > limit:
                text = text[: limit - 1].rstrip() + "…"
            return text.replace("&", "&&")

        def _refresh_tab(self, index: int):
            return self._overview_ctl._refresh_tab(index)

        def _refresh_progress(self):
            return self._overview_ctl._refresh_progress()

        def _set_summary_filter(self, key: str):
            return self._overview_ctl._set_summary_filter(key)

        def _apply_summary_filter(self, states: list[str] | None=None):
            return self._overview_ctl._apply_summary_filter(states)

        def _set_list_filter(self, key: str):
            return self._overview_ctl._set_list_filter(key)

        def _rebuild_list_menu(self):
            return self._overview_ctl._rebuild_list_menu()

        def _animate_compact_detail(self, *, opening: bool):
            return self._layout_ctl._animate_compact_detail(opening=opening)

        def _finish_compact_animation(self, animation):
            return self._layout_ctl._finish_compact_animation(animation)

        def _stop_compact_animation(self):
            return self._layout_ctl._stop_compact_animation()

        def _restore_overview_focus(self):
            return self._layout_ctl._restore_overview_focus()

        def _reflow_compact_layout(self):
            return self._layout_ctl._reflow_compact_layout()

        def _schedule_compact_source_fit(self):
            return self._layout_ctl._schedule_compact_source_fit()

        def _fit_compact_assignment_targets(self):
            return self._layout_ctl._fit_compact_assignment_targets()

        def resizeEvent(self, event):  # noqa: N802 - Qt API name
            super().resizeEvent(event)
            if self._compact_animation is not None:
                self._stop_compact_animation()
            self._apply_workspace_mode()
            self._reflow_compact_layout()

        def _set_status(self, message: str, kind: str='error'):
            return self._loading_ctl._set_status(message, kind)

        def _sync_status_visibility(self):
            return self._loading_ctl._sync_status_visibility()

        def _set_resume_ready(self, ready: bool, *, allow_incomplete: bool=False):
            return self._loading_ctl._set_resume_ready(ready, allow_incomplete=allow_incomplete)

        def _update_review_status(self):
            return self._loading_ctl._update_review_status()

        def showEvent(self, event):  # noqa: N802 - Qt API name
            super().showEvent(event)
            if not self._open:
                self._open = True
                self._compact_detail_open = False
                self._compact_transition_target = False
                self._summary_open = False
                self._apply_workspace_mode()
                QtCore.QTimer.singleShot(0, self._load)

        def _pulse_loading(self):
            return self._loading_ctl._pulse_loading()

        def _clear_tabs(self):
            return self._loading_ctl._clear_tabs()

        def _load(self):
            return self._loading_ctl._load()

        @QtCore.Slot(int, object, object)
        def _loaded(self, generation: int, tasks: Any, error: Any):
            return self._loading_ctl._loaded(generation, tasks, error)

        def _show_status_after_load(self):
            return self._loading_ctl._show_status_after_load()

        def _task_name(self, task: Mapping[str, Any], index: int | None) -> str:
            return self._tasks_ctl._task_name(task, index)

        def _task_type_label(self, task: Mapping[str, Any]) -> str:
            return self._tasks_ctl._task_type_label(task)

        def _task_label(self, task: Mapping[str, Any], index: int) -> str:
            return self._tasks_ctl._task_label(task, index)

        def _task_tooltip(self, task: Mapping[str, Any]) -> str:
            return self._tasks_ctl._task_tooltip(task)

        def _remember_draft(self):
            return self._decisions_ctl._remember_draft()

        def _restore_draft(self, task: Mapping[str, Any]):
            return self._decisions_ctl._restore_draft(task)

        @staticmethod
        def _task_status(task: Mapping[str, Any]) -> str:
            return str(task.get("db_status", task.get("status", "pending")))

        def _select_task(self, row: int):
            return self._navigation_ctl._select_task(row)

        def _clear_detail(self):
            return self._detail_ctl._clear_detail()

        def _render_detail(self, task: Mapping[str, Any]):
            return self._detail_ctl._render_detail(task)

        def _split_assignment_source(self):
            return self._decisions_ctl._split_assignment_source()

        def _split_any_source(self):
            return self._decisions_ctl._split_any_source()

        def _arrange_assignment_columns(self, target, decision_label):
            return self._detail_ctl._arrange_assignment_columns(target, decision_label)

        def _action_changed(self, *_args):
            return self._decisions_ctl._action_changed(*_args)

        def _selected_action(self) -> str | None:
            return self._decisions_ctl._selected_action()

        def _binary_actions(self, actions: tuple[str, str]):
            return self._detail_ctl._binary_actions(actions)

        def _candidate_picker(self, task: Mapping[str, Any], target: str):
            return self._detail_ctl._candidate_picker(task, target)

        def _candidate_selected(self, *_args):
            return self._decisions_ctl._candidate_selected(*_args)

        def _assignment_target(self, task: Mapping[str, Any]):
            return self._detail_ctl._assignment_target(task)

        def _line_field(self, label_key: str, value: Any):
            return self._detail_ctl._line_field(label_key, value)

        def _add_source_field(self):
            return self._detail_ctl._add_source_field()

        def _remove_source_field(self):
            return self._detail_ctl._remove_source_field()

        def _update_source_buttons(self):
            return self._detail_ctl._update_source_buttons()

        def _raw_target(self, task: Mapping[str, Any]) -> str:
            return self._tasks_ctl._raw_target(task)

        @staticmethod
        def _recorded_text(source: Mapping[str, Any], *keys: str) -> str | None:
            for key in keys:
                value = source.get(key)
                if isinstance(value, str) and value.strip():
                    return value
            return None

        def _candidate_display_text(self, candidate: Mapping[str, Any], identifier: str) -> str:
            return self._tasks_ctl._candidate_display_text(candidate, identifier)

        def _align_field_labels(self):
            return self._detail_ctl._align_field_labels()

        def _readonly_value(self, label_key: str, value: Any):
            return self._detail_ctl._readonly_value(label_key, value)

        def _saved_answer_summary(self, task: Mapping[str, Any]) -> str:
            return self._tasks_ctl._saved_answer_summary(task)

        def _draft_payload(self, task: Mapping[str, Any], draft: Mapping[str, Any]) -> dict[str, Any] | None:
            return self._tasks_ctl._draft_payload(task, draft)

        def _resume(self):
            return self._decisions_ctl._resume()

        def hideEvent(self, event):  # noqa: N802 - Qt API name
            if self._open:
                self._remember_draft()
                if self._compact_animation is not None:
                    self._stop_compact_animation()
                self._compact_detail_open = False
                self._compact_transition_target = False
                self._summary_open = False
                self._open = False
                self._generation += 1
                self._pulse.stop()
                self._tasks = []
                self._current = None
                self._clear_tabs()
                self._clear_detail()
                self._set_resume_ready(False)
                if on_dismiss is not None:
                    QtCore.QTimer.singleShot(0, on_dismiss)
            super().hideEvent(event)

        def set_dark_theme(self, dark: bool):
            return self._theme_ctl.set_dark_theme(dark)

    return ParseReviewWindow()
