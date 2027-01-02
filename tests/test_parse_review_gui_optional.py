# tests/test_parse_review_gui_optional.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import pytest


_APP = None
# Desktop owns a strong dialog reference while Qt drains queued signals. Keep
# standalone test dialogs alive for the same lifetime across test functions.
_WINDOWS = []


def _qt(monkeypatch):
    global _APP
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    _APP = QApplication.instance() or QApplication([])
    app = _APP
    return app, Qt


def _wait(app, predicate, timeout_ms=3000):
    from PySide6.QtTest import QTest

    elapsed = 0
    while elapsed < timeout_ms and not predicate():
        QTest.qWait(10)
        app.processEvents()
        elapsed += 10
    assert predicate(), "timed out waiting for Parse Review UI update"


def _task(kind, **values):
    base = {
        "task_id": f"review:{kind}",
        "review_kind": kind,
        "target_sha256": "abc123",
        "instructions": "Choose only after reviewing the visible target.",
    }
    base.update(values)
    return base


def _window(monkeypatch, **kwargs):
    from core.gui.reviews.parse import create_parse_review_window

    window = create_parse_review_window(
        "run", load_tasks=kwargs["load_tasks"],
        answer_task=kwargs["answer_task"],
        skip_remaining=kwargs.get("skip_remaining", lambda: None),
        on_complete=kwargs["on_complete"],
        review_text=kwargs.get("review_text"),
    )
    _WINDOWS.append(window)
    return window


def test_switching_review_tasks_removes_previous_nested_fields(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QLabel, QLineEdit

    tasks = [
        _task("reference_identity_review", ref_number=1, ref_id="r1",
              raw_entry="Old entry", title="Old title", doi="10.1/old"),
        _task("citation_reference_review", marker_raw="[2]", claim_id="c2",
              claim_text="A different claim.", candidates=[]),
    ]
    window = _window(
        monkeypatch, load_tasks=lambda: tasks,
        answer_task=lambda *_args: None, on_complete=lambda: None,
    )
    window.show()
    _wait(app, lambda: window.task_tabs.count() == 2 and window._current is not None)
    assert window.findChild(QLabel, "parseReview_original_title") is not None
    assert window.findChild(QLineEdit, "parseReview_title_field") is not None
    window.task_tabs.setCurrentIndex(1)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert window.findChild(QLabel, "parseReview_original_title") is None
    assert window.findChild(QLabel, "parseReview_original_doi") is None
    assert window.findChild(QLineEdit, "parseReview_title_field") is None
    assert window.findChild(QLineEdit, "parseReview_doi_field") is None
    window.close()


@pytest.mark.parametrize(
    ("task", "action", "select_payload", "expected"),
    [
        (
            _task("citation_reference_review", marker_raw="[7]", claim_id="c1",
                  claim_text="The sample was randomly assigned.",
                  candidates=[{"id": "r2", "origin": "parser", "score": 1.0}]),
            "select_reference", "candidate", {"ref_id": "r2"},
        ),
        (
            _task("reference_claim_review", ref_number=3, ref_id="r3",
                  raw_entry="Lee 2020", candidates=[{"id": "c5", "origin": "orphan_match_inverse", "score": 0.8}]),
            "select_claim", "candidate", {"claim_id": "c5"},
        ),
        (
            _task("footnote_source_review", note_number=2, raw_note="See Smith and Jones."),
            "split_sources", "sources", {"source_texts": ["Smith source", "Jones source"]},
        ),
        (
            _task("reference_identity_review", ref_number=4, ref_id="r4",
                  raw_entry="Old entry", title="Old title", doi="10.1/old"),
            "correct_identity", "identity", {"title": "Correct title", "doi": "10.1/new"},
        ),
    ],
)
def test_parse_review_explicit_choices_build_closed_payloads(
    monkeypatch, task, action, select_payload, expected,
):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton

    pending = [task]
    answers = []
    completed = []

    def answer(task_id, payload):
        answers.append((task_id, payload))
        pending.clear()

    window = _window(
        monkeypatch,
        load_tasks=lambda: list(pending),
        answer_task=answer,
        on_complete=lambda: completed.append(True),
    )
    window.show()
    _wait(app, lambda: window.task_tabs.count() == 1 and window._current is not None)
    if task["review_kind"] == "footnote_source_review":
        assert window._selected_action() is None
    else:
        assert window._selected_action() in {
            "select_reference", "select_claim", "correct_identity",
        }
    assert window.findChild(QPushButton, "parseReviewAnswer") is None
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *_args: pytest.fail("complete decisions should resume without confirmation"),
    )
    if task["review_kind"] == "citation_reference_review":
        target = window.findChild(QLabel, "parseReviewOriginalClaim")
        assert target.text() == "The sample was randomly assigned."
        assert target.textFormat() == _Qt.TextFormat.PlainText
    window._action_buttons[action].click()
    if select_payload == "candidate":
        assert window._candidate_group.checkedButton() is None
        window._candidate_group.buttons()[0].click()
    elif select_payload == "sources":
        window._source_fields[0].setPlainText("Smith source")
        window._source_fields[1].setPlainText("Jones source")
    elif select_payload == "identity":
        assert window._fields["title"].text() == ""
        assert window._fields["doi"].text() == ""
        original_title = window.findChild(QLabel, "parseReview_original_title")
        assert original_title.text() == "Old title"
        window._fields["title"].setText("Correct title")
        window._fields["doi"].setText("10.1/new")
    window._fields["reason"].clear()
    window.resume_button.click()
    assert completed == [True]
    task_id, payload = answers[0]
    assert task_id == task["task_id"]
    assert payload["action"] == action
    assert payload["target_sha256"] == "abc123"
    assert payload["reason"] == ""
    for key, value in expected.items():
        assert payload[key] == value
    window.close()
    app.processEvents()


def test_parse_review_missing_selection_confirms_and_keeps_unresolved_is_hash_bound(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtWidgets import QMessageBox

    task = _task("citation_reference_review", candidates=[{"id": "r1", "origin": "parser", "score": 1.0}])
    answers = []
    skipped = []
    completed = []

    def answer(task_id, payload):
        answers.append((task_id, payload))

    window = _window(
        monkeypatch, load_tasks=lambda: [task], answer_task=answer,
        skip_remaining=lambda: skipped.append(True),
        on_complete=lambda: completed.append(True),
    )
    window.show()
    _wait(app, lambda: window._current is not None)
    assert window._selected_action() == "select_reference"
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Cancel)
    window.resume_button.click()
    assert answers == [] and skipped == [] and completed == []
    window._action_buttons["keep_unresolved"].click()
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    window.resume_button.click()
    assert answers == [(task["task_id"], {
        "action": "keep_unresolved", "target_sha256": "abc123", "reason": "",
    })]
    assert skipped == [] and completed == [True]
    window.close()
    app.processEvents()


@pytest.mark.parametrize("review_kind", [
    "footnote_source_review", "reference_identity_review",
])
def test_parse_review_keep_ambiguous_is_confirmed_then_submitted_as_decision(
    monkeypatch, review_kind,
):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtWidgets import QMessageBox

    task = _task(review_kind, task_id="ambiguous")
    recorded = []
    skipped = []
    completed = []
    window = _window(
        monkeypatch, load_tasks=lambda: [task],
        answer_task=lambda task_id, payload: recorded.append((task_id, payload)),
        skip_remaining=lambda: skipped.append(True),
        on_complete=lambda: completed.append(True),
    )
    window.show()
    _wait(app, lambda: window._current is not None)
    window._action_buttons["keep_ambiguous"].click()
    questions = []
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *_args: questions.append(True) or QMessageBox.StandardButton.Yes,
    )
    window.resume_button.click()
    assert questions == [True]
    assert recorded == [("ambiguous", {
        "action": "keep_ambiguous", "target_sha256": "abc123", "reason": "",
    })]
    assert skipped == [] and completed == [True]
    window.close()
    app.processEvents()


def test_parse_review_failure_and_refresh_are_visible_and_retryable(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    attempts = {"load": 0}
    task = _task("reference_identity_review", ref_number=1, raw_entry="entry")

    def loader():
        attempts["load"] += 1
        if attempts["load"] == 1:
            raise RuntimeError("database unavailable")
        return [task]

    answers = []
    window = _window(
        monkeypatch, load_tasks=loader,
        answer_task=lambda *_: (_ for _ in ()).throw(ValueError("answer rejected")),
        on_complete=lambda: None,
    )
    window.show()
    _wait(app, lambda: window.retry_button.isVisible())
    assert "database unavailable" in window.status.text()
    window.retry_button.click()
    _wait(app, lambda: window._current is not None)
    window._action_buttons["keep_ambiguous"].click()
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    window.resume_button.click()
    _wait(app, lambda: "Could not submit" in window.status.text()
          and "answer rejected" in window.status.text())
    assert window._current is not None
    window.close()
    app.processEvents()


def test_parse_review_refreshes_after_partial_batch_failure_without_resubmitting_saved_task(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    tasks = [
        _task("citation_reference_review", task_id="first", candidates=[{"id": "r1"}]),
        _task("citation_reference_review", task_id="second", candidates=[{"id": "r2"}]),
    ]
    loads = []
    submitted = []

    def answer(task_id, payload):
        submitted.append(task_id)
        if task_id == "second":
            raise RuntimeError("second answer rejected")
        next(task for task in tasks if task["task_id"] == task_id)["db_status"] = "answered"

    window = _window(
        monkeypatch, load_tasks=lambda: loads.append(True) or list(tasks),
        answer_task=answer, on_complete=lambda: pytest.fail("partial batch must not resume"),
    )
    window.show()
    _wait(app, lambda: window._current is not None)
    window._candidate_group.buttons()[0].click()
    window.task_tabs.setCurrentIndex(1)
    window._candidate_group.buttons()[0].click()
    window.resume_button.click()
    _wait(app, lambda: "second answer rejected" in window.status.text())
    assert len(loads) == 2
    assert window._current["task_id"] == "second"
    assert window._candidate_group.checkedButton().property("candidate_id") == "r2"
    window.resume_button.click()
    _wait(app, lambda: len(loads) == 3 and "second answer rejected" in window.status.text())
    assert submitted == ["first", "second", "second"]
    window.close()
    app.processEvents()


def test_parse_review_close_reopen_reloads_durable_tasks(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    pending = [_task("reference_identity_review", ref_number=1, raw_entry="first")]
    loads = []
    window = _window(
        monkeypatch,
        load_tasks=lambda: loads.append(True) or list(pending),
        answer_task=lambda *_: None,
        on_complete=lambda: None,
    )
    window.setAttribute(_Qt.WidgetAttribute.WA_DeleteOnClose, False)
    window.show()
    _wait(app, lambda: window._current is not None)
    assert len(loads) == 1
    window.close()
    app.processEvents()
    pending[:] = [_task("citation_reference_review", marker_raw="[9]", candidates=[])]
    window.show()
    _wait(app, lambda: window._current is not None and window._current["review_kind"] == "citation_reference_review")
    assert len(loads) == 2
    window.close()
    app.processEvents()


def test_parse_review_shows_answered_tasks_as_saved_and_requires_resume_click(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtWidgets import QLabel

    task = _task(
        "citation_reference_review", db_status="answered", marker_raw="[5]",
        candidates=[{"id": "r2", "label": "r2", "raw_entry": "[2] Example reference"}],
        answer={"action": "select_reference", "ref_id": "r2", "reason": "",
                "target_sha256": "abc123"},
    )
    completed = []
    window = _window(
        monkeypatch, load_tasks=lambda: [task],
        answer_task=lambda *_: pytest.fail("saved task must be read-only"),
        on_complete=lambda: completed.append(True),
    )
    window.show()
    _wait(app, lambda: window._current is not None)
    assert window._task_states() == ["decided"]
    assert window.task_tabs.tabText(0) == "1 · Citation [5]"
    assert window.resume_button.isEnabled() is True
    saved_answer = window.findChild(QLabel, "parseReviewSavedAnswer")
    assert saved_answer.textFormat() == _Qt.TextFormat.PlainText
    assert "Selected by user: Assign citation to this reference" in saved_answer.text()
    assert "[2] Example reference" in saved_answer.text()
    assert "r2" not in saved_answer.text()
    assert "{\"action\"" not in saved_answer.text()
    assert completed == []
    window.resume_button.click()
    assert completed == [True]
    window.close()
    app.processEvents()


def test_parse_review_identity_correction_requires_explicit_new_input(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    task = _task(
        "reference_identity_review", ref_number=4, ref_id="r4",
        raw_entry="Old entry", title="Old title", doi="10.1/old",
    )
    answers = []
    window = _window(
        monkeypatch, load_tasks=lambda: [task],
        answer_task=lambda *args: answers.append(args), on_complete=lambda: None,
    )
    window.show()
    _wait(app, lambda: window._current is not None)
    assert window._selected_action() == "correct_identity"
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Cancel)
    window.resume_button.click()
    assert answers == []
    window.close()
    app.processEvents()


def test_parse_review_lists_all_candidates_and_advances_until_resume(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtWidgets import QLabel, QScrollArea

    tasks = [
        _task("citation_reference_review", task_id="first", marker_raw="(Example 2020)",
              claim_id="internal-claim-first",
              claim_text="The actual claim text retained from the manuscript.",
              candidates=[
                  {"id": "r1", "label": "[1] First complete bibliography entry with a wrapped title and full source details. "
                   "The complete citation must remain visible inside this candidate card at high DPI."},
                  {"id": "r2", "label": "[2] Second complete bibliography entry"},
              ]),
        _task("reference_claim_review", task_id="second", ref_number=3,
              ref_id="internal-reference-second", raw_entry="[3] Third reference",
              candidates=[
                  {"id": "c1", "label": "First possible claim"},
              ]),
    ]
    recorded = []

    def answer(task_id, payload):
        recorded.append((task_id, payload))
        next(task for task in tasks if task["task_id"] == task_id)["db_status"] = "answered"

    completed = []
    window = _window(monkeypatch, load_tasks=lambda: list(tasks),
                     answer_task=answer,
                     on_complete=lambda: completed.append(True))
    window.set_dark_theme(False)
    window.show()
    _wait(app, lambda: window._current is not None)
    assert window.task_tabs.usesScrollButtons()
    assert window.task_tabs.expanding() is False
    scroll = window.findChild(QScrollArea, "parseReviewDetailScroll")
    assert scroll is not None
    assert window.decision_banner.isVisible()
    banner_top = window.decision_banner.mapTo(window, window.decision_banner.rect().topLeft()).y()
    tabs_bottom = window.task_tabs.mapTo(window, window.task_tabs.rect().bottomLeft()).y()
    assert banner_top - tabs_bottom - 1 >= 10
    assert scroll.geometry().top() - window.decision_banner.geometry().bottom() - 1 >= 10
    assert "QTabBar#parseReviewTaskTabs { background: transparent; border: none; }" in window.styleSheet()
    assert window.width() < 1000 and window.height() < 700
    assert "parse-review-" not in window.task_tabs.tabText(0)
    assert window._selected_action() == "select_reference"
    assert window._candidate_group.checkedButton() is None
    assert len(window._candidate_group.buttons()) == 2
    assert "2 review(s) still need a choice" in window.status.text()
    assert window.findChild(QLabel, "parseReviewOriginalClaim").text() == (
        "The actual claim text retained from the manuscript."
    )
    assert window.resume_button.isEnabled()
    assert window.resume_button.property("ready") is False
    descriptions = [label.text() for label in
                    window.findChildren(QLabel) if "bibliography entry" in label.text()]
    assert descriptions == ["[1] First complete bibliography entry with a wrapped title and full source details. "
                            "The complete citation must remain visible inside this candidate card at high DPI.",
                            "[2] Second complete bibliography entry"]
    window.task_tabs.setCurrentIndex(1)
    window.task_tabs.setCurrentIndex(0)
    assert "All decisions saved" not in window.status.text()
    assert window.resume_button.property("ready") is False
    assert recorded == []
    assert window.findChild(QLabel, "parseReviewGuidance") is None
    assert "QPushButton:hover" in window.styleSheet()
    assert "QPushButton:pressed" in window.styleSheet()

    window._candidate_group.buttons()[1].click()
    window.task_tabs.setCurrentIndex(1)
    assert window.task_tabs.currentIndex() == 1
    assert window._selected_action() == "select_claim"
    window._candidate_group.buttons()[0].click()
    assert window.findChild(QLabel, "parseReviewOriginalEntry").text() == "[3] Third reference"
    assert "All reviews have a choice" in window.status.text()
    footer = window.findChild(type(window.resume_button.parentWidget()), "parseDecisionFooter")
    assert footer.layout().contentsMargins().left() == 18
    assert footer.geometry().left() == 0
    assert footer.geometry().right() == window.rect().right()
    assert footer.geometry().bottom() == window.rect().bottom()
    assert window.status.geometry().left() >= 18
    assert window.resume_button.property("ready") is True
    assert recorded == []
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *_args: pytest.fail("complete decisions should resume without confirmation"),
    )
    window.resume_button.click()
    assert [item[0] for item in recorded] == ["first", "second"]
    assert recorded[0][1]["ref_id"] == "r2"
    assert recorded[1][1]["claim_id"] == "c1"
    assert completed == [True]
    window.close()
    app.processEvents()


def test_parse_assignment_cards_show_actual_text_and_keep_unresolved_below_choices(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel, QSplitter

    task = _task(
        "citation_reference_review", marker_raw="(Rossi, 2026)",
        claim_text="The actual finding appears in this sentence.",
        candidates=[
            {"id": "r1", "label": "[1] First full bibliography entry"},
            {"id": "r2", "label": "[2] Second full bibliography entry"},
        ],
    )
    window = _window(
        monkeypatch, load_tasks=lambda: [task], answer_task=lambda *_: None,
        on_complete=lambda: None,
        review_text={"close": "Close", "parse_review_target": "Original text"},
    )
    window.set_dark_theme(False)
    window.show()
    _wait(app, lambda: window._current is not None)

    assert window.findChild(QLabel, "parseReviewCitationMarker").text() == "(Rossi, 2026)"
    assert window.findChild(QLabel, "parseReviewOriginalClaim").text() == (
        "The actual finding appears in this sentence."
    )
    assert window._candidate_group.checkedButton() is None
    assert [button.text() for button in window._candidate_group.buttons()] == ["", ""]
    assert "width: 22px; height: 22px" in window.styleSheet()
    assert [label.text() for label in window.findChildren(QLabel)
            if "full bibliography entry" in label.text()] == [
        "[1] First full bibliography entry", "[2] Second full bibliography entry",
    ]
    assert window._action_buttons["select_reference"].isVisible() is False
    keep = window._action_buttons["keep_unresolved"]
    split = window.findChild(QSplitter, "parseAssignmentColumns")
    assert split.width() > 300 and split.height() > 180
    assert keep.isVisible()
    note = window._fields["reason"]
    keep_bottom = keep.mapTo(window.detail, QPoint(0, 0)).y() + keep.height()
    assert note.mapTo(window.detail, QPoint(0, 0)).y() >= keep_bottom
    right = split.widget(1)
    assert note.mapTo(right, QPoint(0, note.height())).y() <= right.height()
    cards = window._candidate_container.findChildren(type(window._candidate_container), "parseReviewCandidateRow")
    assert len(cards) == 2
    assert cards[1].y() >= cards[0].y() + cards[0].height()
    for card in cards:
        description = next(label for label in card.findChildren(QLabel) if label.text())
        assert description.y() + description.height() <= card.height()
        assert description.height() >= description.heightForWidth(description.width())
    footer = window.findChild(type(window.resume_button.parentWidget()), "parseDecisionFooter")
    actions = window._footer_actions_layout
    assert actions.indexOf(window.close_button) < actions.indexOf(window.resume_button)
    assert window.close_button.text() == "Close"
    window.close()
    app.processEvents()


def test_parse_review_prefers_recorded_source_text_to_internal_identifiers(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QLabel

    reference_text = "[5] Authors. The actual bibliography text retained from the source."
    claim_text = "The actual claim sentence retained from the source."
    tasks = [
        _task(
            "citation_reference_review", task_id="citation",
            marker_raw="(Author, 2026)", occurrence_id="opaque-occurrence-1",
            claim_id="opaque-claim-1", claim_text=claim_text,
            candidates=[
                {"id": "opaque-reference-5", "label": "opaque-reference-5",
                 "raw_entry": reference_text, "origin": "parser", "score": 0.8},
                {"id": "opaque-reference-missing", "origin": "parser", "score": 0.5},
            ],
        ),
        _task(
            "reference_claim_review", task_id="reference", ref_number=6,
            ref_id="opaque-reference-6", raw_entry="[6] Actual reference text.",
            candidates=[
                {"id": "opaque-claim-6", "label": "opaque-claim-6",
                 "claim_text": "The actual candidate claim sentence."},
            ],
        ),
        _task(
            "citation_reference_review", task_id="missing",
            occurrence_id="opaque-occurrence-missing", claim_id="opaque-claim-missing",
            candidates=[{"id": "opaque-candidate-missing"}],
        ),
    ]
    window = _window(
        monkeypatch, load_tasks=lambda: tasks, answer_task=lambda *_args: None,
        on_complete=lambda: None,
    )
    window.set_dark_theme(False)
    window.show()
    _wait(app, lambda: window._current is not None)

    assert window.findChild(QLabel, "parseReviewOriginalClaim").text() == claim_text
    descriptions = window.findChildren(QLabel, "parseCandidateDescription")
    assert [label.text() for label in descriptions] == [
        reference_text, "Candidate source text is unavailable.",
    ]
    assert [button.property("candidate_id") for button in window._candidate_group.buttons()] == [
        "opaque-reference-5", "opaque-reference-missing",
    ]
    assert window._candidate_group.buttons()[0].property("candidate_origin") == "parser"
    assert window._candidate_group.buttons()[0].property("candidate_score") == 0.8
    assert "opaque-claim-1" not in window.task_tabs.tabToolTip(0)
    assert "opaque-occurrence-1" not in window.task_tabs.tabToolTip(0)

    window.task_tabs.setCurrentIndex(1)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    _wait(app, lambda: window._current["task_id"] == "reference")
    assert window.findChild(QLabel, "parseReviewOriginalEntry").text() == "[6] Actual reference text."
    assert window.findChild(QLabel, "parseCandidateDescription").text() == (
        "The actual candidate claim sentence."
    )
    assert window._candidate_group.buttons()[0].property("candidate_id") == "opaque-claim-6"
    assert "opaque-reference-6" not in window.task_tabs.tabToolTip(1)

    window.task_tabs.setCurrentIndex(2)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    _wait(app, lambda: window._current["task_id"] == "missing")
    assert window.findChild(QLabel, "parseReviewMissingClaim").text() == (
        "Claim text is unavailable."
    )
    assert window.findChild(QLabel, "parseCandidateDescription").text() == (
        "Candidate source text is unavailable."
    )
    assert "opaque-claim-missing" not in window.task_tabs.tabToolTip(2)
    assert "opaque-occurrence-missing" not in window.task_tabs.tabToolTip(2)
    window.close()
    app.processEvents()


def test_parse_review_candidate_card_wraps_long_and_unspaced_text_when_resized(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtWidgets import QLabel, QScrollArea, QSplitter, QWidget

    long_text = (
        "[12] Smith, J., Doe, A. (2024). "
        + "A long bibliography entry with the exact source title and publication details. " * 7
        + "https://example.org/"
        + "unspacedtoken" * 24
    )
    task = _task(
        "citation_reference_review", marker_raw="(Smith and Doe, 2024)",
        claim_text="The cited claim remains visible beside the candidate cards.",
        candidates=[{"id": "r12", "label": long_text}],
    )
    window = _window(
        monkeypatch, load_tasks=lambda: [task], answer_task=lambda *_args: None,
        on_complete=lambda: None,
    )
    window.set_dark_theme(False)
    window.resize(760, 680)
    window.show()
    _wait(app, lambda: window._current is not None)
    app.processEvents()
    card = window.findChild(QWidget, "parseReviewCandidateRow")
    description = card.findChild(QLabel, "parseCandidateDescription")
    split = window.findChild(QSplitter, "parseAssignmentColumns")
    scroll = window.findChild(QScrollArea, "parseReviewDetailScroll")

    def assert_card_fits():
        layout = card.layout()
        margins = layout.contentsMargins()
        required_text_height = description.heightForWidth(description.width())
        assert required_text_height > 0
        assert description.height() >= required_text_height
        assert card.height() >= (
            description.y() + required_text_height + margins.bottom()
        )
        assert card.width() <= split.widget(1).width()
        assert split.width() <= scroll.viewport().width()
        assert description.text() == long_text

    assert_card_fits()
    narrow_height = card.height()
    narrow_width = card.width()
    window._font_size = 20
    window.set_dark_theme(False)
    from PySide6.QtTest import QTest
    QTest.qWait(100)
    app.processEvents()
    assert_card_fits()
    large_font_height = card.height()
    assert large_font_height > narrow_height
    window._font_size = 13
    window.set_dark_theme(False)
    QTest.qWait(100)
    app.processEvents()
    assert_card_fits()
    assert card.height() < large_font_height
    window.resize(980, 680)
    QTest.qWait(100)
    app.processEvents()
    assert_card_fits()
    assert card.width() > narrow_width
    assert card.height() < narrow_height
    window.close()
    app.processEvents()


def test_parse_review_embeds_in_portrait_view_and_reflows_footer(monkeypatch, tmp_path):
    app, _Qt = _qt(monkeypatch)
    from PySide6 import QtCore, QtWidgets
    from PySide6.QtTest import QTest
    from core.gui.desktop import create_desktop_window
    from core.gui.desktop import load_translations
    from core.gui.reviews.parse import create_parse_review_window

    original_settings = QtCore.QSettings

    def isolated_settings(*_args, **_kwargs):
        return original_settings(
            str(tmp_path / "portrait-parse.ini"),
            original_settings.Format.IniFormat,
        )

    isolated_settings.Status = original_settings.Status
    monkeypatch.setattr(QtCore, "QSettings", isolated_settings)
    main = create_desktop_window(language="en", settings_loader=lambda: [])
    main._run_dir = "synthetic-preview-run"
    tasks = [
        _task(
            "reference_identity_review", task_id="preview:identity",
            ref_number=4, ref_id="synthetic-r4", raw_entry="An ambiguous reference",
            title="Old title", doi="10.1/old",
        ),
        _task(
            "citation_reference_review", task_id="preview:citation",
            marker_raw="[7]", claim_id="synthetic-c1",
            claim_text="The sample was randomly assigned.",
            candidates=[
                {"id": "synthetic-r1", "origin": "parser", "score": 1.0},
                {"id": "synthetic-r2", "origin": "orphan_match_inverse", "score": 0.8},
            ],
        ),
        _task(
            "reference_claim_review", task_id="preview:inverse",
            ref_number=3, ref_id="synthetic-r3",
            raw_entry="Lee, J. et al. (2020). A reproducible study.",
            candidates=[{
                "id": "synthetic-c5", "origin": "orphan_match_inverse",
                "score": 0.8, "claim_text": "The intervention improved the outcome.",
            }],
        ),
    ]
    review = create_parse_review_window(
        "synthetic-preview-run", load_tasks=lambda: tasks,
        answer_task=lambda *_args: None, skip_remaining=lambda: None,
        on_complete=lambda: None, review_text=load_translations("en"),
    )
    main._embed_parse_review(review)
    main.resize(600, 1200)
    main.show()
    _wait(app, lambda: review.task_tabs.count() == 3 and review._current is not None)
    review.findChildren(QtWidgets.QPushButton, "parseReviewTaskCard")[0].click()
    _wait(app, lambda: review._compact_animation is None)
    QTest.qWait(100)
    # Review later / Resume analysis belong to the Summary (overview) only.
    assert not review.close_button.isVisible() and not review.resume_button.isVisible()
    review._back_to_overview()
    _wait(app, lambda: review._compact_animation is None)
    QTest.qWait(100)
    try:
        assert review.width() == 600
        assert review.minimumWidth() == 0
        # Narrow header: smaller title, phase rail on its own row below it, and
        # the file name only on the overview (not while a task detail is open).
        title = review.findChild(QtWidgets.QLabel, "reviewPageTitle")
        assert title.property("compactTitle") is True
        assert main._atlas_steps.parentWidget() is review
        assert review._atlas_subtitle.isVisible()
        assert review._footer_layout.direction() == QtWidgets.QBoxLayout.Direction.TopToBottom
        footer = review.findChild(QtWidgets.QFrame, "parseDecisionFooter")
        for button in (review.close_button, review.resume_button):
            origin = button.mapTo(footer, QtCore.QPoint())
            assert footer.rect().contains(QtCore.QRect(origin, button.size()))
        review.findChildren(QtWidgets.QPushButton, "parseReviewTaskCard")[0].click()
        _wait(app, lambda: review._compact_animation is None)
        QTest.qWait(100)
        assert not review._atlas_subtitle.isVisible()
        scroll = review.findChild(QtWidgets.QScrollArea, "parseReviewDetailScroll")
        assert (
            scroll.horizontalScrollBarPolicy()
            == QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        detail_viewport = scroll.viewport()
        for key in ("title", "doi", "reason"):
            field = review._fields[key]
            origin = field.mapTo(detail_viewport, QtCore.QPoint())
            assert detail_viewport.rect().contains(QtCore.QRect(origin, field.size()))
        action_row = review.findChild(QtWidgets.QWidget, "parseReviewBinaryActions").layout()
        assert action_row.direction() == QtWidgets.QBoxLayout.Direction.TopToBottom
        for button in (
            review._action_buttons["correct_identity"],
            review._action_buttons["keep_ambiguous"],
        ):
            origin = button.mapTo(detail_viewport, QtCore.QPoint())
            assert detail_viewport.rect().contains(QtCore.QRect(origin, button.size()))
        for task_index in (1, 2):
            review.task_tabs.setCurrentIndex(task_index)
            QTest.qWait(120)
            app.processEvents()
            split = review.findChild(QtWidgets.QSplitter, "parseAssignmentColumns")
            assert split is not None
            assert split.orientation() == QtCore.Qt.Orientation.Vertical
            assert split.width() <= scroll.viewport().width()
            target_card = split.widget(0)
            assert 0 < target_card.height() < 220, target_card.height()
            target = target_card.findChild(QtWidgets.QWidget, "parseReviewOriginalText")
            assert target is not None
            assert target_card.rect().contains(
                QtCore.QRect(target.mapTo(target_card, QtCore.QPoint()), target.size())
            )
            edge = review._detail_edge_scrollbar
            source_bar = scroll.verticalScrollBar()
            QTest.qWait(80)
            app.processEvents()
            if source_bar.maximum() > source_bar.minimum():
                assert edge.bar.isVisible()
                assert edge.bar.geometry().right() == review.width() - 1
                edge.bar.setValue(min(source_bar.maximum(), source_bar.minimum() + 1))
                assert source_bar.value() == edge.bar.value()
            else:
                assert not edge.bar.isVisible()

        main.resize(1000, 850)
        QTest.qWait(160)
        app.processEvents()
        assert split.orientation() == QtCore.Qt.Orientation.Horizontal
        assert split.widget(0).minimumHeight() == 340
        QTest.qWait(80)
        assert not review._detail_edge_scrollbar.bar.isVisible()
        assert scroll.verticalScrollBarPolicy() == QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        main.resize(600, 600)
        QTest.qWait(160)
        app.processEvents()
        assert split.orientation() == QtCore.Qt.Orientation.Vertical
        assert 0 < split.widget(0).height() < 220
        QTest.qWait(80)
        assert review._detail_edge_scrollbar.bar.isVisible()
        assert review._detail_edge_scrollbar.bar.geometry().right() == review.width() - 1
        source_bar = scroll.verticalScrollBar()
        assert source_bar.maximum() > source_bar.minimum()
        review._detail_edge_scrollbar.bar.setValue(source_bar.minimum() + 1)
        assert source_bar.value() == review._detail_edge_scrollbar.bar.value()
    finally:
        review.close()
        main.close()
        app.processEvents()


def test_parse_embedded_compact_italian_navigation_fits_at_600_and_480(
    monkeypatch, tmp_path,
):
    app, _Qt = _qt(monkeypatch)
    from PySide6 import QtCore, QtWidgets
    from PySide6.QtTest import QTest
    from core.gui.desktop import create_desktop_window, load_translations
    from core.gui.reviews.parse import create_parse_review_window

    original_settings = QtCore.QSettings

    def isolated_settings(*_args, **_kwargs):
        return original_settings(
            str(tmp_path / "compact-nav-parse.ini"),
            original_settings.Format.IniFormat,
        )

    isolated_settings.Status = original_settings.Status
    monkeypatch.setattr(QtCore, "QSettings", isolated_settings)
    main = create_desktop_window(language="it", settings_loader=lambda: [])
    main._run_dir = "synthetic-compact-nav-run"
    main._font_size = 18
    main._apply_theme(False)
    tasks = [
        _task(
            "reference_claim_review", task_id="compact-nav:inverse",
            ref_number=3, ref_id="synthetic-r3", raw_entry="A reference record.",
            candidates=[{
                "id": "synthetic-c1", "claim_text": "A candidate claim.",
            }],
        ),
    ]
    review = create_parse_review_window(
        "synthetic-compact-nav-run", load_tasks=lambda: tasks,
        answer_task=lambda *_args: None, skip_remaining=lambda: None,
        on_complete=lambda: None, review_text=load_translations("it"),
    )
    main._embed_parse_review(review)
    review.set_dark_theme(False)
    main.resize(600, 1200)
    main.show()
    _wait(app, lambda: review.task_tabs.count() == 1 and review._current is not None)
    QTest.qWait(500)
    review.findChildren(QtWidgets.QPushButton, "parseReviewTaskCard")[0].click()
    _wait(app, lambda: review._compact_animation is None)
    try:
        assert review._font_size == 18
        for width in (600, 480):
            main.resize(width, 1200)
            QTest.qWait(120)
            app.processEvents()
            for button in (review.back_button, review.next_button):
                assert button.width() >= button.sizeHint().width(), {
                    "window_width": width,
                    "button": button.objectName(),
                    "button_size": button.size().toTuple(),
                    "size_hint": button.sizeHint().toTuple(),
                }
            assert review.back_button.text() == "Tutte le revisioni"
            assert review.back_button.property("atlasBackButton") is True
            assert review.back_button.iconSize() == QtCore.QSize(20, 20)
            assert review.back_button.height() >= 44
            assert review.back_button.isVisible()
            assert review.next_button.isVisible()
            assert review.compact_progress.isVisible()
            assert review.next_button.isEnabled() is False

            nav = review.findChild(QtWidgets.QWidget, "parseReviewCompactNavigation")
            back_origin = review.back_button.mapTo(nav, QtCore.QPoint())
            next_origin = review.next_button.mapTo(nav, QtCore.QPoint())
            progress_origin = review.compact_progress.mapTo(nav, QtCore.QPoint())
            back_rect = QtCore.QRect(back_origin, review.back_button.size())
            next_rect = QtCore.QRect(next_origin, review.next_button.size())
            progress_rect = QtCore.QRect(progress_origin, review.compact_progress.size())
            for rect in (back_rect, next_rect, progress_rect):
                assert nav.rect().contains(rect)
            assert not back_rect.intersects(next_rect)
            assert not progress_rect.intersects(back_rect)
            assert not progress_rect.intersects(next_rect)
            assert back_origin.x() < next_origin.x() or back_rect.bottom() < next_rect.top()
    finally:
        review.close()
        main.close()
        app.processEvents()


def test_parse_assignment_original_text_fits_after_compact_width_changes(
    monkeypatch, tmp_path,
):
    app, _Qt = _qt(monkeypatch)
    from PySide6 import QtCore, QtWidgets
    from PySide6.QtTest import QTest
    from core.gui.desktop import create_desktop_window, load_translations
    from core.gui.reviews.parse import create_parse_review_window

    original_settings = QtCore.QSettings

    def isolated_settings(*_args, **_kwargs):
        return original_settings(
            str(tmp_path / "compact-parse-height.ini"),
            original_settings.Format.IniFormat,
        )

    isolated_settings.Status = original_settings.Status
    monkeypatch.setattr(QtCore, "QSettings", isolated_settings)
    entry = (
        "Smith, Jones and Williams (2024). "
        + "The detailed investigation of reproducible clinical research methods and evidence assessment. " * 2
    )
    assert len(entry) == 222
    claim = (
        "The intervention was evaluated through a comprehensive, reproducible clinical study. "
        "The findings were checked against the complete source record and verified for consistency. "
        "The reported outcome remained stable across the prespecified comparisons."
    )
    tasks = [
        _task(
            "reference_claim_review", task_id="compact:reference",
            ref_number=6, ref_id="synthetic-r6", raw_entry=entry,
            candidates=[{
                "id": "claim-1", "claim_text": "An example candidate claim.",
            }],
        ),
        _task(
            "citation_reference_review", task_id="compact:claim",
            marker_raw="[7]", claim_id="synthetic-c7", claim_text=claim,
            candidates=[{
                "id": "ref-1", "label": "[1] A candidate source entry.",
            }],
        ),
    ]
    main = create_desktop_window(language="en", settings_loader=lambda: [])
    main._run_dir = "synthetic-compact-parse"
    main._font_size = 18
    main._apply_theme(False)
    review = create_parse_review_window(
        "synthetic-compact-parse", load_tasks=lambda: tasks,
        answer_task=lambda *_args: None, skip_remaining=lambda: None,
        on_complete=lambda: None, review_text=load_translations("en"),
    )
    main._embed_parse_review(review)
    review.set_dark_theme(False)
    main.resize(600, 1200)
    main.show()
    _wait(app, lambda: review.task_tabs.count() == 2 and review._current is not None)
    QTest.qWait(500)
    review.findChildren(QtWidgets.QPushButton, "parseReviewTaskCard")[0].click()
    _wait(app, lambda: review._compact_animation is None)
    QTest.qWait(160)
    try:
        initial_split = review.findChild(
            QtWidgets.QSplitter, "parseAssignmentColumns"
        )
        initial_source = initial_split.widget(0)
        initial_target = review.findChild(
            QtWidgets.QLabel, "parseReviewOriginalEntry"
        )
        assert initial_split.orientation() == QtCore.Qt.Orientation.Vertical
        assert initial_source.minimumHeight() < 400, initial_source.minimumHeight()
        assert initial_source.height() < 400, initial_source.height()
        assert initial_target.height() >= initial_target.heightForWidth(
            initial_target.width()
        )
        initial_choices = initial_split.widget(1)
        assert initial_choices.height() > 0
        initial_candidate = initial_choices.findChild(
            QtWidgets.QWidget, "parseReviewCandidateRow"
        )
        initial_candidate_text = initial_candidate.findChild(
            QtWidgets.QLabel, "parseCandidateDescription"
        )
        assert initial_candidate_text.text() == "An example candidate claim."
        assert initial_candidate_text.height() >= initial_candidate_text.heightForWidth(
            initial_candidate_text.width()
        )
        assert initial_candidate.rect().contains(QtCore.QRect(
            initial_candidate_text.mapTo(initial_candidate, QtCore.QPoint()),
            initial_candidate_text.size(),
        ))

        scroll = review.findChild(QtWidgets.QScrollArea, "parseReviewDetailScroll")
        edge = review._detail_edge_scrollbar

        def assert_edge_matches_overflow():
            source_bar = scroll.verticalScrollBar()
            overflowing = source_bar.maximum() > source_bar.minimum()
            assert edge.bar.isVisible() == overflowing
            if overflowing:
                assert edge.bar.geometry().right() == review.width() - 1

        def assert_original_fits(task_index, width):
            review.task_tabs.setCurrentIndex(task_index)
            QTest.qWait(100)
            main.resize(width, 1200)
            QTest.qWait(220)
            app.processEvents()
            target_name = (
                "parseReviewOriginalEntry" if task_index == 0
                else "parseReviewOriginalClaim"
            )
            target = review.findChild(QtWidgets.QLabel, target_name)
            split = review.findChild(QtWidgets.QSplitter, "parseAssignmentColumns")
            source_card = split.widget(0)
            source_heading = source_card.findChild(
                QtWidgets.QLabel, "parseReviewSectionHeading"
            )
            decisions = split.widget(1)
            decision_heading = decisions.layout().itemAt(0).widget()
            source_x = source_heading.mapTo(review.detail, QtCore.QPoint()).x()
            assert review.layout().contentsMargins().left() == 8
            assert review.detail_panel.layout().contentsMargins().left() == 0
            assert review.detail_layout.contentsMargins().left() == 0
            assert decision_heading.mapTo(review.detail, QtCore.QPoint()).x() == source_x
            assert review._candidate_container.mapTo(
                review.detail, QtCore.QPoint()
            ).x() == source_x
            required_height = target.heightForWidth(target.width())
            assert target.text() == (entry if task_index == 0 else claim)
            assert target.width() > 0
            assert target.height() >= required_height, {
                "width": width,
                "label": target.size().toTuple(),
                "required_height": required_height,
                "card": source_card.size().toTuple(),
            }
            assert scroll.horizontalScrollBar().maximum() == 0
            assert source_card.rect().contains(QtCore.QRect(
                target.mapTo(source_card, QtCore.QPoint()), target.size(),
            ))
            return target, source_card

        for task_index in (0, 1):
            for width in (600, 740, 600, 480, 740):
                assert_original_fits(task_index, width)
                if width == 600:
                    assert_edge_matches_overflow()

        main.resize(1000, 1200)
        QTest.qWait(220)
        app.processEvents()
        split = review.findChild(QtWidgets.QSplitter, "parseAssignmentColumns")
        assert split.orientation() == QtCore.Qt.Orientation.Horizontal
        assert split.widget(0).minimumHeight() == 340
        assert split.widget(0).layout().contentsMargins().right() == 24
        assert split.widget(1).layout().contentsMargins().left() == 26
        wide_source = split.widget(0).findChild(
            QtWidgets.QWidget, "parseReviewOriginalText"
        )
        wide_label = wide_source.findChild(
            QtWidgets.QLabel, "parseReviewOriginalClaim"
        )
        assert wide_label.minimumHeight() == 0
        main.resize(600, 1200)
        QTest.qWait(220)
        app.processEvents()
        target = review.findChild(QtWidgets.QLabel, "parseReviewOriginalClaim")
        assert split.orientation() == QtCore.Qt.Orientation.Vertical
        assert target.height() >= target.heightForWidth(target.width())
        assert scroll.horizontalScrollBar().maximum() == 0
        assert_edge_matches_overflow()

        # At a short viewport the complete expanded card remains in the
        # scrollable detail content and the page-edge scrollbar reaches it.
        main.resize(600, 600)
        QTest.qWait(220)
        app.processEvents()
        source_bar = scroll.verticalScrollBar()
        assert source_bar.maximum() > source_bar.minimum()
        assert edge.bar.isVisible()
        edge.bar.setValue(source_bar.maximum())
        assert source_bar.value() == edge.bar.value()
        assert edge.bar.geometry().right() == review.width() - 1
    finally:
        review.close()
        main.close()
        app.processEvents()


def test_parse_compact_overview_navigation_preserves_drafts_and_selection(monkeypatch):
    app, Qt = _qt(monkeypatch)
    from PySide6 import QtWidgets
    from PySide6.QtTest import QTest

    tasks = [
        _task(
            "citation_reference_review", task_id="portrait:citation",
            marker_raw="[1]", claim_id="claim-1",
            claim_text="The intervention improved the measured outcome.",
            candidates=[{"id": "ref-1", "label": "A candidate source."}],
        ),
        _task(
            "reference_claim_review", task_id="portrait:inverse",
            ref_number=2, ref_id="ref-2", raw_entry="A reference record.",
            candidates=[{"id": "claim-2", "claim_text": "A candidate claim."}],
        ),
        _task(
            "reference_identity_review", task_id="portrait:identity",
            ref_number=3, ref_id="ref-3", raw_entry="An uncertain reference.",
            title="Uncertain title", doi="10.2/uncertain",
        ),
    ]
    persisted = []
    completed = []
    window = _window(
        monkeypatch, load_tasks=lambda: tasks,
        answer_task=lambda *args: persisted.append(args),
        on_complete=lambda: completed.append(True),
    )
    window.resize(600, 620)
    window.show()
    _wait(app, lambda: window.task_tabs.count() == 3 and window._current is not None)
    QTest.qWait(40)

    try:
        assert window.overview_scroll.isVisible()
        assert not window.detail_panel.isVisible()
        assert window.task_tabs.currentIndex() == 0
        assert window.overview_scroll.horizontalScrollBar().maximum() == 0
        edge = window._detail_edge_scrollbar
        assert edge.active is window.overview_scroll

        cards = window.findChildren(QtWidgets.QPushButton, "parseReviewTaskCard")
        assert len(cards) == 3
        cards[0].click()
        _wait(app, lambda: window._compact_animation is None)
        assert window.detail_panel.isVisible()
        assert window.overview_scroll.isHidden()
        assert window._candidate_group.checkedButton() is None
        question = window.findChild(QtWidgets.QLabel, "parseReviewAssignmentQuestion")
        assert question.text() == "Which source is cited by this sentence?"
        assert edge.active is window.findChild(
            QtWidgets.QScrollArea, "parseReviewDetailScroll"
        )

        window._action_buttons["select_reference"].click()
        window._candidate_group.buttons()[0].click()
        window.back_button.click()
        _wait(app, lambda: window._compact_animation is None)
        assert window.overview_scroll.isVisible()
        assert window._drafts["portrait:citation"]["candidate_id"] == "ref-1"
        assert app.focusWidget() is cards[0]

        cards[1].setFocus()
        QTest.keyClick(cards[1], Qt.Key.Key_Return)
        _wait(app, lambda: window._current["task_id"] == "portrait:inverse")
        _wait(app, lambda: window._compact_animation is None)
        assert not persisted and not completed
        question = window.findChild(QtWidgets.QLabel, "parseReviewAssignmentQuestion")
        assert question.text() == "Which sentence in the paper cites this reference?"
        assert window.compact_progress.text() == "Review 2 of 3"
        window._action_buttons["select_claim"].click()
        window._candidate_group.buttons()[0].click()
        window.next_button.click()
        _wait(app, lambda: window._current["task_id"] == "portrait:identity")
        _wait(app, lambda: window._compact_animation is None)
        assert window._drafts["portrait:inverse"]["candidate_id"] == "claim-2"
        assert window.compact_progress.text() == "Review 3 of 3"
        assert not window.next_button.isEnabled()
        assert not persisted

        window.back_button.click()
        _wait(app, lambda: window._compact_animation is None)
        assert app.focusWidget() is cards[2]
        assert window.task_tabs.currentIndex() == 2
        assert not persisted

        # A resize during either slide settles the current transition while
        # preserving the task selection and returning to the same compact page.
        QTest.keyClick(cards[2], Qt.Key.Key_Enter)
        window.resize(1000, 620)
        app.processEvents()
        assert window._compact_animation is None
        assert window.task_tabs.currentIndex() == 2
        assert window.detail_panel.isVisible()
        assert not persisted and not completed
        window.resize(600, 620)
        app.processEvents()
        assert window.detail_panel.isVisible()
        window.back_button.click()
        window.resize(1000, 620)
        app.processEvents()
        assert window._compact_animation is None
        assert window.task_tabs.currentIndex() == 2
        window.resize(600, 620)
        app.processEvents()
        assert window.overview_scroll.isVisible()
        assert window.task_tabs.currentIndex() == 2
        assert window.overview_scroll.horizontalScrollBar().maximum() == 0
    finally:
        window.close()
        app.processEvents()


def test_parse_compact_overview_statuses_validate_draft_and_saved_answers(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6 import QtWidgets
    from core.gui.desktop import load_translations
    task = _task(
        "citation_reference_review", task_id="status:citation",
        candidates=[{"id": "ref-1"}],
    )
    window = _window(
        monkeypatch, load_tasks=lambda: [task],
        answer_task=lambda *_args: None, on_complete=lambda: None,
        review_text=load_translations("it"),
    )
    window.resize(600, 600)
    window.show()
    _wait(app, lambda: window.task_tabs.count() == 1 and window._current is not None)

    try:
        loaded = window._tasks[0]
        card = window.findChildren(
            QtWidgets.QPushButton, "parseReviewTaskCard"
        )[0]
        state_label = card.findChild(
            QtWidgets.QLabel, "parseReviewTaskState"
        )
        assert window.back_button.accessibleName() == "Tutte le revisioni"
        assert window.next_button.accessibleName() == "Successiva"
        assert state_label.text() == "Da rivedere"
        window.set_dark_theme(True)
        assert state_label.text() == "Da rivedere"
        assert card.property("status") == "pending"

        valid_draft = {
            "target_sha256": "abc123", "action": "select_reference",
            "candidate_id": "ref-1", "fields": {}, "source_texts": [],
        }
        window._drafts["status:citation"] = valid_draft
        assert window._task_choice_state(loaded) == "selected"
        window._refresh_overview_cards()
        assert state_label.text() == "Scelta effettuata"
        assert card.property("status") == "selected"

        unresolved_draft = {**valid_draft, "action": "keep_unresolved", "candidate_id": None}
        window._drafts["status:citation"] = unresolved_draft
        assert window._task_choice_state(loaded) == "unresolved"
        window._refresh_overview_cards()
        assert state_label.text() == "Irrisolta"
        assert card.property("status") == "unresolved"

        notes_only = {
            **valid_draft, "candidate_id": None,
            "fields": {"reason": "A note alone is not a decision."},
        }
        window._drafts["status:citation"] = notes_only
        assert window._task_choice_state(loaded) == "pending"
        invalid = {**valid_draft, "candidate_id": "not-a-listed-candidate"}
        window._drafts["status:citation"] = invalid
        assert window._task_choice_state(loaded) == "pending"
        stale = {**valid_draft, "target_sha256": "different-target"}
        window._drafts["status:citation"] = stale
        assert window._task_choice_state(loaded) == "pending"

        loaded["db_status"] = "answered"
        loaded["answer"] = {
            "action": "select_reference", "target_sha256": "abc123", "ref_id": "ref-1",
        }
        assert window._task_choice_state(loaded) == "selected"
        loaded["answer"] = {
            "action": "keep_unresolved", "target_sha256": "abc123",
        }
        assert window._task_choice_state(loaded) == "unresolved"
        loaded["answer"] = {
            "action": "skip_review", "target_sha256": "abc123",
            "reason": "Operator skipped this review.",
        }
        assert window._task_choice_state(loaded) == "unresolved"
        for answer in (
            {"action": "skip_review", "target_sha256": "abc123", "reason": "  "},
            {"action": "skip_review", "target_sha256": "stale", "reason": "Skipped."},
            {"action": "unknown_action", "target_sha256": "abc123"},
            None,
        ):
            loaded["answer"] = answer
            assert window._task_choice_state(loaded) == "unknown"
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize(("language", "dark"), [("it", False), ("en", True)])
def test_parse_compact_overview_cards_fit_wrapped_text_at_large_font(
    monkeypatch, language, dark,
):
    app, Qt = _qt(monkeypatch)
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtTest import QTest
    from core.gui.desktop import load_translations

    long_text = (
        "The original record preserves the author names, publication year, "
        "article title, journal details, and source wording needed for a careful "
        "human review. The reviewer compares this complete context with the "
        "citation marker and nearby sentence before deciding how the task should "
        "continue. " * 4
    )
    tasks = [
        _task(
            "reference_identity_review", task_id="geometry:identity",
            ref_number=4, ref_id="r4", raw_entry=long_text,
            title="Uncertain title", doi="10.4/example",
        ),
        _task(
            "citation_reference_review", task_id="geometry:citation",
            marker_raw="[4]", claim_id="c4", claim_text=long_text,
            candidates=[{"id": "r4", "label": "Candidate reference."}],
        ),
        _task(
            "reference_claim_review", task_id="geometry:inverse",
            ref_number=5, ref_id="r5", raw_entry=long_text,
            candidates=[{"id": "c5", "claim_text": "Candidate claim."}],
        ),
    ]
    window = _window(
        monkeypatch, load_tasks=lambda: tasks,
        answer_task=lambda *_args: None, on_complete=lambda: None,
        review_text=load_translations(language),
    )
    window._font_size = 16  # Atlante's base rule renders actual 18px Segoe UI.
    window.setFont(QtGui.QFont("Segoe UI", 18))
    window.set_dark_theme(dark)
    window.resize(600, 1200)
    window.show()
    _wait(app, lambda: window.task_tabs.count() == 3 and window._current is not None)

    try:
        window._drafts["geometry:identity"] = {
            "target_sha256": "abc123", "action": "correct_identity",
            "candidate_id": None,
            "fields": {"title": "Confirmed title", "doi": ""},
            "source_texts": [],
        }
        window._drafts["geometry:citation"] = {
            "target_sha256": "abc123", "action": "keep_unresolved",
            "candidate_id": None, "fields": {}, "source_texts": [],
        }
        window._refresh_overview_cards()

        cards = window.findChildren(QtWidgets.QPushButton, "parseReviewTaskCard")
        assert len(cards) == 3
        expected_states = ["selected", "unresolved", "pending"]
        for width in (600, 480, 740):
            window.resize(width, 1200)
            QTest.qWait(80)
            app.processEvents()
            for index, card in enumerate(cards):
                assert card.property("status") == expected_states[index]
                assert card.sizePolicy().verticalPolicy() == QtWidgets.QSizePolicy.Policy.Maximum
                layout = card.layout()
                margins = layout.contentsMargins()
                labels = card.findChildren(QtWidgets.QLabel)
                assert len(labels) == 3
                required_heights = []
                for label in labels:
                    required_height = label.heightForWidth(label.width())
                    assert required_height > 0
                    assert label.height() >= required_height, {
                        "width": width,
                        "label": label.objectName(),
                        "actual": label.height(),
                        "required": required_height,
                        "card": card.size().toTuple(),
                    }
                    label_rect = QtCore.QRect(
                        label.mapTo(card, QtCore.QPoint()), label.size()
                    )
                    assert card.rect().contains(label_rect)
                    required_heights.append(max(
                        label.minimumSizeHint().height(), required_height,
                    ))
                natural_height = max(
                    card.minimumSizeHint().height(),
                    margins.top() + margins.bottom() + sum(required_heights)
                    + max(0, layout.spacing()) * (len(required_heights) - 1)
                    + max(0, card.height() - card.contentsRect().height()) + 2,
                )
                assert 100 <= card.height() <= natural_height + 4, {
                    "width": width,
                    "card": card.size().toTuple(),
                    "natural_height": natural_height,
                }
                required_bottom = max(
                    label.y() + label.height() for label in labels
                ) + margins.bottom()
                assert card.height() >= required_bottom
                if index < len(cards) - 1:
                    gap = cards[index + 1].y() - (card.y() + card.height())
                    assert 8 <= gap <= 20, {"width": width, "gap": gap}
            assert window.overview_scroll.horizontalScrollBar().maximum() == 0

        long_context_card = cards[0]
        large_font_height = long_context_card.height()
        window._font_size = 10
        window.set_dark_theme(dark)
        QTest.qWait(80)
        app.processEvents()
        small_font_height = long_context_card.height()
        assert small_font_height < large_font_height
        window._font_size = 16
        window.set_dark_theme(dark)
        QTest.qWait(80)
        app.processEvents()
        assert long_context_card.height() > small_font_height

        context = cards[2].findChild(QtWidgets.QLabel, "parseReviewTaskContext")
        QTest.mouseClick(
            context, Qt.MouseButton.LeftButton,
            pos=QtCore.QPoint(context.width() // 2, context.height() // 2),
        )
        _wait(app, lambda: window._current["task_id"] == "geometry:inverse")
        _wait(app, lambda: window._compact_animation is None)
        assert window.detail_panel.isVisible()
    finally:
        window.close()
        app.processEvents()


def test_parse_review_tabs_keep_drafts_after_review_later_and_resume_as_batch(monkeypatch):
    app, Qt = _qt(monkeypatch)
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget

    tasks = [
        _task("citation_reference_review", task_id=f"review-{number}",
              marker_raw=f"(Example {number})", candidates=[
                  {"id": f"r{number}", "label": f"[{number}] Complete reference {number}"},
              ])
        for number in (1, 2)
    ]
    answers = []
    completed = []
    window = _window(monkeypatch, load_tasks=lambda: list(tasks),
                     answer_task=lambda *args: answers.append(args),
                     on_complete=lambda: completed.append(True))
    window.show()
    _wait(app, lambda: window._current is not None)
    row = window.findChild(QWidget, "parseReviewCandidateRow")
    _wait(app, lambda: row.isVisible())
    QTest.mouseClick(row, Qt.MouseButton.LeftButton,
                     pos=QPoint(row.width() - 8, row.height() // 2))
    assert window._candidate_group.checkedButton().property("candidate_id") == "r1"
    window._fields["reason"].setText("checked locally")
    window.task_tabs.setCurrentIndex(1)
    assert window._task_states()[0] == "draft"
    assert "Unsaved selection" in window.task_tabs.tabToolTip(0)
    window.task_tabs.setCurrentIndex(0)
    assert window._candidate_group.checkedButton().property("candidate_id") == "r1"
    assert window._fields["reason"].text() == "checked locally"
    assert window.close_button.text() == "Review later"
    assert "analysis paused" in window.close_button.toolTip()
    window.close_button.click()
    app.processEvents()
    assert answers == [] and completed == []
    assert window.isHidden()

    window.show()
    _wait(app, lambda: window._current is not None)
    assert window._candidate_group.checkedButton().property("candidate_id") == "r1"
    assert window._fields["reason"].text() == "checked locally"
    assert window._task_states()[0] == "draft"
    window.task_tabs.setCurrentIndex(1)
    window._candidate_group.buttons()[0].click()
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *_args: pytest.fail("complete decisions should resume without confirmation"),
    )
    window.resume_button.click()
    assert [task_id for task_id, _payload in answers] == ["review-1", "review-2"]
    assert completed == [True]
    window.close()
    app.processEvents()


def test_parse_review_title_bar_close_preserves_current_draft_for_reopen(monkeypatch):
    app, Qt = _qt(monkeypatch)
    task = _task("citation_reference_review", candidates=[{"id": "r1"}])
    window = _window(
        monkeypatch, load_tasks=lambda: [task], answer_task=lambda *_args: None,
        on_complete=lambda: None,
    )
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
    window.show()
    _wait(app, lambda: window._current is not None)
    window._candidate_group.buttons()[0].click()
    window.close()
    app.processEvents()
    assert window.isHidden()
    window.show()
    _wait(app, lambda: window._current is not None)
    assert window._candidate_group.checkedButton().property("candidate_id") == "r1"
    window.close()
    app.processEvents()


def test_parse_review_tabs_show_scroll_controls_when_tasks_overflow(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtWidgets import QToolButton

    tasks = [
        _task("citation_reference_review", task_id=f"review-{number}",
              marker_raw=f"({number})", candidates=[])
        for number in range(12)
    ]
    window = _window(monkeypatch, load_tasks=lambda: tasks,
                     answer_task=lambda *_: None, on_complete=lambda: None)
    window.show()
    _wait(app, lambda: window.task_tabs.count() == 12)
    assert window.task_tabs.usesScrollButtons()
    _wait(app, lambda: len([
        control for control in window.task_tabs.findChildren(QToolButton)
        if control.isVisible()
    ]) == 2)
    window.task_tabs.setCurrentIndex(11)
    assert window._current["task_id"] == "review-11"
    window.close()
    app.processEvents()


def test_parse_review_confirms_only_for_missing_tasks_and_skips_only_those(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtWidgets import QMessageBox

    tasks = [
        _task("citation_reference_review", task_id="pending-1", candidates=[{"id": "r1"}]),
        _task("reference_claim_review", task_id="pending-2", candidates=[]),
        _task("reference_identity_review", task_id="saved", db_status="answered",
              answer={"action": "keep_ambiguous"}),
    ]
    skipped = []
    completed = []
    decisions = []
    window = _window(monkeypatch, load_tasks=lambda: tasks,
                     answer_task=lambda *args: decisions.append(args),
                     skip_remaining=lambda: skipped.append(True),
                     on_complete=lambda: completed.append(True))
    window.show()
    _wait(app, lambda: window.task_tabs.count() == 3)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Cancel)
    window._candidate_group.buttons()[0].click()
    window.resume_button.click()
    assert skipped == [] and completed == []
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    window.resume_button.click()
    assert skipped == [True] and completed == [True]
    assert len(decisions) == 1
    assert decisions[0][0] == "pending-1"
    assert decisions[0][1]["ref_id"] == "r1"
    window.close()
    app.processEvents()


def test_parse_review_skip_failure_keeps_analysis_paused_and_offers_refresh(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6.QtWidgets import QMessageBox

    completed = []
    window = _window(
        monkeypatch,
        load_tasks=lambda: [_task("reference_identity_review", task_id="pending")],
        answer_task=lambda *_: None,
        skip_remaining=lambda: (_ for _ in ()).throw(RuntimeError("admission failed")),
        on_complete=lambda: completed.append(True),
    )
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    window.show()
    _wait(app, lambda: window._current is not None)
    window.resume_button.click()
    _wait(app, lambda: "admission failed" in window.status.text())
    assert completed == []
    window.close()
    app.processEvents()


def _redesign_tasks():
    return [
        _task("reference_identity_review", task_id="t1", ref_number=1, ref_id="r1",
              raw_entry="Old entry", title="Old title", doi="10.1/old"),
        _task("citation_reference_review", task_id="t2", marker_raw="[3]",
              claim_id="c3", claim_text="A claim.", candidates=[{"id": "r2", "label": "[2] Ref"}]),
        _task("footnote_source_review", task_id="t3", note_number=4, raw_note="See A and B."),
        _task("reference_claim_review", task_id="t4", ref_number=9, ref_id="r9",
              raw_entry="Lee 2020", candidates=[{"id": "c5", "label": "Claim"}]),
    ]


def _open_redesign(monkeypatch, tasks=None):
    app, _Qt = _qt(monkeypatch)
    tasks = tasks if tasks is not None else _redesign_tasks()
    window = _window(monkeypatch, load_tasks=lambda: tasks,
                     answer_task=lambda *_: None, on_complete=lambda: None)
    window.set_dark_theme(False)
    window.resize(980, 680)
    window.show()
    _wait(app, lambda: window._current is not None and window.task_tabs.count() == len(tasks))
    return app, window, tasks


def test_parse_review_summary_toggle_shows_overview_and_owns_footer_actions(monkeypatch):
    app, window, tasks = _open_redesign(monkeypatch)
    assert window.task_tabs.count() == len(tasks)
    assert [window.task_tabs.tabText(i) for i in range(4)] == [
        "1 · Identity", "2 · Citation [3]", "3 · Note 4", "4 · Source [9]",
    ]
    assert window.summary_button.isCheckable() and not window.summary_button.isChecked()
    # One counter in the header; the summary tab only flags open work.
    assert window.progress_count.text() == "0/4"
    assert window.summary_badge.isVisible() and window.summary_badge.text() == ""
    # The pinned tab is never squeezed below its label and badge.
    assert window.summary_button.width() >= (
        window.summary_label.sizeHint().width() + window.summary_badge.sizeHint().width()
    )
    assert window.summary_label.geometry().width() >= window.summary_label.sizeHint().width()
    assert window.progress_subtitle.accessibleName() == "0 of 4 decided · 4 to review"
    assert "4 to review" in window.progress_subtitle.text()
    assert window.progress_strip_host.layout().contentsMargins().left() == 0
    # Resume hints live on the summary page only.
    assert not window.status.isVisible()
    # Task view: no Review later / Resume; Previous disabled on the first task.
    assert not window.close_button.isVisible() and not window.resume_button.isVisible()
    assert window.footer_prev_button.isVisible() and not window.footer_prev_button.isEnabled()
    assert window.footer_next_button.isVisible()
    assert window.overview_scroll.isHidden()
    window.summary_button.click()
    assert window.summary_button.isChecked()
    assert window.overview_scroll.isVisible() and window.detail_panel.isHidden()
    assert window.close_button.isVisible() and window.resume_button.isVisible()
    assert not window.footer_prev_button.isVisible()
    assert window.task_tabs.property("summaryActive") is True
    # A card opens its task and leaves the Summary.
    window.findChildren(type(window.close_button), "parseReviewTaskCard")[2].click()
    assert window.task_tabs.currentIndex() == 2 and not window.summary_button.isChecked()
    assert window.detail_panel.isVisible() and not window.resume_button.isVisible()
    assert window.footer_prev_button.isEnabled()
    window.close()
    app.processEvents()


def test_parse_review_successiva_skips_decided_tasks_then_opens_summary(monkeypatch):
    app, window, tasks = _open_redesign(monkeypatch)
    # Decide task 2 (index 1) by choosing a candidate; task 0 stays undecided.
    window.task_tabs.setCurrentIndex(1)
    window._candidate_group.buttons()[0].click()
    window.task_tabs.setCurrentIndex(0)
    assert window._task_states() == ["pending", "draft", "pending", "pending"]
    window.footer_next_button.click()
    assert window.task_tabs.currentIndex() == 2  # index 1 skipped
    window.footer_next_button.click()
    assert window.task_tabs.currentIndex() == 3
    # Wraps to the first undecided task (index 0), skipping the draft.
    window.footer_next_button.click()
    assert window.task_tabs.currentIndex() == 0
    window._action_buttons["keep_ambiguous"].click()
    for index in (2, 3):
        window.task_tabs.setCurrentIndex(index)
        if index == 2:
            window._action_buttons["keep_ambiguous"].click()
        else:
            window._action_buttons["keep_unresolved"].click()
    assert "pending" not in window._task_states()
    window.footer_next_button.click()
    assert window.summary_button.isChecked() and window.overview_scroll.isVisible()
    assert window.resume_button.isVisible()
    window.close()
    app.processEvents()


def test_parse_review_status_dots_follow_draft_and_saved_state(monkeypatch):
    app, window, tasks = _open_redesign(monkeypatch)
    assert window._task_states() == ["pending"] * 4
    pending_key = window.task_tabs.tabIcon(1).cacheKey()
    window.task_tabs.setCurrentIndex(1)
    window._candidate_group.buttons()[0].click()
    assert window._task_states()[1] == "draft"
    assert window.task_tabs.tabIcon(1).cacheKey() != pending_key
    assert not window.task_tabs.tabIcon(1).isNull()
    assert window.progress_count.text() == "1/4"
    assert window.progress_subtitle.accessibleName() == "1 of 4 decided · 1 unsaved · 3 to review"
    tasks[0]["db_status"] = "answered"
    tasks[0]["answer"] = {
        "action": "keep_ambiguous", "target_sha256": "abc123",
    }
    assert window._task_states()[0] == "decided"
    window.close()
    app.processEvents()


def test_parse_review_list_menu_filters_count_and_jump(monkeypatch):
    app, window, tasks = _open_redesign(monkeypatch)
    window.task_tabs.setCurrentIndex(1)
    window._candidate_group.buttons()[0].click()  # draft: counts as decided
    assert window.list_button.accessibleName() == "List all reviews"
    window._rebuild_list_menu()
    actions = window.list_menu.actions()
    filters = [a for a in actions if a.objectName().startswith("parseReviewListFilter_")]
    assert [a.text() for a in filters] == ["All 4", "To review 3", "Decided 1"]
    assert [a.isChecked() for a in filters] == [False, True, False]  # default: To review
    listed = [a for a in actions if a.objectName() == "parseReviewListTask"]
    assert [a.data() for a in listed] == [0, 2, 3]
    assert listed[0].text().startswith("1 · Identity · ")
    window._set_list_filter("decided")  # persists across rebuilds
    window._rebuild_list_menu()
    listed = [a for a in window.list_menu.actions() if a.objectName() == "parseReviewListTask"]
    assert [a.data() for a in listed] == [1] and listed[0].isChecked()
    window._set_list_filter("all")
    window._rebuild_list_menu()
    listed = [a for a in window.list_menu.actions() if a.objectName() == "parseReviewListTask"]
    assert len(listed) == 4
    listed[3].trigger()
    assert window.task_tabs.currentIndex() == 3
    window.close()
    app.processEvents()


def test_parse_review_summary_filter_chips_and_cycle_navigation(monkeypatch):
    app, window, tasks = _open_redesign(monkeypatch)
    window.task_tabs.setCurrentIndex(1)
    window._candidate_group.buttons()[0].click()
    window.summary_button.click()
    cards = window.findChildren(type(window.close_button), "parseReviewTaskCard")
    assert [chip.text() for chip in window._filter_chips.values()] == [
        "All 4", "To review 3", "Decided 1",
    ]
    window._filter_chips["decided"].click()
    assert [card.isVisible() for card in cards] == [False, True, False, False]
    window._filter_chips["pending"].click()
    assert [card.isVisible() for card in cards] == [True, False, True, True]
    window._filter_chips["all"].click()
    # Ctrl+Tab order: Summary, task 1..N, wrapping.
    window._open_summary()
    window._cycle_view(1)
    assert not window.summary_button.isChecked() and window.task_tabs.currentIndex() == 0
    window._cycle_view(-1)
    assert window.summary_button.isChecked()
    window._cycle_view(-1)
    assert window.task_tabs.currentIndex() == 3
    window.close()
    app.processEvents()


def test_parse_review_source_box_has_no_border_and_tabs_use_underline(monkeypatch):
    app, window, _tasks = _open_redesign(monkeypatch)
    sheet = window.styleSheet()
    rule = next(
        part for part in sheet.split("}") if "QLabel#parseReviewTarget {" in part
    )
    assert "border: 0" in rule and "border: 1px" not in rule
    tab_rule = next(
        part for part in sheet.split("}")
        if part.strip().startswith("QTabBar#parseReviewTaskTabs::tab:selected")
    )
    assert "border-bottom: 2px solid #175fe6" in tab_rule
    window.set_dark_theme(True)
    assert "border-bottom: 2px solid #7ab4ff" in window.styleSheet()
    window.close()
    app.processEvents()


def test_parse_review_progress_strip_follows_states_current_and_click(monkeypatch):
    app, window, _tasks = _open_redesign(monkeypatch)
    strip = window.progress_strip
    window.task_tabs.setCurrentIndex(1)
    window._candidate_group.buttons()[0].click()
    app.processEvents()
    assert strip.states() == ["pending", "draft", "pending", "pending"]
    assert window.progress_subtitle.accessibleName() == "1 of 4 decided · 1 unsaved · 3 to review"
    assert window.progress_strip_host.isVisible()
    assert strip.accessibleDescription() == window.progress_subtitle.accessibleName()
    assert window._progress_strip_tooltip(1).startswith("2 · ")
    assert window._progress_strip_tooltip(1).endswith("Unsaved selection")
    window._open_task_index(3)
    window._sync_progress_strip()
    assert window.task_tabs.currentIndex() == 3
    window._open_summary()
    app.processEvents()
    window._sync_progress_strip()
    assert window.task_tabs.currentIndex() == 3
    window.set_dark_theme(True)
    strip.grab()
    window.close()
    app.processEvents()


def test_parse_review_single_task_has_short_bar_and_one_left_edge(monkeypatch):
    app, window, tasks = _open_redesign(monkeypatch, tasks=_redesign_tasks()[:1])
    app.processEvents()
    assert window.progress_subtitle.accessibleName() == "0 of 1 decided · 1 to review"
    assert window.progress_count.text() == "0/1"
    assert window.progress_strip_host.isVisible()
    assert window.progress_strip.width() <= 120
    # No second counter in the task body.
    assert not window.detail.findChildren(
        type(window.progress_count), "parseReviewProgress"
    )
    # Standalone: one 18px gutter for header, tabs, task and footer; the task
    # content adds no second indent.
    for layout in (
        window._header_layout, window._tab_row_layout,
        window.detail_panel.layout(), window._footer_layout,
    ):
        assert layout.contentsMargins().left() == 18
    assert window.detail_layout.contentsMargins().left() == 0
    # Embedded in the page, the page margin is the only edge.
    window._atlas_embedded = True
    window._reflow_compact_layout()
    for layout in (
        window._header_layout, window._tab_row_layout,
        window.detail_panel.layout(), window.detail_layout, window._footer_layout,
    ):
        assert layout.contentsMargins().left() == 0
    window._atlas_embedded = False
    window._reflow_compact_layout()
    # The list toggle leads the tab row, so it owns the left edge.
    assert window.list_button.mapTo(window, window.list_button.rect().topLeft()).x() == (
        window.progress_count.mapTo(window, window.progress_count.rect().topLeft()).x()
    )
    window.close()
    app.processEvents()


@pytest.mark.parametrize("language", ["it", "en"])
def test_parse_review_identity_actions_state_their_consequence(monkeypatch, language):
    app, _Qt = _qt(monkeypatch)
    from PySide6 import QtWidgets
    from core.gui.desktop import load_translations

    text = load_translations(language)
    task = _task(
        "reference_identity_review", ref_number=4, ref_id="r4",
        raw_entry="Old entry", title="Old title", doi="10.1/old",
    )
    window = _window(
        monkeypatch, load_tasks=lambda: [task],
        answer_task=lambda *args: None, on_complete=lambda: None,
        review_text=text,
    )
    window.show()
    _wait(app, lambda: window._current is not None)
    try:
        effects = [
            label.text() for label in window.detail.findChildren(
                QtWidgets.QLabel, "parseReviewActionEffect",
            )
        ]
        assert effects == [
            text["parse_review_correct_identity_effect"],
            text["parse_review_keep_ambiguous_effect"],
        ]
        assert window._selected_action() == "correct_identity"
    finally:
        window.close()
        app.processEvents()


def test_parse_review_identity_choices_are_cards_and_form_is_aligned(monkeypatch):
    app, _Qt = _qt(monkeypatch)
    from PySide6 import QtWidgets

    task = _task(
        "reference_identity_review", ref_number=4, ref_id="r4",
        raw_entry="Old entry", title="Old title", doi="10.1/old",
    )
    window = _window(
        monkeypatch, load_tasks=lambda: [task],
        answer_task=lambda *args: None, on_complete=lambda: None,
    )
    window.resize(1000, 900)
    window.show()
    _wait(app, lambda: window._current is not None)
    try:
        for width in (1000, 480):
            window.resize(width, 900)
            _wait(app, lambda: window.width() == width)
            app.processEvents()
            # Each choice is its own card: title above, help text below.
            cards = window.detail.findChildren(
                QtWidgets.QFrame, "parseReviewOptionCard"
            )
            assert len(cards) == 2
            for card in cards:
                button = card.findChild(QtWidgets.QPushButton)
                effect = card.findChild(QtWidgets.QLabel, "parseReviewActionEffect")
                assert effect.y() >= button.y() + button.height()
            container = window.findChild(QtWidgets.QWidget, "parseReviewBinaryActions")
            # Side by side when there is room, stacked in the compact layout.
            assert container.layout().direction() == (
                QtWidgets.QBoxLayout.Direction.LeftToRight if width >= 760
                else QtWidgets.QBoxLayout.Direction.TopToBottom
            )
            if width >= 760:
                assert cards[0].y() == cards[1].y() and cards[0].width() == cards[1].width()
            assert all(f.minimumHeight() >= 36 for f in window._fields.values())
            xs = {
                field.mapTo(window.detail, field.rect().topLeft()).x()
                for field in window._fields.values()
            }
            if width >= 760:
                assert len(xs) == 1 and min(xs) > 0
            else:
                assert xs == {0}
        # The task list toggle leads the tab row, before the summary tab.
        row = window._tab_row_layout
        assert row.itemAt(0).widget() is window.list_button
    finally:
        window.close()
        app.processEvents()
