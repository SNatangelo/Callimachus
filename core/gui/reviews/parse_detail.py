# core/gui/reviews/parse_detail.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Task detail rendering: assignment target, candidate picker, fields and source boxes."""
from __future__ import annotations

from typing import Any, Mapping


def make_detail_controller(QtCore, QtWidgets, labels, review_text, on_split_source, list_split_sources, CandidateRow, CitedPassage):
    """Return the detail section controller class bound to one dialog's inputs."""

    class DetailController:
        """Task detail rendering: assignment target, candidate picker, fields and source boxes.

        State stays on the window.
        """

        def __init__(self, window):
            self.window = window

        def _clear_detail(self):
            window = self.window
            def clear_layout(layout):
                while layout.count():
                    item = layout.takeAt(0)
                    widget = item.widget()
                    if widget is not None:
                        widget.hide()
                        widget.deleteLater()
                    elif item.layout() is not None:
                        child = item.layout()
                        clear_layout(child)
                        child.deleteLater()

            clear_layout(window.detail_layout)
            window._fields = {}
            window._field_rows = {}
            window._source_fields = []
            window._source_box = None
            window._add_source_button = None
            window._remove_source_button = None
            if getattr(window, "_action_group", None) is not None:
                window._action_group.deleteLater()
            if getattr(window, "_candidate_group", None) is not None:
                window._candidate_group.deleteLater()
            window._action_group = None
            window._action_buttons = {}
            window._candidate_group = None
            window._candidate_container = None
            window._candidate_target_field = None

        def _render_detail(self, task: Mapping[str, Any]):
            window = self.window
            window._clear_detail()
            kind = task.get("review_kind")
            is_assignment = kind in {
                "citation_reference_review", "reference_claim_review",
            }
            window.decision_banner.setVisible(is_assignment and window._current_is_pending)
            row = window.task_tabs.currentIndex()
            if not is_assignment or not window._current_is_pending:
                # The header counter and the tab already give the position.
                title = QtWidgets.QLabel(window._task_name(task, None), window.detail)
                title.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                title.setWordWrap(True)
                title.setObjectName("parseReviewHeading")
                window.detail_layout.addWidget(title)
            if window._current_is_pending and not is_assignment:
                guidance_key = {
                    "citation_reference_review": "guidance_citation",
                    "reference_claim_review": "guidance_inverse",
                    "footnote_source_review": "guidance_footnote",
                    "reference_identity_review": "guidance_identity",
                }.get(kind)
                if guidance_key:
                    guidance = QtWidgets.QLabel(labels[guidance_key], window.detail)
                    guidance.setObjectName("parseReviewGuidance")
                    guidance.setWordWrap(True)
                    window.detail_layout.addWidget(guidance)
            if is_assignment:
                question_key = (
                    "question_citation" if kind == "citation_reference_review"
                    else "question_inverse"
                )
                question = QtWidgets.QLabel(labels[question_key], window.detail)
                question.setObjectName("parseReviewAssignmentQuestion")
                question.setWordWrap(True)
                window.detail_layout.addWidget(question)
            if is_assignment:
                target = window._assignment_target(task)
            else:
                raw = window._raw_target(task)
                target = QtWidgets.QLabel(f"{labels['target']}: {raw}", window.detail)
                target.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                target.setObjectName("parseReviewTarget")
                target.setWordWrap(True)
                target.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            window.detail_layout.addWidget(target)
            if is_assignment and window._current_is_pending and on_split_source is not None:
                split = QtWidgets.QPushButton(
                    (review_text or {}).get("split_source", "Split source"), window.detail,
                )
                split.setObjectName("parseReviewSplitSource")
                split.clicked.connect(window._split_assignment_source)
                window.detail_layout.addWidget(split)
                if kind == "citation_reference_review" and list_split_sources is not None:
                    all_sources = QtWidgets.QPushButton(
                        (review_text or {}).get("split_source_all", "All sources…"), window.detail,
                    )
                    all_sources.setObjectName("parseReviewAllSources")
                    all_sources.clicked.connect(window._split_any_source)
                    window.detail_layout.addWidget(all_sources)
            if not window._current_is_pending:
                saved_title = QtWidgets.QLabel(labels["saved_answer"], window.detail)
                saved_title.setObjectName("parseReviewSavedHeading")
                window.detail_layout.addWidget(saved_title)
                summary = QtWidgets.QLabel(
                    window._saved_answer_summary(task), window.detail
                )
                summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                summary.setObjectName("parseReviewSavedAnswer")
                summary.setWordWrap(True)
                summary.setTextInteractionFlags(
                    QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
                )
                window.detail_layout.addWidget(summary)
                window.detail_layout.addStretch(1)
                return
            decision_label = QtWidgets.QLabel(
                labels["candidate_references"] if kind == "citation_reference_review" else labels["choice"], window.detail
            )
            decision_label.setObjectName("parseReviewSectionHeading")
            decision_label.setWordWrap(True)
            window.detail_layout.addWidget(decision_label)
            window._action_group = QtWidgets.QButtonGroup(window.detail)
            window._action_group.setExclusive(True)
            window._action_group.buttonClicked.connect(window._action_changed)
            if kind == "citation_reference_review":
                window._binary_actions(("select_reference", "keep_unresolved"))
                window._candidate_picker(task, "ref")
            elif kind == "reference_claim_review":
                window._binary_actions(("select_claim", "keep_unresolved"))
                window._candidate_picker(task, "claim")
            elif kind == "footnote_source_review":
                options = QtWidgets.QWidget(window.detail)
                options_layout = QtWidgets.QVBoxLayout(options)
                options_layout.setContentsMargins(0, 0, 0, 0)
                for action in ("no_sources", "split_sources", "keep_ambiguous"):
                    button = QtWidgets.QRadioButton(labels[action], options)
                    button.setObjectName(f"parseReviewAction_{action}")
                    button.setProperty("action", action)
                    options_layout.addWidget(button)
                    window._action_group.addButton(button)
                    window._action_buttons[action] = button
                window.detail_layout.addWidget(options)
                window._source_box = QtWidgets.QWidget(window.detail)
                window._source_layout = QtWidgets.QVBoxLayout(window._source_box)
                window._source_layout.setContentsMargins(0, 0, 0, 0)
                window._source_fields = []
                window._add_source_field()
                window._add_source_field()
                row = QtWidgets.QHBoxLayout()
                window._add_source_button = QtWidgets.QPushButton(labels["add_source"], window.detail)
                window._add_source_button.clicked.connect(window._add_source_field)
                row.addWidget(window._add_source_button)
                window._remove_source_button = QtWidgets.QPushButton(labels["remove_source"], window.detail)
                window._remove_source_button.clicked.connect(window._remove_source_field)
                row.addWidget(window._remove_source_button)
                row.addStretch()
                window._source_layout.addLayout(row)
                window._update_source_buttons()
                window.detail_layout.addWidget(window._source_box)
            elif kind == "reference_identity_review":
                window._binary_actions(("correct_identity", "keep_ambiguous"))
                window._readonly_value("original_title", task.get("title"))
                window._readonly_value("original_doi", task.get("doi"))
                window._fields["title"] = window._line_field("title_field", None)
                window._fields["doi"] = window._line_field("doi_field", None)
            else:
                window._set_status(labels["load_error"].format(
                    reason=f"unsupported review kind: {kind}"
                ))
            window._fields["reason"] = window._line_field("reason", None)
            window._restore_draft(task)
            window._action_changed()
            window.detail_layout.addStretch(1)
            window._align_field_labels()
            if kind in {"citation_reference_review", "reference_claim_review"}:
                window._arrange_assignment_columns(target, decision_label)

        def _arrange_assignment_columns(self, target, decision_label):
            """Keep the cited passage and alternative works side by side."""
            window = self.window
            split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal, window.detail)
            split.setObjectName("parseAssignmentColumns")
            split.setChildrenCollapsible(False)
            split.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Expanding,
            )
            split.setMinimumWidth(0)
            left = QtWidgets.QFrame(split)
            left.setObjectName("parseAssignmentTarget")
            left.setMinimumHeight(340)
            left_layout = QtWidgets.QVBoxLayout(left)
            left_layout.setContentsMargins(0, 12, 24, 18)
            left_layout.setSpacing(12)
            window.detail_layout.removeWidget(target)
            left_layout.addWidget(target)
            right = QtWidgets.QWidget(split)
            right_layout = QtWidgets.QVBoxLayout(right)
            right_layout.setContentsMargins(26, 12, 0, 0)
            right_layout.setSpacing(16)
            window.detail_layout.removeWidget(decision_label)
            right_layout.addWidget(decision_label)
            candidate_heading = window._candidate_container.findChild(QtWidgets.QLabel, "parseReviewSectionHeading")
            if candidate_heading is not None:
                candidate_heading.hide()
            window.detail_layout.removeWidget(window._candidate_container)
            right_layout.addWidget(window._candidate_container)
            choice = next(iter(window._action_buttons.values())).parentWidget()
            window.detail_layout.removeWidget(choice)
            right_layout.addWidget(choice)
            reason_row = window._field_rows.get("reason")
            if reason_row is not None:
                window.detail_layout.removeItem(reason_row)
                right_layout.addLayout(reason_row)
            right_layout.addStretch()
            split.setStretchFactor(0,1)
            split.setStretchFactor(1,1)
            split.setSizes([440,440])
            window.detail_layout.insertWidget(window.detail_layout.count()-1, split,1)
            window._reflow_compact_layout()
            split.show()

        def _binary_actions(self, actions: tuple[str, str]):
            window = self.window
            container = QtWidgets.QWidget(window.detail)
            container.setObjectName("parseReviewBinaryActions")
            assignment = actions[0] in {"select_reference", "select_claim"}
            # Each identity choice states what it does to the run, under it;
            # the two cards sit side by side and stack only when compact.
            identity = actions == ("correct_identity", "keep_ambiguous")
            stacked = assignment
            row = QtWidgets.QVBoxLayout(container) if stacked else QtWidgets.QHBoxLayout(container)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8 if assignment else 10 if identity else 0)
            # Stacked choices keep their vertical order at every width.
            container.setProperty("stackedChoices", stacked)
            for action in actions:
                parent = container
                if identity:
                    # One option card per choice: title button, help text below.
                    parent = QtWidgets.QFrame(container)
                    parent.setObjectName("parseReviewOptionCard")
                    card_layout = QtWidgets.QVBoxLayout(parent)
                    card_layout.setContentsMargins(12, 12, 12, 10)
                    card_layout.setSpacing(6)
                button = QtWidgets.QPushButton(labels[action], parent)
                button.setObjectName(f"parseReviewAction_{action}")
                button.setCheckable(True)
                button.setProperty("action", action)
                button.setProperty("role", "choice")
                if assignment and action == actions[0]:
                    # Candidate radios are the visible assignment choice; keep
                    # this checked action as the draft/payload state only.
                    button.hide()
                elif identity:
                    card_layout.addWidget(button)
                    effect = QtWidgets.QLabel(labels[f"{action}_effect"], parent)
                    effect.setObjectName("parseReviewActionEffect")
                    effect.setWordWrap(True)
                    card_layout.addWidget(effect)
                    card_layout.addStretch(1)
                    row.addWidget(parent, 1)
                else:
                    row.addWidget(button, 1 if not assignment else 0)
                window._action_group.addButton(button)
                window._action_buttons[action] = button
            window.detail_layout.addWidget(container)
            window._action_buttons[actions[0]].setChecked(True)

        def _candidate_picker(self, task: Mapping[str, Any], target: str):
            window = self.window
            container = QtWidgets.QWidget(window.detail)
            container.setObjectName("parseReviewCandidateList")
            layout = QtWidgets.QVBoxLayout(container)
            layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinimumSize)
            layout.setContentsMargins(0, 0, 0, 0)
            heading = QtWidgets.QLabel(
                labels["candidate_references" if target == "ref" else "candidate_claims"],
                container,
            )
            heading.setObjectName("parseReviewSectionHeading")
            layout.addWidget(heading)
            window._candidate_group = QtWidgets.QButtonGroup(container)
            window._candidate_group.setExclusive(True)
            window._candidate_group.buttonClicked.connect(window._candidate_selected)
            candidates = task.get("candidates") or []
            for candidate in candidates:
                if not isinstance(candidate, dict) or not candidate.get("id"):
                    continue
                identifier = str(candidate["id"])
                provenance = labels["candidate_label"].format(
                    identifier=identifier,
                    origin=candidate.get("origin") or "candidate",
                    score=(
                        f"{candidate['score']:.3f}"
                        if isinstance(candidate.get("score"), (int, float))
                        else ""
                    ),
                ).strip(" ·")
                display = window._candidate_display_text(candidate, identifier)
                option = CandidateRow(container)
                option.setObjectName("parseReviewCandidateRow")
                option.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
                option.setMinimumHeight(120)
                option.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
                option.setToolTip(provenance)
                option_layout = QtWidgets.QHBoxLayout(option)
                option_layout.setContentsMargins(24, 18, 24, 18)
                option_layout.setSpacing(24)
                radio = QtWidgets.QRadioButton(
                    "", option,
                )
                radio.setObjectName(f"parseReviewCandidate_{len(window._candidate_group.buttons())}")
                radio.setProperty("candidate_id", identifier)
                radio.setProperty("candidate_origin", candidate.get("origin") or "candidate")
                radio.setProperty("candidate_score", candidate.get("score"))
                radio.setAccessibleName(display)
                radio.setToolTip(provenance)
                option.radio = radio
                window._candidate_group.addButton(radio)
                option_layout.addWidget(radio)
                description = QtWidgets.QLabel(display, option)
                description.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                description.setObjectName("parseCandidateDescription")
                description.setWordWrap(True)
                description.setSizePolicy(
                    QtWidgets.QSizePolicy.Policy.Ignored,
                    QtWidgets.QSizePolicy.Policy.Minimum,
                )
                description.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                option_layout.addWidget(description, 1)
                layout.addWidget(option)
                option._schedule_content_fit()
            window.detail_layout.addWidget(container)
            window._candidate_container = container
            window._candidate_target_field = "ref_id" if target == "ref" else "claim_id"

        def _assignment_target(self, task: Mapping[str, Any]):
            window = self.window
            container = QtWidgets.QWidget(window.detail)
            container.setObjectName("parseReviewOriginalText")
            layout = QtWidgets.QVBoxLayout(container)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(10)
            heading = QtWidgets.QLabel(labels["target"], container)
            heading.setObjectName("parseReviewSectionHeading")
            layout.addWidget(heading)
            kind = task.get("review_kind")
            if kind == "citation_reference_review":
                marker = window._recorded_text(task, "marker_raw")
                claim = window._recorded_text(task, "claim_text")
                parts = []
                if isinstance(marker, str) and marker.strip():
                    parts.append(("parseReviewCitationMarker", marker))
                else:
                    parts.append(("parseReviewMissingMarker", labels["missing_citation_marker"]))
                if isinstance(claim, str) and claim.strip():
                    parts.append(("parseReviewOriginalClaim", claim))
                else:
                    parts.append(("parseReviewMissingClaim", labels["missing_claim_text"]))
            else:
                entry = window._recorded_text(task, "raw_entry", "title")
                parts = (
                    [("parseReviewOriginalEntry", entry)] if entry is not None else
                    [("parseReviewMissingReference", labels["missing_reference_text"])]
                )
            for object_name, text in parts:
                value = (CitedPassage(text, container) if object_name == "parseReviewOriginalClaim"
                         else QtWidgets.QLabel(text, container))
                if object_name == "parseReviewOriginalClaim":
                    value.setProperty("citationMarker", task.get("marker_raw") or "")
                value.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                value.setWordWrap(True)
                value.setTextInteractionFlags(
                    QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
                )
                value.setObjectName(object_name)
                layout.addWidget(value)
            layout.addStretch(1)
            return container

        def _line_field(self, label_key: str, value: Any):
            window = self.window
            label_text = labels.get(label_key, labels["reason"])
            row = QtWidgets.QHBoxLayout()
            label = QtWidgets.QLabel(label_text, window.detail)
            label.setObjectName("parseReviewFieldLabel")
            field = QtWidgets.QLineEdit(window.detail)
            field.setMinimumHeight(36)
            field.setObjectName(f"parseReview_{label_key}")
            if isinstance(value, str):
                field.setText(value)
            field.textChanged.connect(window._remember_draft)
            row.addWidget(label)
            row.addWidget(field, 1)
            window.detail_layout.addLayout(row)
            window._field_rows[label_key] = row
            return field

        def _align_field_labels(self):
            """Give every form label one shared column width (stacked when compact)."""
            window = self.window
            labels_ = window.detail.findChildren(
                QtWidgets.QLabel, "parseReviewFieldLabel"
            )
            for label in labels_:
                label.setMinimumWidth(0)
            if window._compact_mode or not labels_:
                return
            column = max(label.sizeHint().width() for label in labels_)
            for label in labels_:
                label.setMinimumWidth(column)

        def _add_source_field(self):
            window = self.window
            field = QtWidgets.QPlainTextEdit(window.detail)
            field.setObjectName(f"parseReviewSource{len(window._source_fields) + 1}")
            field.setPlaceholderText(labels["exact_source_field"].format(
                number=len(window._source_fields) + 1
            ))
            field.setMaximumHeight(82)
            field.textChanged.connect(window._remember_draft)
            window._source_fields.append(field)
            window._source_layout.insertWidget(max(0, window._source_layout.count() - 1), field)
            window._update_source_buttons()

        def _remove_source_field(self):
            window = self.window
            if len(window._source_fields) <= 2:
                return
            field = window._source_fields.pop()
            window._source_layout.removeWidget(field)
            field.deleteLater()
            window._update_source_buttons()

        def _update_source_buttons(self):
            window = self.window
            if window._remove_source_button is not None:
                window._remove_source_button.setEnabled(len(window._source_fields) > 2)

        def _readonly_value(self, label_key: str, value: Any):
            window = self.window
            row = QtWidgets.QHBoxLayout()
            label = QtWidgets.QLabel(labels[label_key], window.detail)
            label.setObjectName("parseReviewFieldLabel")
            label.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
            display = QtWidgets.QLabel(str(value or "—"), window.detail)
            display.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            display.setObjectName(f"parseReview_{label_key}")
            display.setWordWrap(True)
            display.setTextInteractionFlags(
                QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
            )
            row.addWidget(label)
            row.addWidget(display, 1)
            window.detail_layout.addLayout(row)
            window._field_rows[label_key] = row

    return DetailController
