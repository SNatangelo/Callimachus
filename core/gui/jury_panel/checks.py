"""Jury provider and local CLI checks for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from importlib import import_module
from typing import Any

from core.gui.cli_presence import cli_missing, note_cli_found, note_cli_missing
from core.gui.jury.catalog import canonical_provider
from core.gui.settings.preferences import _is_secret_setting_name


@lru_cache(maxsize=None)
def _jurycheckscontroller_class(QtCore, QtWidgets):
    class JuryChecksController:
        def __init__(self, window, *, provider_check_callback, settings_saver, text):
            self.window = window
            self.provider_check_callback = provider_check_callback
            self.settings_saver = settings_saver
            self.text = text

        def _update_provider_check_controls(self, provider_id: str):
            window = self.window
            provider_check_callback = self.provider_check_callback
            window._refresh_jury_picker_check()
            controls = window._provider_check_controls.get(provider_id)
            if controls is None:
                return
            button, label = controls
            state = window._provider_check_state.get(provider_id) or {}
            status = str(state.get("status") or "idle")
            button.setEnabled(
                provider_check_callback is not None
                and status != "checking" and not window._load_closed
            )
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            label.setText(window._provider_status_text(provider_id))
            color = (
                "#63d98a" if window._dark else "#187343"
            ) if status == "success" else (
                "#ff746c" if window._dark else "#b42318"
            ) if status in {"error", "stale"} else ""
            label.setStyleSheet(f"color: {color};" if color else "")
            label.setProperty("providerCheckState", status)
            if status == "success":
                foreground, background, hover = (
                    ("#a5f3c5", "#174d35", "#206744") if window._dark
                    else ("#14532d", "#dcfce7", "#bbf7d0")
                )
                button.setStyleSheet(
                    "QPushButton {"
                    f"color: {foreground}; background-color: {background}; "
                    f"border: 1px solid {color}; border-radius: 5px; padding: 4px 9px;"
                    "} QPushButton:hover {"
                    f"background-color: {hover};"
                    "}"
                )
            elif status in {"error", "stale"}:
                foreground, background, hover = (
                    ("#ffd0cc", "#641d1d", "#7d2525") if window._dark
                    else ("#8a1c13", "#fee4e2", "#fecaca")
                )
                button.setStyleSheet(
                    "QPushButton {"
                    f"color: {foreground}; background-color: {background}; "
                    f"border: 1px solid {color}; border-radius: 5px; padding: 4px 9px;"
                    "} QPushButton:hover {"
                    f"background-color: {hover};"
                    "}"
                )
            else:
                button.setStyleSheet("")
            models = state.get("models") or []
            label.setToolTip(", ".join(str(model) for model in models))

        def _add_provider_check_control(self, form, parent, provider_id: str):
            window = self.window
            text = self.text
            if provider_id in window._provider_check_controls:
                return
            row = QtWidgets.QWidget(parent)
            layout = QtWidgets.QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            button = QtWidgets.QPushButton(text["provider_check_button"], row)
            button.setObjectName(f"providerCheckButton_{provider_id}")
            button.setToolTip(text["provider_check_saves_tip"])
            button.clicked.connect(
                lambda _checked=False, provider=provider_id:
                    window._start_provider_check(provider)
            )
            label = QtWidgets.QLabel(row)
            label.setObjectName(f"providerCheckStatus_{provider_id}")
            label.setWordWrap(True)
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            layout.addWidget(button)
            layout.addWidget(label, 1)
            window._provider_check_controls[provider_id] = (button, label)
            window._update_provider_check_controls(provider_id)
            form.addRow("", row)

        def _provider_check_updates(self, provider_id: str) -> dict[str, str]:
            window = self.window
            relevant_names = {
                str(row.get("name") or "") for row in window._settings_rows
                if str(row.get("check_provider") or "") == provider_id
                and row.get("name")
            }
            updates: dict[str, str] = {}
            for name in relevant_names:
                if name not in window._settings_dirty:
                    continue
                value = str(window._settings_dirty[name])
                row = next((item for item in window._settings_rows
                            if str(item.get("name") or "") == name), {})
                if row.get("control") == "secret" and value and set(value) <= {"•", "*"}:
                    continue
                updates[name] = value
            return updates

        def _provider_check_inputs_snapshot(
            self, provider_id: str,
        ) -> tuple[tuple[str, str], ...]:
            window = self.window
            endpoint_suffixes = (
                "_BASE_URL", "_BASE", "_URL", "_HOST", "_ENDPOINT", "_URI",
            )
            inputs = {}
            for row in window._settings_rows:
                name = str(row.get("name") or "")
                if str(row.get("check_provider") or "") != provider_id:
                    continue
                if row.get("control") != "secret" and not _is_secret_setting_name(name) \
                        and name not in {"CITATION_VERIFIER_LLM_HOST_COMMAND", "CITATION_VERIFIER_MODEL"} \
                        and not name.upper().endswith(endpoint_suffixes):
                    continue
                if name in window._settings_dirty:
                    value = str(window._settings_dirty[name])
                    if row.get("control") == "secret" and value and set(value) <= {"•", "*"}:
                        continue
                    inputs[name] = value
            return tuple(sorted(inputs.items()))

        def _start_provider_check(self, provider_id: str):
            window = self.window
            provider_check_callback = self.provider_check_callback
            text = self.text
            if (
                provider_check_callback is None or window._load_closed
                or (window._provider_check_state.get(provider_id) or {}).get("status") == "checking"
            ):
                return
            updates = window._provider_check_updates(provider_id)
            snapshot = window._provider_check_inputs_snapshot(provider_id)
            generation = window._provider_check_generations.get(provider_id, 0) + 1
            window._provider_check_generations[provider_id] = generation
            window._provider_check_requests[provider_id] = (
                generation, snapshot, dict(updates),
            )
            window._provider_check_state[provider_id] = {
                "status": "checking", "source": "check",
            }
            window._update_provider_check_controls(provider_id)
            kind = f"provider_check:{provider_id}"
            window._queue_load(
                kind,
                lambda provider=provider_id, delta=dict(updates):
                    provider_check_callback(provider, delta),
            )
            if kind not in window._loading_kinds:
                window._provider_check_state[provider_id] = {
                    "status": "error", "message": text["provider_check_error"],
                }
                window._provider_check_requests.pop(provider_id, None)
                window._update_provider_check_controls(provider_id)

        def _refresh_provider_model_editors(self, provider_id: str):
            window = self.window
            missing = cli_missing(window, provider_id)
            models = [] if missing else list(
                (window._llm_catalogs.get(provider_id) or {}).get("models") or ()
            )
            for editor in window._provider_model_editors.get(provider_id, ()):
                current = editor.currentText()
                previous_block = editor.blockSignals(True)
                editor.clear()
                editor.addItems(models)
                # A missing CLI suggests nothing; the configured text stays.
                if current and not missing and editor.findText(current) < 0:
                    editor.addItem(current)
                index = editor.findText(current) if current else -1
                editor.setCurrentIndex(index)
                if index < 0:
                    editor.setEditText(current)
                editor.blockSignals(previous_block)

        def _apply_provider_check(self, provider_id: str, payload: Any, error: Any):
            window = self.window
            settings_saver = self.settings_saver
            text = self.text
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            request = window._provider_check_requests.pop(provider_id, None)
            if request is None:
                return
            generation, snapshot, updates = request
            if generation != window._provider_check_generations.get(provider_id, 0):
                return
            if (
                snapshot != window._provider_check_inputs_snapshot(provider_id)
                or updates != window._provider_check_updates(provider_id)
            ):
                window._provider_check_state[provider_id] = {"status": "stale"}
                window._update_provider_check_controls(provider_id)
                window._refresh_llm_choices()
                window._refresh_llm_status()
                window._resolve_pending_jury_action_summary()
                return
            if error:
                message = text["provider_check_error"]
                window._provider_check_state[provider_id] = {
                    "status": "error", "source": "check", "message": message,
                }
                window._llm_catalogs.pop(provider_id, None)
                window._refresh_provider_model_editors(provider_id)
                window._update_provider_check_controls(provider_id)
                window._show_provider_check_warning(message)
                window._refresh_llm_choices()
                window._refresh_llm_status()
                window._resolve_pending_jury_action_summary()
                return
            if not isinstance(payload, Mapping) or payload.get("provider") != provider_id:
                result = {"status": "invalid"}
                ok = False
            else:
                result = payload
                ok = payload.get("ok") is True
            if _local_cli_route(provider_id) and result.get("installed") is False:
                window._queue_local_cli_check(provider_id)
            if ok:
                if updates:
                    try:
                        settings_saver(dict(updates))
                    except Exception:
                        # Saver errors can include submitted secret values.
                        message = text["llm_role_save_failed"]
                        window._llm_catalogs.pop(provider_id, None)
                        window._provider_check_state[provider_id] = {
                            "status": "error", "source": "check",
                            "message": message,
                        }
                        window._refresh_provider_model_editors(provider_id)
                        window._update_provider_check_controls(provider_id)
                        window._refresh_llm_choices()
                        window._refresh_llm_status()
                        window._resolve_pending_jury_action_summary()
                        QtWidgets.QMessageBox.warning(
                            window, text["llm_role_save_failed_title"], message,
                        )
                        return
                    window._mark_provider_check_updates_saved(updates)
                if result.get("installed") is True:
                    note_cli_found(window, provider_id)
                window._record_provider_catalog(provider_id, result, source="check")
                window._refresh_api_key_actions()
                window._refresh_llm_choices()
                window._refresh_llm_status()
                return
            message = window._provider_catalog_error(result)
            window._llm_catalogs.pop(provider_id, None)
            window._provider_check_state[provider_id] = {
                "status": "error", "source": "check", "message": message,
                "status_code": result.get("status_code"),
                "installed": result.get("installed"),
            }
            if result.get("installed") is False:
                note_cli_missing(window, provider_id, text)
            window._refresh_provider_model_editors(provider_id)
            window._update_provider_check_controls(provider_id)
            window._refresh_llm_choices()
            window._refresh_llm_status()
            window._resolve_pending_jury_action_summary()
            window._show_provider_check_warning(message)

        def _mark_provider_check_updates_saved(self, updates: Mapping[str, str]):
            window = self.window
            text = self.text
            window._settings_dirty = {
                name: value for name, value in window._settings_dirty.items()
                if name not in updates
            }
            chooser = getattr(window, "_atlante_jury_chooser", None)
            if chooser is not None:
                chooser._session_ctl.settings_saved(updates)
            saved_values = {}
            for name, value in updates.items():
                row = next((item for item in window._settings_rows
                            if str(item.get("name") or "") == name), {})
                secret = row.get("control") == "secret" or _is_secret_setting_name(name)
                saved_values[name] = "" if secret else value
                if secret:
                    window._settings_replacing.discard(name)
            window._settings_initial.update(saved_values)

            updated_rows = []
            for row in window._settings_rows:
                name = str(row.get("name") or "")
                if name not in updates:
                    updated_rows.append(row)
                    continue
                value = updates[name]
                secret = row.get("control") == "secret" or _is_secret_setting_name(name)
                safe_value = "" if secret else value
                updated_row = {
                    **row,
                    "value": safe_value,
                    "configured": bool(value),
                    "explicitly_empty": not bool(value),
                }
                if secret:
                    updated_row["display_value"] = "••••••••" if value else ""
                updated_rows.append(updated_row)

                editor = window._settings_editors.get(name)
                if secret and isinstance(editor, QtWidgets.QLineEdit):
                    previous_block = editor.blockSignals(True)
                    editor.setText("••••••••" if value else "")
                    editor.setReadOnly(bool(value))
                    editor.setProperty("secretConfigured", bool(value))
                    editor.setProperty("unconfigured", not bool(value))
                    editor.setPlaceholderText(
                        text["secret_configured"] if value else text["secret_empty"]
                    )
                    editor.blockSignals(previous_block)
                elif isinstance(editor, QtWidgets.QComboBox):
                    previous_block = editor.blockSignals(True)
                    if editor.findText(value) < 0:
                        editor.addItem(value)
                    index = editor.findText(value)
                    if index >= 0:
                        editor.setCurrentIndex(index)
                    else:
                        editor.setEditText(value)
                    editor.blockSignals(previous_block)
                elif isinstance(editor, QtWidgets.QLineEdit):
                    previous_block = editor.blockSignals(True)
                    editor.setText(value)
                    editor.blockSignals(previous_block)
            window._settings_rows = updated_rows

        def _show_provider_check_warning(
            self,
            message: str,
            *,
            open_llm_role: str | None = None,
            open_llm_failure: tuple[str, str] | None = None,
        ):
            window = self.window
            text = self.text
            parent = window.llm_choice_dialog if window.llm_choice_dialog.isVisible() else window
            dialog = QtWidgets.QMessageBox(parent)
            dialog.setIcon(QtWidgets.QMessageBox.Icon.Warning)
            dialog.setWindowTitle(text["provider_check_error_title"])
            dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            dialog.setText(str(message))
            open_button = None
            if open_llm_role:
                open_button = dialog.addButton(
                    text["atlas_open_llm"], QtWidgets.QMessageBox.ButtonRole.ActionRole,
                )
                dialog.addButton(QtWidgets.QMessageBox.StandardButton.Ok)
            else:
                dialog.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok)
            dialog.exec()
            open_llm = open_button is not None and dialog.clickedButton() is open_button
            dialog.deleteLater()
            if open_llm:
                window._show_jury_models(open_llm_role)
                if open_llm_failure is not None:
                    selector, detail = open_llm_failure
                    provider = selector.partition(":")[0]
                    window._atlante_jury_chooser.show_provider(provider)
                    window._atlante_jury_chooser.show_cli_startup_failure(
                        selector, detail,
                    )

        def _invalidate_provider_catalog_for_setting(self, name: str):
            window = self.window
            provider_ids = {
                str(row.get("check_provider") or "")
                for row in window._settings_rows
                if str(row.get("name") or "") == name
                and (
                    row.get("control") == "secret"
                    or _is_secret_setting_name(name)
                    or name in {"CITATION_VERIFIER_LLM_HOST_COMMAND", "CITATION_VERIFIER_MODEL"}
                    or name.upper().endswith((
                        "_BASE_URL", "_BASE", "_URL", "_HOST", "_ENDPOINT", "_URI",
                    ))
                )
            } - {""}
            if not provider_ids:
                return
            for provider_id in provider_ids:
                window._provider_check_generations[provider_id] = (
                    window._provider_check_generations.get(provider_id, 0) + 1
                )
                window._provider_check_requests.pop(provider_id, None)
                window._invalidate_load(f"provider_check:{provider_id}")
                window._llm_catalogs.pop(provider_id, None)
                window._provider_check_state[provider_id] = {"status": "stale"}
                window._refresh_provider_model_editors(provider_id)
                window._update_provider_check_controls(provider_id)
            if window._llm_preflight_status == "ready":
                window._set_llm_preflight_status("changed")
            window._refresh_llm_choices()
            window._refresh_llm_status()

        def _queue_local_cli_check(self, provider: str):
            window = self.window
            _local_cli_environment = import_module("core.gui.desktop")._local_cli_environment
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            route = _local_cli_route(provider)
            if (
                not route or window._load_closed or window._load_pool is None
                or window._process is not None
            ):
                return
            controllers = getattr(window, "_cli_setup_controllers", {})
            if any(
                _local_cli_route(busy_provider) == route
                and getattr(controller, "_busy", False)
                and getattr(controller, "_current_action", "") in {"install", "update"}
                for busy_provider, controller in controllers.items()
            ):
                return
            environment = _local_cli_environment()
            snapshot = tuple(sorted(environment.items()))
            install_generation = window._local_cli_install_generations.get(route, 0)
            kind = f"local_cli_check:{route}"
            current = window._local_cli_check_requests.get(route)
            if kind in window._loading_kinds:
                if (
                    current is not None and current[1] == snapshot
                    and current[2] == install_generation
                ):
                    return
                window._invalidate_load(kind)
            check_generation = window._local_cli_check_generations.get(route, 0) + 1
            window._local_cli_check_generations[route] = check_generation

            def inspect_local_cli(
                selected_route=route,
                selected_environment=dict(environment),
                selected_snapshot=snapshot,
                selected_install_generation=install_generation,
                selected_check_generation=check_generation,
            ):
                from core.app.providers.discovery import _installed

                return {
                    "route": selected_route,
                    "installed": _installed(selected_route, selected_environment),
                    "environment": selected_snapshot,
                    "install_generation": selected_install_generation,
                    "check_generation": selected_check_generation,
                }

            window._queue_load(kind, inspect_local_cli)
            if kind in window._loading_kinds:
                window._local_cli_check_requests[route] = (
                    window._load_tokens.get(kind, 0), snapshot,
                    install_generation, check_generation,
                )

        def _queue_selected_local_cli_checks(self):
            window = self.window
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            if window._process is not None:
                return
            selected = window._selected_llm_roles()
            providers = {
                route
                for selectors in selected.values()
                for selector in selectors
                if (route := _local_cli_route(str(selector).partition(":")[0]))
            }
            chooser = getattr(window, "_atlante_jury_chooser", None)
            if chooser is not None:
                chooser._cli_status_ctl.reinspected.clear()
            # A missing CLI is looked for again, so its models can come back.
            providers.update(
                provider for provider, status in window._local_cli_status.items()
                if status.get("deselected") is True or status.get("installed") is False
            )
            for provider in sorted(providers):
                window._queue_local_cli_check(provider)

        def _invalidate_local_cli_check(self, provider: str):
            window = self.window
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            route = _local_cli_route(provider)
            if not route:
                return
            window._local_cli_install_generations[route] = (
                window._local_cli_install_generations.get(route, 0) + 1
            )
            window._local_cli_check_requests.pop(route, None)
            window._invalidate_load(f"local_cli_check:{route}")

        def _complete_local_cli_check(
            self, provider: str, token: int, payload: Any, error: Any,
        ):
            window = self.window
            text = self.text
            _local_cli_environment = import_module("core.gui.desktop")._local_cli_environment
            request = window._local_cli_check_requests.get(provider)
            if request is None or request[0] != token:
                return
            window._local_cli_check_requests.pop(provider, None)
            if error or not isinstance(payload, Mapping):
                return
            _token, snapshot, install_generation, check_generation = request
            if (
                payload.get("route") != provider
                or payload.get("environment") != snapshot
                or payload.get("install_generation") != install_generation
                or payload.get("check_generation") != check_generation
                or tuple(sorted(_local_cli_environment().items())) != snapshot
                or window._local_cli_install_generations.get(provider, 0) != install_generation
                or window._local_cli_check_generations.get(provider, 0) != check_generation
                or type(payload.get("installed")) is not bool
            ):
                return
            installed = payload["installed"]
            previous = window._local_cli_status.get(provider, {})
            chooser = getattr(window, "_atlante_jury_chooser", None)
            if (
                installed and previous.get("installed") is False and chooser is not None
                and canonical_provider(provider) in chooser._cli_status_ctl.reinspected
            ):
                # The full inspection, asked again, still did not find it: its
                # answer stands, or the two checks would call each other forever.
                return
            status = {
                "installed": installed,
                "deselected": not installed and previous.get("deselected") is True,
            }
            if not installed:
                removed, saved = window._clear_missing_cli_models(provider)
                if removed:
                    status["deselected"] = bool(saved)
                status["removed"] = removed
            else:
                status["deselected"] = False
                note_cli_found(window, provider)
            window._local_cli_status[provider] = status
            if not installed:
                note_cli_missing(window, provider, text)
            changed = (previous.get("installed") is False) == installed
            if changed and chooser is not None:
                chooser._cli_status_ctl.presence_changed(provider, installed=installed)
            if changed or status.get("removed"):
                window._refresh_llm_choices()
                window._refresh_llm_status()
            window._refresh_jury_picker_check()
            if not installed and status["removed"] and not status["deselected"]:
                window.llm_picker_status.setText(text["llm_role_save_failed"])

        def _clear_missing_cli_models(self, provider: str) -> tuple[int, bool]:
            window = self.window
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            if window._process is not None or window._jury_action_selection_active:
                return 0, True
            selected = window._selected_llm_roles()
            remaining = {
                role: [
                    selector for selector in selectors
                    if _local_cli_route(str(selector).partition(":")[0]) != provider
                ]
                for role, selectors in selected.items()
            }
            removed = sum(
                len(selected[role]) - len(remaining[role])
                for role in ("jury1", "jury2")
            )
            if not removed:
                return 0, True
            window._set_llm_role_selection(remaining)
            saved = window._save_llm_role_preferences()
            overlay_saved = window._persist_selected_llm_overlay(
                window._selected_llm_preview()
            )
            window._refresh_llm_status()
            return removed, saved and overlay_saved

    return JuryChecksController


def build_jury_checks_controller(window, QtCore, QtWidgets, **dependencies):
    return _jurycheckscontroller_class(QtCore, QtWidgets)(window, **dependencies)
