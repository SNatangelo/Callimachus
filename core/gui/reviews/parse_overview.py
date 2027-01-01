# core/gui/reviews/parse_overview.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Overview cards, tabs, progress strip, summary filter and task list menu."""
from __future__ import annotations

import html


def make_overview_controller(QtCore, QtGui, QtWidgets, labels, OverviewTaskCard):
    """Return the overview section controller class bound to one dialog's inputs."""

    class OverviewController:
        """Overview cards, tabs, progress strip, summary filter and task list menu.

        State stays on the window.
        """

        def __init__(self, window):
            self.window = window

        def _rebuild_overview(self):
            window = self.window
            for card in window._overview_cards:
                window.overview_layout.removeWidget(card)
                card.hide()
                card.deleteLater()
            window._overview_cards = []
            if not window._tasks:
                if window.overview_message.text() == labels["loading"]:
                    window.overview_message.show()
                else:
                    window.overview_message.setText(labels["empty"])
                    window.overview_message.show()
                return
            window.overview_message.hide()
            for index, task in enumerate(window._tasks):
                card = OverviewTaskCard(window.overview_content)
                card.setObjectName("parseReviewTaskCard")
                card.setProperty("taskId", str(task.get("task_id") or ""))
                card.setProperty("taskIndex", index)
                card.setProperty("selected", index == window.task_tabs.currentIndex())
                card.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
                card.setAutoDefault(False)
                card_layout = QtWidgets.QVBoxLayout(card)
                card_layout.setContentsMargins(12, 10, 12, 10)
                card_layout.setSpacing(6)
                title = QtWidgets.QLabel(
                    window._task_name(task, index + 1), card
                )
                title.setObjectName("parseReviewTaskTitle")
                title.setWordWrap(True)
                title.setAttribute(
                    QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
                )
                context = QtWidgets.QLabel(window._raw_target(task), card)
                context.setObjectName("parseReviewTaskContext")
                context.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                context.setWordWrap(True)
                context.setAttribute(
                    QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
                )
                state = QtWidgets.QLabel("", card)
                state.setObjectName("parseReviewTaskState")
                state.setWordWrap(True)
                state.setAttribute(
                    QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
                )
                card_layout.addWidget(title)
                card_layout.addWidget(context)
                card_layout.addWidget(state)
                card.clicked.connect(
                    lambda _checked=False, row=index: window._open_task_index(row)
                )
                window._overview_layout_insert_card(card)
                window._overview_cards.append(card)
                window._refresh_overview_card(card, task)
            window._update_overview_selection()

        def _overview_layout_insert_card(self, card):
            window = self.window
            stretch_index = max(1, window.overview_layout.count() - 1)
            window.overview_layout.insertWidget(stretch_index, card)

        def _refresh_overview_card(self, card, task):
            window = self.window
            state = window._task_choice_state(task)
            text = {
                "selected": labels["task_selected"],
                "unresolved": labels["task_unresolved"],
                "unknown": labels["task_status_unknown"],
            }.get(state, labels["pending"])
            card.setProperty("status", state)
            status_label = card.findChild(QtWidgets.QLabel, "parseReviewTaskState")
            if status_label is not None:
                status_label.setText(text)
                status_label.setProperty("status", state)
                status_label.style().unpolish(status_label)
                status_label.style().polish(status_label)
            if isinstance(card, OverviewTaskCard):
                card._schedule_content_fit()
            status_tip = window._task_tooltip(task)
            card.setToolTip(status_tip)
            card.setAccessibleName(f"{window._task_name(task, int(card.property('taskIndex')) + 1)} · {text}")
            card.setAccessibleDescription(window._raw_target(task))
            card.style().unpolish(card)
            card.style().polish(card)

        def _refresh_overview_cards(self, task_id: str | None = None):
            window = self.window
            for card in window._overview_cards:
                if task_id is not None and card.property("taskId") != task_id:
                    continue
                index = int(card.property("taskIndex"))
                if 0 <= index < len(window._tasks):
                    window._refresh_overview_card(card, window._tasks[index])
            window._update_overview_selection()

        def _update_overview_selection(self):
            window = self.window
            selected = window.task_tabs.currentIndex()
            for card in window._overview_cards:
                active = int(card.property("taskIndex")) == selected
                if card.property("selected") != active:
                    card.setProperty("selected", active)
                    card.style().unpolish(card)
                    card.style().polish(card)

        def _status_dot_icon(self, state: str):
            window = self.window
            key = (state, window._tab_accent)
            cached = window._dot_icons.get(key)
            if cached is not None:
                return cached
            ratio, size = 2, 10
            pixmap = QtGui.QPixmap(size * ratio, size * ratio)
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(pixmap)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            if state == "pending":
                pen = QtGui.QPen(QtGui.QColor("#c98a10"))
                pen.setWidthF(1.5)
                painter.setPen(pen)
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QtCore.QRectF(1.25, 1.25, 7.5, 7.5))
            else:
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.setBrush(QtGui.QColor(
                    "#218447" if state == "decided" else window._tab_accent
                ))
                painter.drawEllipse(QtCore.QRectF(0.5, 0.5, 9, 9))
            painter.end()
            result = QtGui.QIcon(pixmap)
            window._dot_icons[key] = result
            return result

        def _refresh_tab(self, index: int):
            window = self.window
            if not 0 <= index < len(window._tasks) or index >= window.task_tabs.count():
                return
            task = window._tasks[index]
            window.task_tabs.setTabText(
                index, window._task_label(task, index + 1).replace("&", "&&")
            )
            window.task_tabs.setTabIcon(
                index, window._status_dot_icon(window._task_state(task))
            )
            window.task_tabs.setTabToolTip(index, window._task_tooltip(task))

        def _refresh_progress(self):
            """Refresh dots, counters, filter chips and the summary badge."""
            window = self.window
            states = window._task_states()
            total = len(states)
            decided = sum(1 for state in states if state != "pending")
            if window.task_tabs.count() == total:
                for index in range(total):
                    window._refresh_tab(index)
            pending_count = states.count("pending")
            # The summary tab only flags open work; the header owns the count.
            window.summary_badge.setVisible(bool(pending_count))
            window._fit_summary_button()
            window.summary_button.setAccessibleName(
                f"{labels['summary']} {decided}/{total}"
            )
            window.progress_count.setText(f"{decided}/{total}" if total else "")
            parts = [
                (key, count) for key, count in (
                    ("saved", states.count("decided")),
                    ("unsaved", states.count("draft")),
                    ("pending", pending_count),
                ) if count
            ]
            sentence = " · ".join(
                [labels["decided_subtitle"].format(decided=decided, total=total)]
                + [labels["legend_" + key].format(count=count) for key, count in parts
                   if key != "saved"]
            ) if total else ""
            from core.gui.reviews.progress_strip import legend_colors
            colors = legend_colors(getattr(window, "_dark", False))
            window.progress_subtitle.setText("&nbsp;&nbsp;&nbsp;".join(
                f'<span style="color:{colors[key]}">&#9679;</span>&nbsp;'
                + html.escape(labels["legend_" + key].format(count=count))
                for key, count in parts
            ))
            window.progress_subtitle.setAccessibleName(sentence)
            window.progress_subtitle.setVisible(bool(total))
            counts = {
                "all": total, "pending": total - decided, "decided": decided,
            }
            for key, chip in window._filter_chips.items():
                chip.setText(f"{labels['filter_' + key]} {counts[key]}")
            window._apply_summary_filter(states)
            window._sync_progress_strip(states)

        def _set_summary_filter(self, key: str):
            window = self.window
            window._summary_filter = key
            window._apply_summary_filter()

        def _apply_summary_filter(self, states: list[str] | None = None):
            window = self.window
            states = window._task_states() if states is None else states
            for key, chip in window._filter_chips.items():
                if chip.isChecked() != (key == window._summary_filter):
                    chip.setChecked(key == window._summary_filter)
            for card in window._overview_cards:
                index = int(card.property("taskIndex"))
                if 0 <= index < len(states):
                    card.setVisible(
                        window._filter_matches(states[index], window._summary_filter)
                    )

        def _set_list_filter(self, key: str):
            window = self.window
            window._list_filter = key

        def _rebuild_list_menu(self):
            window = self.window
            menu = window.list_menu
            menu.clear()
            states = window._task_states()
            total = len(states)
            pending = sum(1 for state in states if state == "pending")
            counts = {"all": total, "pending": pending, "decided": total - pending}
            if window._list_filter is None:
                window._list_filter = "pending" if pending else "all"
            group = QtGui.QActionGroup(menu)
            group.setExclusive(True)
            window._list_filter_group = group
            for key in ("all", "pending", "decided"):
                action = menu.addAction(
                    f"{labels['filter_' + key]} {counts[key]}"
                )
                action.setObjectName(f"parseReviewListFilter_{key}")
                action.setCheckable(True)
                action.setChecked(key == window._list_filter)
                action.setData(key)
                group.addAction(action)
                action.triggered.connect(
                    lambda _checked=False, value=key: window._set_list_filter(value)
                )
            menu.addSeparator()
            current = (
                -1 if window._summary_visible() else window.task_tabs.currentIndex()
            )
            for index, task in enumerate(window._tasks):
                if not window._filter_matches(states[index], window._list_filter):
                    continue
                label = (
                    window._task_label(task, index + 1).replace("&", "&&")
                    + " · " + window._plain_menu_text(window._raw_target(task))
                )
                action = menu.addAction(
                    window._status_dot_icon(states[index]), label
                )
                action.setObjectName("parseReviewListTask")
                action.setCheckable(True)
                action.setChecked(index == current)
                action.setData(index)
                action.triggered.connect(
                    lambda _checked=False, row=index: window._open_task_index(row)
                )

        def _progress_strip_tooltip(self, index: int) -> str:
            window = self.window
            if not 0 <= index < len(window._tasks):
                return ""
            state = window._task_state(window._tasks[index])
            status = labels[{"decided": "task_selected", "draft": "draft"}.get(state, "pending")]
            return f"{window._plain_menu_text(window._task_label(window._tasks[index], index + 1)).replace('&&', '&')} · {status}"

        def _sync_progress_strip(self, states: list[str] | None = None):
            window = self.window
            if not hasattr(window, "progress_strip"):
                return
            states = window._task_states() if states is None else states
            window.progress_strip.set_states(states)
            current = None
            if not window._summary_visible() and 0 <= window.task_tabs.currentIndex() < len(states):
                current = window.task_tabs.currentIndex()
            window.progress_strip.set_current(current)
            window.progress_strip.setAccessibleDescription(window.progress_subtitle.accessibleName())
            # A single review keeps a short bar next to its count.
            window.progress_strip.setMaximumWidth(120 if len(states) == 1 else 16777215)
            window.progress_strip_host.setVisible(bool(states))

    return OverviewController
