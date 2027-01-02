"""History verify fork: jury role selection dialog and fork launch for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any

from core.gui.analysis.commands import _command_spec


@lru_cache(maxsize=None)
def _historyforkcontroller_class(QtCore, QtWidgets):
    class HistoryForkController:
        def __init__(self, window, *, history_loader, text, verify_fork_command_builder, verify_fork_options_loader, verify_fork_selector, verify_selection_preview_enabled):
            self.window = window
            self.history_loader = history_loader
            self.text = text
            self.verify_fork_command_builder = verify_fork_command_builder
            self.verify_fork_options_loader = verify_fork_options_loader
            self.verify_fork_selector = verify_fork_selector
            self.verify_selection_preview_enabled = verify_selection_preview_enabled

        def _select_verify_fork_roles(
            self, options: Sequence[Mapping[str, Any]]
        ) -> tuple[dict[str, list[str]], dict[str, Any]] | None:
            window = self.window
            text = self.text
            verify_fork_selector = self.verify_fork_selector
            verify_selection_preview_enabled = self.verify_selection_preview_enabled
            if not window._begin_jury_action_selection():
                return None
            summary_config_disabled = {
                "enabled": False,
                "backend": None,
                "model": None,
                "language": "it" if str(window._language).lower().startswith("it") else "en",
            }
            available = list(options)
            known = {
                str(item.get("selector") or "") for item in available
                if isinstance(item, Mapping)
            }
            for selector in window.llm_role_choices:
                if selector in known:
                    continue
                available.append({
                    "selector": selector,
                    "label": window._llm_option_labels.get(selector, selector),
                })
                known.add(selector)
            if verify_fork_selector is not None:
                selected = verify_fork_selector(available)
                if selected is None:
                    window._finish_jury_action_selection(confirmed=False)
                    return None
                if not isinstance(selected, Mapping):
                    window._finish_jury_action_selection(confirmed=False)
                    return None
                normalized = {
                    role: list(dict.fromkeys(
                        str(item).strip() for item in selected.get(role, ())
                        if str(item).strip()
                    ))
                    for role in ("jury1", "jury2")
                }
                window._set_llm_role_selection(normalized)
                if not any(normalized.values()):
                    window._finish_jury_action_selection(confirmed=False)
                    return None
                preview = window._selected_llm_preview()
                if verify_selection_preview_enabled and not preview.get("available"):
                    window._finish_jury_action_selection(confirmed=False)
                    return None
                if not window._finish_jury_action_selection(
                    confirmed=True, preview=preview
                ):
                    return None
                return normalized, summary_config_disabled

            dialog = QtWidgets.QDialog(window)
            dialog.setObjectName("verifyForkRoleDialog")
            dialog.setWindowTitle(text["rerun_verify"])
            dialog.setStyleSheet(window.styleSheet())
            dialog.setFont(window.font())
            dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
            bounds = window.screen().availableGeometry()
            max_width = max(1, min(bounds.width() - 32, window.width() - 32))
            max_height = max(1, min(bounds.height() - 32, window.height() - 32))
            dialog.setMaximumSize(max_width, max_height)
            dialog.resize(min(600, max_width), min(340, max_height))
            layout = QtWidgets.QVBoxLayout(dialog)
            layout.setContentsMargins(16, 16, 16, 16)
            scroll = QtWidgets.QScrollArea(dialog)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            body = QtWidgets.QWidget(scroll)
            body_layout = QtWidgets.QVBoxLayout(body)
            body_layout.setContentsMargins(0, 0, 0, 0)
            explanation = QtWidgets.QLabel(text["select_verify_backends"], body)
            explanation.setWordWrap(True)
            body_layout.addWidget(explanation)
            role_buttons = QtWidgets.QVBoxLayout()
            window._jury_action_dialog = dialog
            window._jury_action_role_buttons = {}
            for role in ("jury1", "jury2"):
                button = QtWidgets.QPushButton(dialog)
                button.setObjectName(f"verifyFork{role.title()}Button")
                button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
                button.installEventFilter(window)
                button.clicked.connect(
                    lambda _checked=False, role=role: window._show_jury_models(
                        role, modal_parent=dialog
                    )
                )
                window._jury_action_role_buttons[role] = button
                role_buttons.addWidget(button)
            body_layout.addLayout(role_buttons)
            summary_row = QtWidgets.QHBoxLayout()
            summary_enabled = QtWidgets.QCheckBox(
                text.get("ai_summary_enabled", "AI summary"), body,
            )
            summary_enabled.setObjectName("verifyForkSummaryEnabled")
            summary_model_button = QtWidgets.QPushButton(body)
            summary_model_button.setObjectName("verifyForkSummaryModel")
            summary_model_button.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Ignored,
                QtWidgets.QSizePolicy.Policy.Fixed,
            )
            summary_model_button.installEventFilter(window)
            summary_model_button.setEnabled(False)
            summary_row.addWidget(summary_enabled)
            summary_row.addWidget(summary_model_button, 1)
            body_layout.addLayout(summary_row)
            summary_status = QtWidgets.QLabel(body)
            summary_status.setObjectName("verifyForkSummaryStatus")
            summary_status.setWordWrap(True)
            summary_status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            summary_status.setVisible(False)
            body_layout.addWidget(summary_status)
            body_layout.addStretch(1)
            scroll.setWidget(body)
            layout.addWidget(scroll, 1)
            had_summary_override = hasattr(
                window, "_jury_action_summary_enabled_override",
            )
            previous_summary_override = getattr(
                window, "_jury_action_summary_enabled_override", None,
            )
            window._jury_action_summary_enabled_override = False
            window._jury_action_summary_model_button = summary_model_button
            chooser = getattr(window, "_atlante_jury_chooser", None)
            if chooser is not None:
                chooser._update_header_role()
            window._refresh_ai_summary_models()

            def set_action_summary_enabled(enabled):
                if not enabled:
                    window._cancel_pending_jury_summary_acceptance(dialog)
                    summary_status.clear()
                    summary_status.setVisible(False)
                window._jury_action_summary_enabled_override = bool(enabled)
                summary_model_button.setEnabled(bool(enabled))
                if chooser is not None:
                    chooser._update_header_role()

            summary_enabled.toggled.connect(set_action_summary_enabled)
            def choose_action_summary_model():
                window._cancel_pending_jury_summary_acceptance(dialog)
                summary_status.clear()
                summary_status.setVisible(False)
                window._show_jury_models(
                    str(getattr(window, "_llm_picker_role", "jury1")),
                    modal_parent=dialog, summary_mode=True,
                )

            summary_model_button.clicked.connect(
                lambda _checked=False: choose_action_summary_model()
            )
            window._refresh_jury_action_role_buttons()
            buttons = QtWidgets.QDialogButtonBox(
                QtWidgets.QDialogButtonBox.StandardButton.Ok
                | QtWidgets.QDialogButtonBox.StandardButton.Cancel,
                parent=dialog,
            )
            buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText(
                text["verify_fork_continue"]
            )
            buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText(text["atlas_cancel"])
            continue_button = buttons.button(
                QtWidgets.QDialogButtonBox.StandardButton.Ok,
            )

            scroll_bar = scroll.verticalScrollBar()
            notice_left = {"text": None}  # the notice the user scrolled away from

            def leave_summary_notice(*_action):
                notice_left["text"] = summary_status.text()

            def reveal_summary_notice(*_range):
                # The notice ends the scrolled body: without this it appears
                # below the fold. One taller than the view shows its start.
                # isVisible() is still False while the label is being shown.
                if (not summary_status.isHidden()
                        and summary_status.text() != notice_left["text"]):
                    scroll_bar.setValue(
                        min(scroll_bar.maximum(), summary_status.y()),
                    )

            scroll_bar.rangeChanged.connect(reveal_summary_notice)
            scroll_bar.actionTriggered.connect(leave_summary_notice)

            def show_summary_notice(message: str):
                notice_left["text"] = None
                summary_status.setText(str(message))
                summary_status.setVisible(bool(message))
                # The same notice asked again changes no range.
                reveal_summary_notice()

            def continue_verify_action():
                if summary_enabled.isChecked():
                    selector = str(
                        getattr(window, "_ai_summary_selector", "") or "",
                    )
                    backend, separator, model = selector.partition(":")
                    if not separator or not backend or not model:
                        show_summary_notice(text["ai_summary_model_required"])
                        return
                    eligible = window._verify_action_summary_selector_eligible(
                        selector,
                    )
                    if not eligible and window._summary_catalog_pending_for(selector):
                        label = window._ai_summary_selection_label(selector)
                        show_summary_notice(
                            text["ai_summary_catalog_checking"].format(model=label),
                        )
                        continue_button.setEnabled(False)
                        window._jury_action_summary_pending = {
                            "dialog": dialog,
                            "selector": selector,
                            "summary_enabled": summary_enabled,
                            "continue_button": continue_button,
                            "status_label": summary_status,
                        }
                        return
                    if not eligible:
                        show_summary_notice(
                            window._summary_unavailable_notice(selector),
                        )
                        return
                show_summary_notice("")
                dialog.accept()

            buttons.accepted.connect(continue_verify_action)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            buttons.ensurePolished()
            margins = layout.contentsMargins()
            if buttons.minimumSizeHint().width() + margins.left() + margins.right() > max_width:
                buttons.setOrientation(QtCore.Qt.Orientation.Vertical)
            try:
                accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
                if not accepted:
                    window._finish_jury_action_selection(confirmed=False)
                    return None
                selected = window._selected_llm_roles()
                valid_selectors = {
                    str(item.get("selector") or "") for item in available
                } | set(window.llm_role_choices)
                if (
                    not any(selected.values())
                    or any(selector not in valid_selectors for values in selected.values() for selector in values)
                ):
                    window._finish_jury_action_selection(confirmed=False)
                    window._show_provider_check_warning(text["jury_readiness_invalid"])
                    return None
                preview = window._selected_llm_preview()
                if verify_selection_preview_enabled and not preview.get("available"):
                    window._finish_jury_action_selection(confirmed=False)
                    window._show_provider_check_warning(text["jury_readiness_invalid"])
                    return None
                summary_config = dict(summary_config_disabled)
                if summary_enabled.isChecked():
                    selector = str(
                        getattr(window, "_ai_summary_selector", "") or "",
                    )
                    backend, separator, model = selector.partition(":")
                    eligible = window._verify_action_summary_selector_eligible(
                        selector,
                    )
                    if not separator or not backend or not model or not eligible:
                        window._finish_jury_action_selection(confirmed=False)
                        window._show_provider_check_warning(
                            window._summary_unavailable_notice(selector)
                            if separator and backend and model
                            else text["ai_summary_model_required"],
                        )
                        return None
                    summary_config = {
                        "enabled": True,
                        "backend": backend,
                        "model": model,
                        "language": summary_config_disabled["language"],
                    }
                if not window._finish_jury_action_selection(
                    confirmed=True, preview=preview
                ):
                    return None
                return selected, summary_config
            finally:
                dialog.deleteLater()
                window._cancel_pending_jury_summary_acceptance(dialog)
                window._jury_action_dialog = None
                window._jury_action_role_buttons = None
                window._jury_action_summary_model_button = None
                if had_summary_override:
                    window._jury_action_summary_enabled_override = previous_summary_override
                else:
                    window.__dict__.pop("_jury_action_summary_enabled_override", None)
                if chooser is not None:
                    chooser._update_header_role()

        def _fork_selected_history_verify(self):
            window = self.window
            history_loader = self.history_loader
            text = self.text
            verify_fork_command_builder = self.verify_fork_command_builder
            verify_fork_options_loader = self.verify_fork_options_loader
            if window._guided_window is not None:
                return
            if window._parse_review_host.is_kept:
                window._parse_review_host.bring_to_front()
                return
            if window._console_controller.is_running:
                QtWidgets.QMessageBox.warning(
                    window, text["tab_history"], text["commands_status_busy_commands"]
                )
                return
            if window._process is not None:
                QtWidgets.QMessageBox.warning(
                    window, text["tab_history"], text["verify_fork_process_active"]
                )
                return
            selected_row = window._single_history_action_row()
            if not isinstance(selected_row, Mapping):
                return
            selected_run_dir = str(selected_row.get("run_dir") or "")
            try:
                current_row = next(
                    (
                        row for row in (history_loader() or ())
                        if str(row.get("run_dir") or "") == selected_run_dir
                    ),
                    None,
                )
            except (OSError, RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(
                    window, text["tab_history"], str(exc)
                )
                return
            if (
                not isinstance(current_row, Mapping)
                or not window._history_row_is_verify_forkable(current_row)
            ):
                window.history_verify_fork_button.setEnabled(False)
                QtWidgets.QMessageBox.warning(
                    window, text["tab_history"], text["verify_fork_unavailable"]
                )
                return
            try:
                options = list(verify_fork_options_loader() or ())
            except (OSError, RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(
                    window, text["tab_history"], str(exc)
                )
                return
            selection = window._select_verify_fork_roles(options)
            if not selection:
                return
            selected_roles, summary_config = selection
            if verify_fork_command_builder is None:
                return
            try:
                result = verify_fork_command_builder(
                    current_row, selected_roles, dict(window._llm_catalogs)
                )
                command, run_dir, environment = _command_spec(result)
            except (OSError, RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(
                    window, text["tab_history"], str(exc)
                )
                return
            if command:
                if run_dir:
                    window._summary_launch_config_by_dir[run_dir] = summary_config
                    if environment:
                        window._run_environment_by_dir[run_dir] = dict(environment)
                    if run_dir != selected_run_dir:
                        window.set_run_dir(selected_run_dir)
                    window._pending_child_source_dir = run_dir if run_dir != selected_run_dir else None
                    window.set_run_dir(run_dir)
                    window._verify_fork_parent = (run_dir, selected_run_dir)
                window.navigation.setCurrentRow(0)
                readiness_level = str(
                    (environment or {}).get(
                        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL",
                        window._selected_jury_level(),
                    )
                )
                started = window._start_process(
                    command,
                    environment=environment,
                    readiness_selection=(selected_roles, readiness_level),
                )
                if started is False and run_dir and run_dir != selected_run_dir:
                    # Nothing was launched, so the child folder does not exist.
                    window._leave_uncreated_verify_fork()

        def _leave_uncreated_verify_fork(self) -> bool:
            """Go back to the run the user selected when its child was never created."""
            window = self.window
            child_dir, parent_dir = window._verify_fork_parent or ("", "")
            window._verify_fork_parent = None
            if (
                not child_dir or child_dir == parent_dir
                or window._run_dir != child_dir or os.path.lexists(child_dir)
            ):
                return False
            window._summary_launch_config_by_dir.pop(child_dir, None)
            window._run_environment_by_dir.pop(child_dir, None)
            if window._pending_child_source_dir == child_dir:
                window._pending_child_source_dir = None
            window.set_run_dir(parent_dir)
            return True

    return HistoryForkController


def build_history_fork_controller(window, QtCore, QtWidgets, **dependencies):
    return _historyforkcontroller_class(QtCore, QtWidgets)(window, **dependencies)
