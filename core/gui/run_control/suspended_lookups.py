# core/gui/run_control/suspended_lookups.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The question at the end of Resolve about archives that did not answer.

The controller remembers only the run the user chose to continue without them;
everything else stays on the desktop window.  Qt is bound lazily so this module
imports without PySide6.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from core.app.suspended_lookups import load_suspended_lookups
from core.gui.analysis.activity_text import _local_retry_time


def _summary(text: dict[str, str], found: dict[str, list[dict[str, Any]]]) -> str:
    """One line per archive: how many citations wait for it and until when."""
    lines = []
    for archive in found["archives"]:
        retry = _local_retry_time(archive["available_at"])
        lines.append(text["suspended_lookups_archive"].format(
            archive=archive["name"], count=archive["count"],
            available=text["suspended_lookups_from"].format(time=retry)
            if retry else text["suspended_lookups_no_time"],
        ))
    return "\n".join(lines)


@lru_cache(maxsize=None)
def _suspendedlookupscontroller_class(QtCore, QtWidgets):
    class SuspendedLookupsController:
        def __init__(self, window, *, text, loader=load_suspended_lookups):
            self.window = window
            self.text = text
            self.loader = loader
            self._continue_run: str | None = None

        def launch_mode(self, run_dir: str | None) -> str | None:
            """What a process started now does with archives that do not answer."""
            chosen, self._continue_run = self._continue_run, None
            if chosen is not None and chosen == run_dir:
                return "skip"
            return None if self.window.skip_manual_checks.isChecked() else "pause"

        def offer(self, run_dir: str | None) -> None:
            """Ask what to do with the run that just paused at the end of Resolve."""
            window = self.window
            if not run_dir or window._process is not None or window._run_dir != run_dir:
                return
            if window.skip_manual_checks.isChecked():  # ticked while Resolve was running
                window._resume_after_manual_skip(run_dir)
                return
            try:
                found, problem = self.loader(run_dir), ""
            except Exception as exc:
                # The choice stands without the list: the run is paused all the same.
                found, problem = {"references": [], "archives": []}, str(exc) or type(exc).__name__
            choice = self._ask(found, problem)
            if window._process is not None or window._run_dir != run_dir:
                return
            if choice == "later":
                window.phase_label.setText(self.text["suspended_lookups_paused"])
                return
            self._continue_run = run_dir if choice == "continue" else None
            window._resume_after_manual_skip(run_dir)

        def _ask(self, found, problem: str) -> str:
            text = self.text
            dialog = self.build_dialog(found, problem)
            chosen = {"choice": "later"}  # closing the window changes nothing
            for button in dialog.findChildren(QtWidgets.QPushButton):
                if button.property("choice"):
                    button.clicked.connect(lambda _checked=False, value=button.property("choice"): (
                        chosen.update(choice=value), dialog.accept(),
                    ))
            QtWidgets.QWidget.setWindowTitle(dialog, text["suspended_lookups_title"])
            dialog.exec()
            dialog.deleteLater()
            return chosen["choice"]

        def build_dialog(self, found, problem: str = ""):
            window = self.window
            text = self.text
            dialog = QtWidgets.QDialog(window)
            dialog.setObjectName("suspendedLookupsDialog")
            dialog.setModal(True)
            dialog.setFont(window.font())
            dialog.setStyleSheet(window.styleSheet())
            layout = QtWidgets.QVBoxLayout(dialog)
            layout.setContentsMargins(20, 18, 20, 18)
            layout.setSpacing(12)
            rows = found["references"]
            body = (
                text["suspended_lookups_unreadable"].format(reason=problem) if problem
                else text["suspended_lookups_body"].format(count=len(rows))
            )
            for name, value in (
                ("suspendedLookupsBody", body), ("suspendedLookupsArchives", _summary(text, found)),
            ):
                if value:
                    label = QtWidgets.QLabel(value, dialog)
                    label.setObjectName(name)
                    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                    label.setWordWrap(True)
                    layout.addWidget(label)
            if rows:
                layout.addWidget(self._table(dialog, rows), 1)
            hint = QtWidgets.QLabel(text["suspended_lookups_hint"], dialog)
            hint.setObjectName("suspendedLookupsHint")
            hint.setWordWrap(True)
            layout.addWidget(hint)
            buttons = QtWidgets.QHBoxLayout()
            buttons.setSpacing(8)
            buttons.addStretch()
            for choice in ("later", "continue", "retry"):
                button = QtWidgets.QPushButton(text[f"suspended_lookups_{choice}"], dialog)
                button.setProperty("choice", choice)
                if choice == "retry":
                    button.setObjectName("primaryButton")
                    button.setDefault(True)
                buttons.addWidget(button)
            layout.addLayout(buttons)
            dialog.resize(min(680, max(420, window.width() - 48)), 520 if rows else dialog.sizeHint().height())
            return dialog

        def _table(self, dialog, rows):
            text = self.text
            table = QtWidgets.QTableWidget(len(rows), 3, dialog)
            table.setObjectName("suspendedLookupsTable")
            table.setHorizontalHeaderLabels([
                text["suspended_lookups_number"], text["suspended_lookups_citation"],
                text["suspended_lookups_waiting_for"],
            ])
            table.setMinimumHeight(170)
            table.verticalHeader().hide()
            table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
            for index, row in enumerate(rows):
                for column, value in enumerate((row["number"], row["title"], ", ".join(row["archives"]))):
                    item = QtWidgets.QTableWidgetItem(value)
                    item.setToolTip(value)
                    table.setItem(index, column, item)
            header = table.horizontalHeader()
            modes = QtWidgets.QHeaderView.ResizeMode
            for column, mode in enumerate((modes.ResizeToContents, modes.Stretch, modes.ResizeToContents)):
                header.setSectionResizeMode(column, mode)
            return table

    return SuspendedLookupsController


def build_suspended_lookups_controller(window, QtCore, **dependencies):
    from PySide6 import QtWidgets

    return _suspendedlookupscontroller_class(QtCore, QtWidgets)(window, **dependencies)
