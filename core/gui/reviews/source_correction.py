# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Editable source correction and explicit per-occurrence attribution."""
from __future__ import annotations

from typing import Any, Mapping
from uuid import uuid4

from core.app.source_corrections.contracts import deterministic_child_match, normalize_source_texts


_TEXT = {
    "en": {
        "title": "Separate sources", "intro": "Edit each separate source as it should appear.",
        "source": "Source {number}", "add": "Add source", "remove": "Remove",
        "process": "Process", "back": "Back", "cancel": "Cancel",
        "required": "Enter a source.", "duplicate": "This source duplicates another field.",
        "invalid": "This source contains an invalid character.",
        "attribution": "For each citation, select every source it refers to, or leave it unresolved.",
        "occurrence": "Citation {number}: {marker}", "unresolved": "Leave unresolved",
        "choose": "Select at least one source or leave this citation unresolved.",
        "automatic": "Matched by the identifier in this citation. Change the selection if needed.",
        "waiting": "Waiting for the analysis to record this request…",
        "retry": "Retry request",
        "send_error": "The request could not be recorded: {reason}",
    },
    "it": {
        "title": "Separa le fonti", "intro": "Modifica ogni fonte separata come deve apparire.",
        "source": "Fonte {number}", "add": "Aggiungi fonte", "remove": "Rimuovi",
        "process": "Elabora", "back": "Indietro", "cancel": "Annulla",
        "required": "Inserisci una fonte.", "duplicate": "Questa fonte duplica un altro campo.",
        "invalid": "Questa fonte contiene un carattere non valido.",
        "attribution": "Per ogni citazione, seleziona tutte le fonti richiamate oppure lasciala irrisolta.",
        "occurrence": "Citazione {number}: {marker}", "unresolved": "Lascia irrisolta",
        "choose": "Seleziona almeno una fonte oppure lascia irrisolta questa citazione.",
        "automatic": "Abbinamento tramite l’identificativo nella citazione. Puoi modificare la scelta.",
        "waiting": "In attesa che l'analisi registri la richiesta…",
        "retry": "Riprova richiesta",
        "send_error": "Impossibile registrare la richiesta: {reason}",
    },
}


def create_source_correction_dialog(
    QtCore, QtWidgets, target: Mapping[str, Any], *, language: str = "en",
    origin_kind: str = "source_inventory", origin_task_id: str | None = None,
    parent=None,
):
    """Create an editor; its ``submitted`` signal awaits a durable acknowledgement.

    The owner sends the emitted request to the run coordinator, then calls
    ``acknowledge``. A failed or missing acknowledgement leaves the draft open.
    """
    labels = _TEXT.get(language, _TEXT["en"])
    text = target.get("target_text")
    base = target.get("base_sha256")
    ref_id = target.get("target_ref_id")
    occurrences = target.get("occurrences")
    if not isinstance(text, str) or not text.strip() or not isinstance(base, str) or not isinstance(ref_id, str):
        raise ValueError("source correction target is incomplete")
    if not isinstance(occurrences, list) or any(
        not isinstance(row, Mapping) or not isinstance(row.get("occurrence_id"), str)
        for row in occurrences
    ):
        raise ValueError("source correction occurrences are incomplete")

    class SourceCorrectionDialog(QtWidgets.QDialog):
        submitted = QtCore.Signal(object)

        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle(labels["title"])
            self.setObjectName("sourceCorrectionDialog")
            self.resize(720, 600)
            self._rows = []
            self._choices = []
            self._request = None
            outer = QtWidgets.QVBoxLayout(self)
            self._stack = QtWidgets.QStackedWidget(self)
            outer.addWidget(self._stack, 1)
            self._edit = QtWidgets.QWidget(self)
            edit_layout = QtWidgets.QVBoxLayout(self._edit)
            intro = QtWidgets.QLabel(labels["intro"], self._edit)
            intro.setWordWrap(True)
            edit_layout.addWidget(intro)
            scroll = QtWidgets.QScrollArea(self._edit)
            scroll.setWidgetResizable(True)
            fields = QtWidgets.QWidget(scroll)
            self._field_layout = QtWidgets.QVBoxLayout(fields)
            self._field_layout.setContentsMargins(0, 0, 0, 0)
            self._field_layout.addStretch(1)
            scroll.setWidget(fields)
            edit_layout.addWidget(scroll, 1)
            self.add_button = QtWidgets.QPushButton(labels["add"], self._edit)
            self.add_button.setObjectName("sourceCorrectionAdd")
            self.add_button.clicked.connect(lambda: self._add_field(""))
            edit_layout.addWidget(self.add_button, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
            self._stack.addWidget(self._edit)
            self._attribution = QtWidgets.QWidget(self)
            attribution_layout = QtWidgets.QVBoxLayout(self._attribution)
            instruction = QtWidgets.QLabel(labels["attribution"], self._attribution)
            instruction.setWordWrap(True)
            attribution_layout.addWidget(instruction)
            self._attribution_scroll = QtWidgets.QScrollArea(self._attribution)
            self._attribution_scroll.setWidgetResizable(True)
            attribution_layout.addWidget(self._attribution_scroll, 1)
            self._stack.addWidget(self._attribution)
            self.status = QtWidgets.QLabel(self)
            self.status.setWordWrap(True)
            outer.addWidget(self.status)
            buttons = QtWidgets.QHBoxLayout()
            self.cancel_button = QtWidgets.QPushButton(labels["cancel"], self)
            self.cancel_button.clicked.connect(self.reject)
            self.back_button = QtWidgets.QPushButton(labels["back"], self)
            self.back_button.clicked.connect(self._back)
            self.process_button = QtWidgets.QPushButton(labels["process"], self)
            self.process_button.setObjectName("sourceCorrectionProcess")
            self.process_button.clicked.connect(self._process)
            buttons.addWidget(self.cancel_button)
            buttons.addStretch(1)
            buttons.addWidget(self.back_button)
            buttons.addWidget(self.process_button)
            outer.addLayout(buttons)
            self.back_button.hide()
            self._add_field(text)
            self._add_field("")

        def _add_field(self, value):
            box = QtWidgets.QWidget(self._edit)
            layout = QtWidgets.QVBoxLayout(box)
            header = QtWidgets.QHBoxLayout()
            label = QtWidgets.QLabel(box)
            remove = QtWidgets.QPushButton(labels["remove"], box)
            remove.clicked.connect(lambda: self._remove_field(box))
            header.addWidget(label)
            header.addStretch(1)
            header.addWidget(remove)
            layout.addLayout(header)
            field = QtWidgets.QPlainTextEdit(box)
            field.setPlainText(value)
            field.setMinimumHeight(85)
            layout.addWidget(field)
            error = QtWidgets.QLabel(box)
            error.setWordWrap(True)
            error.setStyleSheet("color: #b42318")
            layout.addWidget(error)
            field.textChanged.connect(error.clear)
            self._field_layout.insertWidget(self._field_layout.count() - 1, box)
            self._rows.append((box, label, field, remove, error))
            self._renumber()

        def _remove_field(self, box):
            if len(self._rows) <= 2:
                return
            row = next(row for row in self._rows if row[0] is box)
            self._rows.remove(row)
            self._field_layout.removeWidget(box)
            box.deleteLater()
            self._renumber()

        def _renumber(self):
            for index, (_box, label, field, remove, _error) in enumerate(self._rows, 1):
                label.setText(labels["source"].format(number=index))
                field.setObjectName(f"sourceCorrectionField{index}")
                remove.setObjectName(f"sourceCorrectionRemove{index}")
                remove.setEnabled(len(self._rows) > 2)

        def _validated_texts(self):
            values = [row[2].toPlainText() for row in self._rows]
            groups = {}
            for index, value in enumerate(values):
                clean = " ".join(value.split()).casefold()
                if clean:
                    groups.setdefault(clean, []).append(index)
            invalid = False
            for index, value in enumerate(values):
                error = self._rows[index][4]
                if not value.strip():
                    error.setText(labels["required"])
                elif "\0" in value:
                    error.setText(labels["invalid"])
                elif len(groups[" ".join(value.split()).casefold()]) > 1:
                    error.setText(labels["duplicate"])
                else:
                    error.clear()
                    continue
                invalid = True
            if invalid:
                return None
            return normalize_source_texts(values)

        def _build_attributions(self, values):
            content = QtWidgets.QWidget(self._attribution_scroll)
            layout = QtWidgets.QVBoxLayout(content)
            self._choices = []
            for index, occurrence in enumerate(occurrences, 1):
                evidence = occurrence.get("evidence")
                # A numeric citation keeps its marker on the claim, not on the
                # citation edge: show that one before giving up.
                marker = str(
                    occurrence.get("marker_raw")
                    or (evidence.get("marker_raw") if isinstance(evidence, Mapping) else None)
                    or "—"
                )
                group = QtWidgets.QGroupBox(labels["occurrence"].format(number=index, marker=marker), content)
                group_layout = QtWidgets.QVBoxLayout(group)
                sentence = evidence.get("sentence") if isinstance(evidence, Mapping) else None
                if isinstance(sentence, str) and sentence:
                    claim = QtWidgets.QLabel(sentence, group)
                    claim.setWordWrap(True)
                    claim.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                    group_layout.addWidget(claim)
                checks = []
                for order, value in enumerate(values):
                    check = QtWidgets.QCheckBox(value, group)
                    check.setObjectName(f"sourceCorrectionOccurrence{index}Child{order + 1}")
                    checks.append(check)
                    group_layout.addWidget(check)
                unresolved = QtWidgets.QCheckBox(labels["unresolved"], group)
                unresolved.setObjectName(f"sourceCorrectionOccurrence{index}Unresolved")
                group_layout.addWidget(unresolved)
                unresolved.toggled.connect(lambda checked, items=checks: [item.setChecked(False) for item in items] if checked else None)
                for check in checks:
                    check.toggled.connect(lambda checked, item=unresolved: item.setChecked(False) if checked else None)
                automatic, _rule = deterministic_child_match(occurrence, values)
                if automatic is not None:
                    checks[automatic].setChecked(True)
                    match_label = QtWidgets.QLabel(labels["automatic"], group)
                    match_label.setWordWrap(True)
                    group_layout.addWidget(match_label)
                error = QtWidgets.QLabel(group)
                error.setWordWrap(True)
                error.setStyleSheet("color: #b42318")
                group_layout.addWidget(error)
                self._choices.append((occurrence["occurrence_id"], checks, unresolved, error, automatic))
                layout.addWidget(group)
            layout.addStretch(1)
            self._attribution_scroll.setWidget(content)

        def _back(self):
            self.status.clear()
            self._stack.setCurrentWidget(self._edit)
            self.back_button.hide()

        def _process(self):
            if self._request is not None:
                self.submitted.emit(dict(self._request))
                return
            if self._stack.currentWidget() is self._edit:
                values = self._validated_texts()
                if values is None:
                    return
                if occurrences:
                    self._build_attributions(values)
                    self._stack.setCurrentWidget(self._attribution)
                    self.back_button.show()
                    return
            else:
                values = self._validated_texts()
                if values is None:
                    self._back()
                    return
            decisions = []
            for occurrence_id, checks, unresolved, error, automatic in self._choices:
                selected = [index for index, check in enumerate(checks) if check.isChecked()]
                if not selected and not unresolved.isChecked():
                    error.setText(labels["choose"])
                else:
                    error.clear()
                    if automatic is None or selected != [automatic] or unresolved.isChecked():
                        decisions.append({"occurrence_id": occurrence_id, "child_orders": selected})
            if any(error.text() for _id, _checks, _unresolved, error, _automatic in self._choices):
                return
            self._request = {
                "request_id": uuid4().hex, "target_ref_id": ref_id, "base_sha256": base,
                "source_texts": values, "attributions": decisions,
                "origin_kind": origin_kind, "origin_task_id": origin_task_id,
            }
            self._stack.setEnabled(False)
            self.process_button.setText(labels["retry"])
            self.back_button.setEnabled(False)
            self.cancel_button.setEnabled(False)
            self.status.setText(labels["waiting"])
            self.submitted.emit(dict(self._request))

        def reject(self):
            if self._request is None:
                super().reject()

        def closeEvent(self, event):
            if self._request is not None:
                event.ignore()
            else:
                super().closeEvent(event)

        def acknowledge(self, result):
            if self._request is None or not isinstance(result, Mapping):
                return
            if result.get("request_id") != self._request["request_id"]:
                return
            if result.get("status") in {"pending", "applied"}:
                self._request = None
                self.accept()
                return
            self._request = None
            self._stack.setEnabled(True)
            self.process_button.setText(labels["process"])
            self.back_button.setEnabled(True)
            self.cancel_button.setEnabled(True)
            self.status.setText(labels["send_error"].format(reason=str(result.get("error") or "")))

        def delivery_failed(self, reason):
            """Keep the same request identity and draft after a lost response."""
            if self._request is not None:
                self.status.setText(labels["send_error"].format(reason=str(reason)))
                self.process_button.setEnabled(True)

    return SourceCorrectionDialog()
