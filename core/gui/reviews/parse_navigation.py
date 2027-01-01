# core/gui/reviews/parse_navigation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Summary, tab and compact navigation, view chrome and keyboard cycling."""
from __future__ import annotations


def make_navigation_controller(QtCore, QtGui, labels):
    """Return the navigation section controller class bound to one dialog's inputs."""

    class NavigationController:
        """Summary, tab and compact navigation, view chrome and keyboard cycling.

        State stays on the window.
        """

        def __init__(self, window):
            self.window = window

        def _update_compact_navigation(self):
            window = self.window
            row = window.task_tabs.currentIndex() if hasattr(window, "task_tabs") else -1
            total = len(window._tasks)
            if 0 <= row < total:
                window.compact_progress.setText(labels["review_progress"].format(
                    current=row + 1, total=total
                ))
                window.next_button.setEnabled(row < total - 1)
            else:
                window.compact_progress.setText("")
                window.next_button.setEnabled(False)
            if hasattr(window, "footer_next_button"):
                window.footer_prev_button.setEnabled(0 < row < total)
                window.footer_next_button.setEnabled(0 <= row < total)
            if not hasattr(window, "compact_navigation"):
                return
            layout = window.compact_navigation.layout()
            layout.activate()
            window.back_button.setMinimumWidth(0)
            window.next_button.setMinimumWidth(0)
            back_width = window.back_button.sizeHint().width()
            next_width = window.next_button.sizeHint().width()
            window.back_button.setMinimumWidth(back_width)
            window.next_button.setMinimumWidth(next_width)
            progress_width = window.compact_progress.sizeHint().width()
            needed_width = (
                back_width + next_width + progress_width
                + 2 * layout.horizontalSpacing()
            )
            available_width = window.compact_navigation.width()
            if back_width + next_width + layout.horizontalSpacing() > available_width:
                progress_row = 2
            else:
                progress_row = 0 if needed_width <= available_width else 1
            if window._compact_progress_row != progress_row:
                for widget in (window.back_button, window.next_button, window.compact_progress):
                    layout.removeWidget(widget)
                if progress_row == 2:
                    layout.addWidget(
                        window.back_button, 0, 0, 1, 3,
                        QtCore.Qt.AlignmentFlag.AlignLeft,
                    )
                    layout.addWidget(
                        window.next_button, 1, 0, 1, 3,
                        QtCore.Qt.AlignmentFlag.AlignRight,
                    )
                else:
                    layout.addWidget(
                        window.back_button, 0, 0, QtCore.Qt.AlignmentFlag.AlignLeft,
                    )
                    layout.addWidget(
                        window.next_button, 0, 2, QtCore.Qt.AlignmentFlag.AlignRight,
                    )
                if progress_row == 0:
                    layout.addWidget(
                        window.compact_progress, 0, 1,
                        QtCore.Qt.AlignmentFlag.AlignCenter,
                    )
                else:
                    layout.addWidget(
                        window.compact_progress, progress_row, 0, 1, 3,
                        QtCore.Qt.AlignmentFlag.AlignHCenter,
                    )
                window._compact_progress_row = progress_row
                layout.activate()

        def _open_compact_task(self, row: int):
            window = self.window
            if not window._compact_mode or row < 0 or row >= len(window._tasks):
                return
            if not window._compact_detail_open:
                window._overview_focus_task_id = str(
                    window._tasks[row].get("task_id") or ""
                )
                window._overview_scroll_value = (
                    window.overview_scroll.verticalScrollBar().value()
                )
            if window.task_tabs.currentIndex() != row:
                window.task_tabs.setCurrentIndex(row)
            elif window._current is None:
                window._select_task(row)
            window._update_compact_navigation()
            if window._compact_detail_open:
                return
            window._compact_transition_target = True
            window.overview_scroll.setEnabled(False)
            window.overview_scroll.hide()
            window.compact_navigation.show()
            window.detail_panel.setEnabled(True)
            window.detail_panel.show()
            window.detail_panel.raise_()
            window.back_button.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
            window._compact_detail_open = True
            window._update_view_chrome()
            window._animate_compact_detail(opening=True)

        def _back_to_overview(self):
            window = self.window
            if not window._compact_mode or not window._compact_detail_open:
                return
            window._remember_draft()
            window._compact_transition_target = False
            window._compact_detail_open = False
            window._update_view_chrome()
            window._animate_compact_detail(opening=False)

        def _next_task(self):
            window = self.window
            if not window._compact_mode:
                return
            row = window.task_tabs.currentIndex()
            if row < 0 or row + 1 >= len(window._tasks):
                window._update_compact_navigation()
                return
            window._remember_draft()
            window._overview_focus_task_id = str(
                window._tasks[row + 1].get("task_id") or ""
            )
            window._open_compact_task(row + 1)

        # -- Summary view, tab row and footer navigation -----------------
        def _summary_visible(self) -> bool:
            """True while the workspace shows the review overview (Summary)."""
            window = self.window
            if window._compact_mode:
                return not window._compact_detail_open
            return window._summary_open or not window._tasks

        def _sync_wide_view(self):
            window = self.window
            if window.width() >= 760:
                window._apply_workspace_mode()

        def _fit_summary_button(self):
            # QPushButton's own size hint ignores the child layout that holds
            # the label and the badge, so size the pinned tab from that layout.
            window = self.window
            window._summary_layout.activate()
            hint = window._summary_layout.sizeHint()
            window.summary_button.setMinimumSize(hint)

        def _update_view_chrome(self):
            """Show footer actions that belong to the active view only."""
            window = self.window
            if not hasattr(window, "footer_next_button"):
                return
            window._sync_progress_strip()
            summary = window._summary_visible()
            subtitle = getattr(window, "_atlas_subtitle", None)
            if subtitle is not None:
                # The narrow task detail keeps its room: no file name above it.
                subtitle.setVisible(summary or not window._compact_mode)
            for button in (window.close_button, window.resume_button):
                button.setVisible(summary)
            task_nav = not summary and not window._compact_mode
            # The narrow task view keeps its room for the form; the counter
            # is repeated by the "Review n of m" line of the compact header.
            window.header_block.setVisible(summary or not window._compact_mode)
            window.footer_prev_button.setVisible(task_nav)
            window.footer_next_button.setVisible(task_nav)
            window._sync_status_visibility()
            window.summary_button.setChecked(summary)
            if window.task_tabs.property("summaryActive") != summary:
                window.task_tabs.setProperty("summaryActive", summary)
                window.task_tabs.style().unpolish(window.task_tabs)
                window.task_tabs.style().polish(window.task_tabs)

        def _summary_clicked(self):
            window = self.window
            if (
                not window._compact_mode and window._summary_visible()
                and window._tasks and window._current is not None
            ):
                window._open_task_index(window.task_tabs.currentIndex())
            else:
                window._open_summary()
            window._update_view_chrome()

        def _open_summary(self):
            window = self.window
            if window._compact_mode:
                window._back_to_overview()
                return
            window._remember_draft()
            window._summary_open = True
            window._apply_workspace_mode()

        def _open_task_index(self, index: int):
            window = self.window
            if index < 0 or index >= len(window._tasks):
                return
            if window._compact_mode:
                window._open_compact_task(index)
                return
            window._summary_open = False
            if window.task_tabs.currentIndex() != index:
                window.task_tabs.setCurrentIndex(index)
            elif window._current is None:
                window._select_task(index)
            window._apply_workspace_mode()
            window._update_overview_selection()

        def _tab_clicked(self, index: int):
            window = self.window
            if not window._compact_mode and window._summary_visible():
                window._open_task_index(index)

        def _previous_task(self):
            window = self.window
            row = window.task_tabs.currentIndex()
            if row > 0:
                window._open_task_index(row - 1)

        def _next_open_task(self):
            """Open the next task without a decision or draft, else Summary."""
            window = self.window
            total = len(window._tasks)
            row = window.task_tabs.currentIndex()
            if not 0 <= row < total:
                return
            window._remember_draft()
            states = window._task_states()
            for offset in range(1, total):
                candidate = (row + offset) % total
                if states[candidate] == "pending":
                    window._open_task_index(candidate)
                    return
            window._open_summary()

        def _install_navigation_shortcuts(self):
            window = self.window
            window._navigation_shortcuts = []
            for sequence, step in (("Ctrl+Tab", 1), ("Ctrl+Shift+Tab", -1)):
                shortcut = QtGui.QShortcut(QtGui.QKeySequence(sequence), window)
                shortcut.setContext(
                    QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut
                )
                shortcut.activated.connect(
                    lambda direction=step: window._cycle_view(direction)
                )
                window._navigation_shortcuts.append(shortcut)

        def _cycle_view(self, step: int):
            """Cycle through Summary followed by every task, wrapping."""
            window = self.window
            total = len(window._tasks)
            if total == 0:
                return
            current = (
                -1 if window._summary_visible() else window.task_tabs.currentIndex()
            )
            target = (current + 1 + step) % (total + 1) - 1
            if target < 0:
                window._open_summary()
            else:
                window._open_task_index(target)

        def _select_task(self, row: int):
            window = self.window
            window._remember_draft()
            if row < 0 or row >= len(window._tasks):
                window._current = None
                window._clear_detail()
                window._update_compact_navigation()
                return
            window._current = window._tasks[row]
            window._current_is_pending = window._task_status(window._current) == "pending"
            window._render_detail(window._current)
            window._reflow_compact_layout()
            window._update_overview_selection()
            window._update_compact_navigation()
            window._update_review_status()

    return NavigationController
