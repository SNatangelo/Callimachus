"""Jury model picker and action selection for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from importlib import import_module
from typing import Any

from core.gui.jury.role_select import show_selection, show_stacked_selection
from core.gui.settings.preferences import _LLM_ROLE_PREFERENCE_KEY


@lru_cache(maxsize=None)
def _jurypickercontroller_class(QtCore, QtWidgets):
    class JuryPickerController:
        def __init__(self, window, *, llm_preflight_loader, provider_check_callback, settings_loader, text):
            self.window = window
            self.llm_preflight_loader = llm_preflight_loader
            self.provider_check_callback = provider_check_callback
            self.settings_loader = settings_loader
            self.text = text

        def _set_jury_picker_parent(self, parent):
            window = self.window
            sys = import_module("core.gui.desktop").sys  # tests patch core.gui.desktop.sys
            flags = (
                window.llm_choice_dialog.windowFlags()
                if sys.platform == "darwin"
                else QtCore.Qt.WindowType.Dialog
            )
            window.llm_choice_dialog.setParent(parent, flags)

        def _show_jury_models(
            self, role: str, *, modal_parent=None, summary_mode: bool = False,
        ):
            window = self.window
            sys = import_module("core.gui.desktop").sys  # tests patch core.gui.desktop.sys
            settings_loader = self.settings_loader
            text = self.text
            _JURY1_CHOOSER_FIRST_SESSION_COMPLETE_KEY = import_module("core.gui.desktop")._JURY1_CHOOSER_FIRST_SESSION_COMPLETE_KEY
            if window._process is not None:
                return
            window._cancel_pending_jury_summary_acceptance()
            if summary_mode:
                role = str(getattr(window, "_llm_picker_role", "jury1"))
            else:
                window._llm_picker_role = role
            if not window._settings_loaded:
                if window._background_loading:
                    window._queue_load("settings", settings_loader)
                else:
                    window._apply_settings_payload(settings_loader() or {})
            window._atlante_jury_chooser.refresh_settings()
            if summary_mode:
                window._atlante_jury_chooser._show_summary_tab()
            else:
                window._atlante_jury_chooser.refresh(role)
            window._queue_selected_local_cli_checks()
            if not getattr(window, "_jury_first_session_finished_connected", False):
                window.llm_choice_dialog.finished.connect(
                    window._finish_initial_jury1_session
                )
                window._jury_first_session_finished_connected = True
            settings = QtCore.QSettings("Callimachus", "Callimachus")
            if (
                role == "jury1"
                and not summary_mode
                and not window._jury_first_jury1_session
                and not window._jury_action_selection_active
                and not settings.value(
                    _JURY1_CHOOSER_FIRST_SESSION_COMPLETE_KEY, False, type=bool,
                )
            ):
                window._jury_first_jury1_session = True
                has_saved_roles = settings.contains(_LLM_ROLE_PREFERENCE_KEY)
                has_configured_roles = any(
                    bool(selectors)
                    for selectors in window._selected_llm_roles().values()
                )
                has_loaded_roles = bool(
                    window._llm_role_preferences
                    and any(window._llm_role_preferences.values())
                )
                window._jury_initial_mirror_active = not (
                    has_saved_roles or has_configured_roles or has_loaded_roles
                )
            if summary_mode:
                window.llm_choice_dialog.setWindowTitle(
                    text.get("ai_summary_tab", "AI summary")
                )
            else:
                window.llm_choice_dialog.setWindowTitle(
                    text.get("atlas_choose_jury", "Choose Jury {number}").format(
                        number=1 if role == "jury1" else 2,
                    )
                )
            window.llm_choices.setColumnHidden(
                1, summary_mode or role != "jury1",
            )
            window.llm_choices.setColumnHidden(
                2, summary_mode or role != "jury2",
            )
            window.llm_choices.setColumnHidden(3, not summary_mode)
            window.llm_choice_dialog.setStyleSheet(window.styleSheet())
            window.llm_choice_dialog.setFont(window.font())
            if modal_parent is not None:
                if not getattr(window, "_jury_picker_parent_restore_connected", False):
                    window.llm_choice_dialog.finished.connect(
                        window._restore_jury_picker_parent
                    )
                    window._jury_picker_parent_restore_connected = True
                window._jury_picker_modal_parent = modal_parent
                window._set_jury_picker_parent(modal_parent)
            elif window.llm_choice_dialog.parentWidget() is not window:
                window._set_jury_picker_parent(window)
                window._jury_picker_modal_parent = None
            window._atlante_jury_chooser._fit_dialog_to_parent()
            window._refresh_jury_picker_check()
            backdrop = getattr(window,"_atlas_jury_backdrop",None)
            if modal_parent is None and backdrop is None:
                backdrop = QtWidgets.QWidget(window.centralWidget())
                backdrop.setObjectName("juryBackdrop")
                backdrop.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                backdrop.setStyleSheet("background-color: rgba(30, 46, 70, 75);")
                window._atlas_jury_backdrop = backdrop
            if modal_parent is None:
                backdrop.setGeometry(window.centralWidget().rect())
            modality = QtCore.Qt.WindowModality.NonModal
            if modal_parent is not None:
                modality = (
                    QtCore.Qt.WindowModality.ApplicationModal
                    if sys.platform == "darwin"
                    else QtCore.Qt.WindowModality.WindowModal
                )
            window._atlante_jury_chooser._prepare_dialog_modality(modality)
            window.llm_choice_dialog.show()
            window._atlante_jury_chooser._sync_jury_backdrop()
            window.llm_choice_dialog.raise_()
            window.llm_choice_dialog.activateWindow()

        def _finish_initial_jury1_session(self, *_args):
            window = self.window
            _JURY1_CHOOSER_FIRST_SESSION_COMPLETE_KEY = import_module("core.gui.desktop")._JURY1_CHOOSER_FIRST_SESSION_COMPLETE_KEY
            if (
                not window._jury_first_jury1_session
                or window._jury_action_selection_active
            ):
                return
            window._jury_first_jury1_session = False
            window._jury_initial_mirror_active = False
            settings = QtCore.QSettings("Callimachus", "Callimachus")
            settings.setValue(
                _JURY1_CHOOSER_FIRST_SESSION_COMPLETE_KEY, True,
            )
            settings.sync()

        def _mirror_initial_jury1_toggle(self, selector: str, checked: bool):
            window = self.window
            if (
                not window._jury_initial_mirror_active
                or window._jury_action_selection_active
                or window._llm_picker_role != "jury1"
            ):
                return
            choices = window.llm_role_choices.get(selector)
            if choices is None:
                return
            jury2 = choices[1]
            previous_block = jury2.blockSignals(True)
            window._normalizing_llm_roles = True
            try:
                jury2.setChecked(checked)
            finally:
                window._normalizing_llm_roles = False
                jury2.blockSignals(previous_block)
            if checked:
                window._llm_last_selected["jury2"] = selector
            elif window._llm_last_selected.get("jury2") == selector:
                window._llm_last_selected["jury2"] = next(
                    (item for item, (_jury1, box) in window.llm_role_choices.items()
                     if box.isChecked()),
                    None,
                )

        def _restore_jury_picker_parent(self, *_args):
            window = self.window
            modal_parent = getattr(window, "_jury_picker_modal_parent", None)
            if modal_parent is None:
                return
            window._jury_picker_modal_parent = None
            window._set_jury_picker_parent(window)
            try:
                modal_parent.raise_()
                modal_parent.activateWindow()
            except RuntimeError:
                pass

        def _jury_picker_provider(self):
            window = self.window
            if hasattr(window, "_atlante_jury_chooser"):
                return window._atlante_jury_chooser.current_provider()
            item = window.llm_choices.currentItem()
            return str(item.data(0, QtCore.Qt.ItemDataRole.UserRole) or "") if item else ""

        def _refresh_jury_picker_check(self, *_args):
            window = self.window
            llm_preflight_loader = self.llm_preflight_loader
            provider_check_callback = self.provider_check_callback
            text = self.text
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            if not hasattr(window, "llm_picker_check"):
                return
            provider = window._jury_picker_provider()
            state = window._provider_check_state.get(provider) or {}
            window.llm_picker_check.setEnabled(
                not window._load_closed and state.get("status") != "checking"
                and (provider_check_callback is not None or llm_preflight_loader is not None)
            )
            window.llm_picker_status.setText(
                f"{window._llm_provider_name(provider)}: {window._provider_status_text(provider)}"
                if provider else text["jury_picker_help"]
            )
            local_status = window._local_cli_status.get(_local_cli_route(provider))
            if local_status is not None and local_status.get("deselected") is True:
                window.llm_picker_status.setText(text.get(
                    "jury_cli_models_deselected",
                    "CLI not found. Its models were deselected in both juries.",
                ))
            from ..jury.catalog import _CLI_PROVIDERS
            window.llm_picker_check.setToolTip(
                text["provider_check_saves_tip"]
                if provider and provider_check_callback is not None
                and provider not in _CLI_PROVIDERS else ""
            )
            window.llm_picker_check.setProperty("providerCheckState", state.get("status", "idle"))
            window.llm_picker_check.style().unpolish(window.llm_picker_check)
            window.llm_picker_check.style().polish(window.llm_picker_check)
            if hasattr(window, "_atlante_jury_chooser"):
                window._atlante_jury_chooser._refresh_empty_catalog_hint()
                window._atlante_jury_chooser._refresh_cli_model_test_feedback()

        def _check_jury_models(self):
            window = self.window
            llm_preflight_loader = self.llm_preflight_loader
            provider_check_callback = self.provider_check_callback
            provider = window._jury_picker_provider()
            if provider and provider_check_callback is not None:
                window._start_provider_check(provider)
            elif llm_preflight_loader is not None:
                window._start_llm_preflight()

        def _refresh_jury_model_buttons(self):
            window = self.window
            text = self.text
            selected = window._selected_llm_roles()
            for role, button in window.jury_model_buttons.items():
                choices = selected[role]
                latest = window._llm_last_selected.get(role)
                selector = latest if latest in choices else (choices[-1] if choices else None)
                label = window._llm_option_labels.get(selector, selector) if selector else text["jury_not_selected"]
                stacked = show_stacked_selection(window, button, role)
                label = stacked or show_selection(window, button, selector, label)
                suffix = f" +{len(choices)-1}" if len(choices) > 1 and not stacked else ""
                metrics = button.fontMetrics()
                visible_label = metrics.elidedText(
                    label, QtCore.Qt.TextElideMode.ElideRight,
                    max(240, button.width() - 92 - metrics.horizontalAdvance(suffix)),
                )
                # The role is the caption above the select, not part of its text.
                button.setText(f"{visible_label}{suffix}")
                spoken = ", ".join(window._llm_option_labels.get(item, item) for item in choices) if stacked else f"{label}{suffix}"
                button.setAccessibleName(f"{text[role + '_role']}: {spoken}")
                button.setToolTip("\n".join(window._llm_option_labels.get(item, item) for item in choices) or text["jury_not_selected"])
                button.setEnabled(window._process is None)
            window._refresh_jury_action_role_buttons()

        def _refresh_jury_action_role_buttons(self):
            window = self.window
            text = self.text
            dialog = getattr(window, "_jury_action_dialog", None)
            buttons = getattr(window, "_jury_action_role_buttons", None)
            if dialog is None or buttons is None:
                return
            selected = window._selected_llm_roles()
            for role, button in buttons.items():
                choices = selected[role]
                latest = window._llm_last_selected.get(role)
                selector = latest if latest in choices else (choices[-1] if choices else None)
                label = (
                    window._llm_option_labels.get(selector, selector)
                    if selector else text["jury_not_selected"]
                )
                suffix = f" +{len(choices)-1}" if len(choices) > 1 else ""
                full_label = f"{text[role + '_role']}: {label}{suffix}"
                button.setText(button.fontMetrics().elidedText(
                    full_label, QtCore.Qt.TextElideMode.ElideRight,
                    max(1, button.width() - 24),
                ))
                button.setAccessibleName(full_label)
                button.setToolTip(
                    "\n".join(window._llm_option_labels.get(item, item) for item in choices)
                    or text["jury_not_selected"]
                )

        def _begin_jury_action_selection(self):
            window = self.window
            if window._jury_action_selection_transaction is not None:
                return False
            preferences_loaded = window._llm_role_preferences_loaded
            preferences_before = window._llm_role_preferences
            if not window._llm_role_preferences_loaded:
                window._llm_role_preferences = window._load_llm_role_preferences()
                window._llm_role_preferences_loaded = True
            preferences = window._llm_role_preferences
            has_saved_roles = bool(
                preferences
                and any(preferences.get(role) for role in ("jury1", "jury2"))
            )
            original_roles = window._selected_llm_roles()
            transaction = {
                "roles": original_roles,
                "has_saved_roles": has_saved_roles or any(original_roles.values()),
                "last_selected": dict(window._llm_last_selected),
                "preferences": (
                    None if preferences_before is None else {
                        role: set(selectors) for role, selectors in preferences_before.items()
                    }
                ),
                "preferences_loaded": preferences_loaded,
                "preferences_invalid": window._llm_role_preferences_invalid,
            }
            window._jury_action_selection_transaction = transaction
            window._jury_action_selection_active = True
            return True

        def _finish_jury_action_selection(
            self, *, confirmed: bool, preview: Mapping[str, Any] | None = None,
        ) -> bool:
            window = self.window
            text = self.text
            transaction = window._jury_action_selection_transaction
            if transaction is None:
                return False
            if confirmed and not transaction["has_saved_roles"]:
                window._jury_action_selection_active = False
                overlay_saved = window._persist_selected_llm_overlay(
                    preview if isinstance(preview, Mapping) else {}
                )
                preferences_saved = overlay_saved and window._save_llm_role_preferences()
                if not preferences_saved:
                    window._jury_action_selection_transaction = None
                    window._restore_jury_action_selection(transaction)
                    QtWidgets.QMessageBox.warning(
                        window, text["llm_role_save_failed_title"],
                        text["llm_role_save_failed"],
                    )
                    return False
                window._jury_action_selection_transaction = None
                window._record_unsaved_llm_overlay(True)
                window._refresh_llm_status(preview=preview)
                return True
            window._jury_action_selection_transaction = None
            window._restore_jury_action_selection(transaction)
            return bool(confirmed)

        def _restore_jury_action_selection(self, transaction):
            window = self.window
            window._jury_action_selection_active = False
            window._llm_role_preferences = transaction["preferences"]
            window._llm_role_preferences_loaded = transaction["preferences_loaded"]
            window._llm_role_preferences_invalid = transaction["preferences_invalid"]
            window._llm_last_selected = dict(transaction["last_selected"])
            window._set_llm_role_selection(
                transaction["roles"], last_selected=transaction["last_selected"]
            )

        def _focus_jury_search_target(self, provider, name):
            window = self.window
            chooser = getattr(window, "_atlante_jury_chooser", None)
            if chooser is None or chooser.current_provider() != provider:
                return
            target = getattr(chooser, "_chooser_editors", {}).get(name)
            if target is None:
                target = window._settings_editors.get(name)
            if target is None:
                return
            window._reveal_settings_search_control(chooser.content_scroll, target)

    return JuryPickerController


def build_jury_picker_controller(window, QtCore, QtWidgets, **dependencies):
    return _jurypickercontroller_class(QtCore, QtWidgets)(window, **dependencies)
