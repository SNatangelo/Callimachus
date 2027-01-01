"""Jury role choices, preferences and overlay for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from functools import lru_cache
from importlib import import_module
from typing import Any

from core.gui.cli_presence import cli_missing
from core.gui.settings.preferences import (
    _LLM_ROLE_PREFERENCE_KEY,
    _is_secret_setting_name,
)


@lru_cache(maxsize=None)
def _juryrolescontroller_class(QtCore, QtWidgets):
    class JuryRolesController:
        def __init__(self, window, *, settings_saver, text, verify_candidates_loader, verify_catalog_preview_loader, verify_selection_preview_loader):
            self.window = window
            self.settings_saver = settings_saver
            self.text = text
            self.verify_candidates_loader = verify_candidates_loader
            self.verify_catalog_preview_loader = verify_catalog_preview_loader
            self.verify_selection_preview_loader = verify_selection_preview_loader

        def _refresh_llm_choices(self):
            window = self.window
            text = self.text
            verify_candidates_loader = self.verify_candidates_loader
            existing_states = {
                selector: (jury1.isChecked(), jury2.isChecked())
                for selector, (jury1, jury2) in window.llm_role_choices.items()
            }
            for checkbox in window._ai_summary_choice_group.buttons():
                window._ai_summary_choice_group.removeButton(checkbox)
            window._ai_summary_choices = {}
            if not window._llm_role_preferences_loaded:
                window._llm_role_preferences = window._load_llm_role_preferences()
                window._llm_role_preferences_loaded = True
            selected_item = window.llm_choices.currentItem()
            selected_provider = selected_item.data(0, QtCore.Qt.ItemDataRole.UserRole) if selected_item else None
            window.llm_choices.clear()
            window._llm_option_labels = {}
            window.llm_role_choices: dict[str, tuple[Any, Any]] = {}
            window._llm_checkbox_cells = {}
            options = list(verify_candidates_loader() or ())
            known_selectors = {
                str(option.get("selector") or "") for option in options
                if isinstance(option, Mapping)
            }
            for provider_id, catalog in window._llm_catalogs.items():
                for option in catalog.get("options", ()):
                    if not isinstance(option, Mapping):
                        continue
                    selector = str(option.get("selector") or "")
                    if not selector or selector in known_selectors:
                        continue
                    discovered = dict(option)
                    discovered["configured"] = bool(discovered.get("configured"))
                    discovered["_catalog_provider"] = provider_id
                    options.append(discovered)
                    known_selectors.add(selector)
            # Keep remembered choices visible across fresh launches, even if
            # their provider has yet to populate its catalog in this session.
            unsaved_overlay_selectors = window._unsaved_llm_overlay_selectors()
            saved_jury_selectors = set().union(
                *(window._llm_role_preferences or {}).values()
            ) - unsaved_overlay_selectors
            saved_selectors = set(saved_jury_selectors)
            summary_selector = str(getattr(window, "_ai_summary_selector", "") or "")
            if summary_selector:
                saved_selectors.add(summary_selector)
            for selector in sorted(saved_selectors - known_selectors):
                backend, _, model = selector.partition(":")
                if backend and model:
                    label = (
                        f"{window._llm_provider_name(backend)}: {model}"
                        if selector == summary_selector else selector
                    )
                    options.append({
                        "selector": selector, "backend": backend, "label": label,
                        "_summary_remembered_only": (
                            selector == summary_selector
                            and selector not in saved_jury_selectors
                        ),
                    })
            def initial_role_states(option, selector):
                if selector in existing_states:
                    return existing_states[selector]
                if window._llm_role_preferences is not None:
                    remembered = selector not in unsaved_overlay_selectors
                    return (
                        remembered
                        and selector in window._llm_role_preferences["jury1"],
                        remembered
                        and selector in window._llm_role_preferences["jury2"],
                    )
                return (
                    bool(option.get("jury1_selected", False)),
                    bool(option.get("jury2_selected", False)),
                )

            # A missing CLI offers nothing. A model still ticked stays listed,
            # so a choice is never dropped without the user seeing it.
            options = [
                option for option in options
                if not cli_missing(window, option.get("backend")
                                   or str(option.get("selector") or "").partition(":")[0])
                or any(initial_role_states(option, str(option.get("selector") or "")))
            ]
            groups = {}
            def provider_id(option):
                value = str(option.get("_catalog_provider") or option.get("backend") or str(option.get("selector") or "").partition(":")[0])
                return {"ollama_local": "ollama", "freetoken_authenticated": "freetoken", "antigravity_cli": "antigravity"}.get(value, value)

            for provider in sorted({provider_id(option) for option in options if option.get("selector")}, key=lambda value: (
                {"codex_cli": 0, "claude_cli": 1, "openai_compatible": 2}.get(value, 3),
                window._llm_provider_name(value).casefold(),
            )):
                group = QtWidgets.QTreeWidgetItem([window._llm_provider_name(provider)])
                group.setData(0, QtCore.Qt.ItemDataRole.UserRole, provider)
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                window.llm_choices.addTopLevelItem(group)
                group.setExpanded(True)
                groups[provider] = group
            for option in options:
                selector = str(option.get("selector") or "")
                if not selector:
                    continue
                label = str(option.get("label") or selector)
                provider = provider_id(option)
                item = QtWidgets.QTreeWidgetItem(groups[provider], [label])
                item.setToolTip(0, label)
                item.setData(0, QtCore.Qt.ItemDataRole.UserRole, provider)
                item.setData(0, QtCore.Qt.ItemDataRole.UserRole + 1, selector)
                window._llm_option_labels[selector] = label

                jury1_selected, jury2_selected = initial_role_states(option, selector)
                summary_remembered_only = bool(
                    option.get("_summary_remembered_only")
                )
                jury1 = QtWidgets.QCheckBox("", window.llm_choices)
                jury1.setChecked(jury1_selected)
                jury1.setProperty(
                    "summaryRememberedOnly", summary_remembered_only,
                )
                jury1.setEnabled(not summary_remembered_only or jury1_selected)
                jury1.setAccessibleName(f"{selector}: {text['jury1_role']}")
                jury1.setAccessibleDescription(text["jury1_lane_tip"])
                jury1.setToolTip(text["jury1_lane_tip"])
                jury1.toggled.connect(
                    lambda checked, selector=selector: window._on_llm_role_toggled(
                        selector, checked, "jury1"
                    )
                )
                jury2 = QtWidgets.QCheckBox("", window.llm_choices)
                jury2.setChecked(jury2_selected)
                jury2.setProperty(
                    "summaryRememberedOnly", summary_remembered_only,
                )
                jury2.setEnabled(not summary_remembered_only or jury2_selected)
                jury2.setAccessibleName(f"{selector}: {text['jury2_role']}")
                jury2.setAccessibleDescription(text["jury2_lane_tip"])
                jury2.setToolTip(text["jury2_lane_tip"])
                jury2.toggled.connect(
                    lambda checked, selector=selector: window._on_llm_role_toggled(
                        selector, checked, "jury2"
                    )
                )
                window.llm_choices.setItemWidget(item, 1, window._llm_checkbox_cell(jury1))
                window.llm_choices.setItemWidget(item, 2, window._llm_checkbox_cell(jury2))
                window.llm_role_choices[selector] = (jury1, jury2)
                summary = QtWidgets.QCheckBox("", window.llm_choices)
                summary.setAccessibleName(
                    f"{selector}: {text.get('ai_summary_tab', 'AI summary')}"
                )
                summary_help = text.get(
                    "ai_summary_help",
                    "Choose this model for the optional AI summary.",
                )
                summary.setAccessibleDescription(summary_help)
                summary.setToolTip(summary_help)
                window._ai_summary_choice_group.addButton(summary)
                summary.setChecked(
                    selector == str(getattr(window, "_ai_summary_selector", "") or "")
                )
                summary.toggled.connect(
                    lambda checked, selector=selector:
                    window._on_ai_summary_selection_toggled(selector, checked)
                )
                window.llm_choices.setItemWidget(
                    item, 3, window._llm_checkbox_cell(summary),
                )
                window._ai_summary_choices[selector] = summary
            window._normalize_single_active_model()
            if hasattr(window, "_atlante_jury_chooser"):
                window._atlante_jury_chooser._session_ctl.models_listed()
            if groups:
                window.llm_choices.setCurrentItem(groups.get(selected_provider) or window.llm_choices.topLevelItem(0))
            window._refresh_jury_model_buttons()
            window._refresh_ai_summary_models()
            if hasattr(window, "_atlante_jury_chooser"):
                window._atlante_jury_chooser.refresh()

        def _load_llm_role_preferences(self) -> dict[str, set[str]] | None:
            window = self.window
            read_llm_role_preferences = import_module("core.gui.desktop").read_llm_role_preferences
            try:
                return read_llm_role_preferences()
            except ValueError:
                window._llm_role_preferences_invalid = True
                return {"jury1": set(), "jury2": set()}

        def _save_llm_role_preferences(self) -> bool:
            window = self.window
            selected = window._selected_llm_roles()
            settings = QtCore.QSettings("Callimachus", "Callimachus")
            settings.setValue(
                _LLM_ROLE_PREFERENCE_KEY,
                json.dumps(selected, separators=(",", ":")),
            )
            settings.sync()
            if settings.status() != QtCore.QSettings.Status.NoError:
                return False
            window._llm_role_preferences = {
                role: set(selectors) for role, selectors in selected.items()
            }
            window._llm_role_preferences_loaded = True
            window._llm_role_preferences_invalid = False
            return True

        def _record_unsaved_llm_overlay(self, overlay_saved: bool) -> None:
            # A role selection whose runtime overlay failed to save must not
            # be offered again as a remembered choice after a restart.
            window = self.window
            settings = QtCore.QSettings("Callimachus", "Callimachus")
            if overlay_saved:
                settings.remove("llm_role_unsaved_overlay")
            else:
                selected = window._selected_llm_roles()
                settings.setValue(
                    "llm_role_unsaved_overlay",
                    json.dumps(sorted({s for v in selected.values() for s in v})),
                )
            settings.sync()
            unwritable = settings.status() != QtCore.QSettings.Status.NoError
            if unwritable and not overlay_saved:
                # Without a marker a restart would restore the unsaved choice,
                # so the remembered selection is dropped as well.
                settings.remove(_LLM_ROLE_PREFERENCE_KEY)
                settings.sync()
            # Fail closed for this session if the marker could not be written.
            window._llm_overlay_marker_unwritable = unwritable

        def _unsaved_llm_overlay_selectors(self) -> set[str]:
            window = self.window
            if window._llm_overlay_marker_unwritable:
                return set().union(*(window._llm_role_preferences or {}).values())
            settings = QtCore.QSettings("Callimachus", "Callimachus")
            raw = settings.value("llm_role_unsaved_overlay")
            if raw is None:
                return set()
            try:
                data = json.loads(raw)
                if type(data) is list and all(type(item) is str for item in data):
                    return set(data)
            except (TypeError, ValueError):
                pass
            # Fail closed: an unreadable marker hides every remembered choice.
            return set().union(*(window._llm_role_preferences or {}).values())

        def _set_llm_role_selection(
            self, selected: Mapping[str, Sequence[str]], *, last_selected=None,
        ):
            window = self.window
            selected_by_role = {
                role: set(str(item) for item in selected.get(role, ()))
                for role in ("jury1", "jury2")
            }
            window._normalizing_llm_roles = True
            try:
                for selector, (jury1, jury2) in window.llm_role_choices.items():
                    for role, checkbox in (("jury1", jury1), ("jury2", jury2)):
                        previous_block = checkbox.blockSignals(True)
                        checkbox.setChecked(selector in selected_by_role[role])
                        checkbox.blockSignals(previous_block)
            finally:
                window._normalizing_llm_roles = False
            if last_selected is not None:
                window._llm_last_selected = dict(last_selected)
            else:
                for role in ("jury1", "jury2"):
                    current = window._llm_last_selected.get(role)
                    if current not in selected_by_role[role]:
                        window._llm_last_selected[role] = next(
                            (selector for selector in selected.get(role, ())), None
                        )
            window._refresh_llm_status()
            if hasattr(window, "_atlante_jury_chooser"):
                window._atlante_jury_chooser.refresh()

        def _llm_checkbox_cell(self, checkbox):
            window = self.window
            cell = QtWidgets.QWidget(window.llm_choices)
            layout = QtWidgets.QHBoxLayout(cell)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(checkbox, 0, QtCore.Qt.AlignmentFlag.AlignCenter)
            cell.setToolTip(checkbox.toolTip())
            cell.installEventFilter(window)
            window._llm_checkbox_cells[cell] = checkbox
            return cell

        def _on_llm_role_toggled(self, selector: str, checked: bool, role: str):
            window = self.window
            text = self.text
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            if window._normalizing_llm_roles:
                return
            local_route = _local_cli_route(str(selector).partition(":")[0])
            if local_route and cli_missing(window, local_route):
                # Only the message is dismissed: the CLI is still missing.
                window._local_cli_status[local_route]["deselected"] = False
            elif local_route:
                window._local_cli_status.pop(local_route, None)
            if checked:
                window._llm_last_selected[role] = selector
            elif (
                role == "jury1"
                and window._jury_initial_mirror_active
                and window._llm_last_selected.get(role) == selector
            ):
                window._llm_last_selected[role] = next(
                    (item for item, (jury1, jury2) in window.llm_role_choices.items()
                     if (jury1 if role == "jury1" else jury2).isChecked()),
                    None,
                )
            if role == "jury1":
                window._mirror_initial_jury1_toggle(selector, checked)
            preview = window._selected_llm_preview()
            if window._jury_action_selection_active:
                window._refresh_llm_status(preview=preview)
                if hasattr(window, "_atlante_jury_chooser"):
                    window._atlante_jury_chooser.refresh()
                return
            saved = window._save_llm_role_preferences()
            overlay_saved = window._persist_selected_llm_overlay(preview)
            window._record_unsaved_llm_overlay(overlay_saved)
            if saved and overlay_saved and not checked and local_route:
                selected_routes = {
                    _local_cli_route(item.partition(":")[0])
                    for choices in window._selected_llm_roles().values()
                    for item in choices
                }
                if local_route not in selected_routes:
                    for provider, controller in getattr(window, "_cli_setup_controllers", {}).items():
                        if (
                            _local_cli_route(provider) == local_route
                            and controller._current_action == "login"
                        ):
                            controller.cancel()
            window._refresh_llm_status(preview=preview)
            if hasattr(window, "_atlante_jury_chooser"):
                window._atlante_jury_chooser.refresh()
            if not saved or not overlay_saved:
                QtWidgets.QMessageBox.warning(
                    window,
                    text["llm_role_save_failed_title"],
                    text["llm_role_save_failed"],
                )

        def _selected_llm_roles(self) -> dict[str, list[str]]:
            window = self.window
            selected = {"jury1": [], "jury2": []}
            for selector, (jury1, jury2) in window.llm_role_choices.items():
                if jury1.isChecked():
                    selected["jury1"].append(selector)
                if jury2.isChecked():
                    selected["jury2"].append(selector)
            return selected

        def _selected_llm_preview(self, roles=None, level=None):
            window = self.window
            verify_catalog_preview_loader = self.verify_catalog_preview_loader
            verify_selection_preview_loader = self.verify_selection_preview_loader
            roles = window._selected_llm_roles() if roles is None else roles
            level = window._selected_jury_level() if level is None else level
            try:
                if verify_catalog_preview_loader is not None:
                    return dict(verify_catalog_preview_loader(
                        dict(window._llm_catalogs), roles, level,
                    ) or {})
                return dict(verify_selection_preview_loader(
                    roles, level
                ) or {})
            except Exception:
                return {"available": False, "reason": "no_verify_backend", "overlay": {}}

        def _persist_selected_llm_overlay(self, preview: Mapping[str, Any]) -> bool:
            window = self.window
            settings_saver = self.settings_saver
            verify_catalog_preview_loader = self.verify_catalog_preview_loader
            if (
                window._jury_action_selection_active
                or
                verify_catalog_preview_loader is None
                or window._process is not None
                or not preview.get("available")
            ):
                return True
            overlay = preview.get("overlay")
            if not isinstance(overlay, Mapping) or not overlay:
                return True
            updates = {str(name): str(value) for name, value in overlay.items()}
            if any(_is_secret_setting_name(name) for name in updates):
                return False
            try:
                settings_saver(updates)
            except Exception:
                return False
            window._settings_dirty = {
                name: value for name, value in window._settings_dirty.items()
                if name not in updates
            }
            chooser = getattr(window, "_atlante_jury_chooser", None)
            if chooser is not None:
                chooser._session_ctl.settings_saved(updates)
            window._settings_initial.update(updates)
            updated_rows = []
            for row in window._settings_rows:
                name = str(row.get("name") or "")
                if name in updates:
                    updated_row = {**row, "value": updates[name]}
                    if row.get("model_provider"):
                        updated_row["configured"] = bool(updates[name])
                    updated_rows.append(updated_row)
                    editor = window._settings_editors.get(name)
                    if isinstance(editor, QtWidgets.QComboBox):
                        previous_block = editor.blockSignals(True)
                        if editor.findText(updates[name]) < 0:
                            editor.addItem(updates[name])
                        index = editor.findText(updates[name])
                        if index >= 0:
                            editor.setCurrentIndex(index)
                        else:
                            editor.setEditText(updates[name])
                        editor.blockSignals(previous_block)
                else:
                    updated_rows.append(row)
            window._settings_rows = updated_rows
            return True

        def _normalize_single_active_model(self):
            # Role choices are independent, including a lone selected model.
            return

    return JuryRolesController


def build_jury_roles_controller(window, QtCore, QtWidgets, **dependencies):
    return _juryrolescontroller_class(QtCore, QtWidgets)(window, **dependencies)
