"""Jury startup, preflight and readiness for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any

from core.gui.cli_presence import note_cli_found, note_cli_missing


@lru_cache(maxsize=None)
def _jurystartupcontroller_class(QtCore, QtWidgets):
    class JuryStartupController:
        def __init__(self, window, *, QtGui, jury_startup_callback, llm_preflight_loader, text):
            self.window = window
            self.QtGui = QtGui
            self.jury_startup_callback = jury_startup_callback
            self.llm_preflight_loader = llm_preflight_loader
            self.text = text

        def _selected_jury_level(self) -> str:
            window = self.window
            button = window.jury_group.checkedButton()
            return str(button.property("jury2_level")) if button is not None else "medium"

        def _confirm_no_jury_run(self) -> bool:
            window = self.window
            QtGui = self.QtGui
            text = self.text
            dialog = QtWidgets.QMessageBox(window)
            dialog.setObjectName("noJuryConfirmationDialog")
            dialog.setIcon(QtWidgets.QMessageBox.Icon.Question)
            QtWidgets.QWidget.setWindowTitle(
                dialog, text["no_jury_confirmation_title"]
            )
            dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            dialog.setText(text["no_jury_confirmation_body"])
            references_only = dialog.addButton(
                text["references_check_only"],
                QtWidgets.QMessageBox.ButtonRole.ActionRole,
            )
            cancel = dialog.addButton(
                text["cancel_action"], QtWidgets.QMessageBox.ButtonRole.RejectRole,
            )
            dialog.setDefaultButton(cancel)
            dialog.setEscapeButton(cancel)
            from ..presentation.icons import icon as atlas_icon
            icon_color = "#e6edf6" if window._dark else "#11183c"
            dialog.setIconPixmap(
                atlas_icon(QtCore, QtGui, "help", color=icon_color, size=36).pixmap(
                    QtCore.QSize(36, 36)
                )
            )
            window._prepare_confirmation_dialog(dialog)
            dialog.exec()
            confirmed = dialog.clickedButton() is references_only
            dialog.deleteLater()
            return confirmed

        def _confirm_one_jury_run(self, missing_role: str) -> str:
            window = self.window
            QtGui = self.QtGui
            text = self.text
            configured_role = "jury1" if missing_role == "jury2" else "jury2"
            configured_label = text[f"{configured_role}_role"]
            missing_label = text[f"{missing_role}_role"]
            dialog = QtWidgets.QMessageBox(window)
            dialog.setObjectName("oneJuryConfirmationDialog")
            dialog.setIcon(QtWidgets.QMessageBox.Icon.Question)
            QtWidgets.QWidget.setWindowTitle(
                dialog,
                text["one_jury_confirmation_title"].format(
                    configured_role=configured_label,
                ),
            )
            dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            dialog.setText(text["one_jury_confirmation_body"].format(
                configured_role=configured_label, missing_role=missing_label,
            ))
            choose = dialog.addButton(
                text["choose_missing_jury"].format(role=missing_label),
                QtWidgets.QMessageBox.ButtonRole.ActionRole,
            )
            references_only = dialog.addButton(
                text["references_check_only"],
                QtWidgets.QMessageBox.ButtonRole.ActionRole,
            )
            cancel = dialog.addButton(
                text["cancel_action"], QtWidgets.QMessageBox.ButtonRole.RejectRole,
            )
            dialog.setDefaultButton(cancel)
            dialog.setEscapeButton(cancel)
            from ..presentation.icons import icon as atlas_icon
            icon_color = "#e6edf6" if window._dark else "#11183c"
            dialog.setIconPixmap(
                atlas_icon(QtCore, QtGui, "help", color=icon_color, size=36).pixmap(
                    QtCore.QSize(36, 36)
                )
            )
            window._prepare_confirmation_dialog(dialog)
            dialog.exec()
            clicked = dialog.clickedButton()
            dialog.deleteLater()
            if clicked is choose:
                return "choose"
            if clicked is references_only:
                return "references_only"
            return "cancel"

        def _confirm_summary_model_run(self, reason: str) -> str:
            window = self.window
            QtGui = self.QtGui
            text = self.text
            dialog = QtWidgets.QMessageBox(window)
            dialog.setObjectName("summaryModelConfirmationDialog")
            dialog.setIcon(QtWidgets.QMessageBox.Icon.Question)
            QtWidgets.QWidget.setWindowTitle(
                dialog, text["summary_model_confirmation_title"]
            )
            dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            dialog.setText(text["summary_model_confirmation_body"].format(
                reason=reason,
            ))
            choose = dialog.addButton(
                text["summary_model_choose"],
                QtWidgets.QMessageBox.ButtonRole.ActionRole,
            )
            without_summary = dialog.addButton(
                text["summary_model_start_without"],
                QtWidgets.QMessageBox.ButtonRole.ActionRole,
            )
            cancel = dialog.addButton(
                text["cancel_action"], QtWidgets.QMessageBox.ButtonRole.RejectRole,
            )
            dialog.setDefaultButton(cancel)
            dialog.setEscapeButton(cancel)
            from ..presentation.icons import icon as atlas_icon
            icon_color = "#e6edf6" if window._dark else "#11183c"
            dialog.setIconPixmap(
                atlas_icon(QtCore, QtGui, "help", color=icon_color, size=36).pixmap(
                    QtCore.QSize(36, 36)
                )
            )
            window._prepare_confirmation_dialog(dialog)
            dialog.exec()
            clicked = dialog.clickedButton()
            dialog.deleteLater()
            if clicked is choose:
                return "choose"
            if clicked is without_summary:
                return "without_summary"
            return "cancel"

        def _queue_initial_llm_preflight(self):
            window = self.window
            if window._initial_llm_preflight_pending:
                window._initial_llm_preflight_pending = False
                window._set_llm_preflight_status("checking")
                QtCore.QTimer.singleShot(0, window._start_llm_preflight)

        def _queue_jury_startup(
            self,
            command: Sequence[str],
            *,
            environment: Mapping[str, str] | None,
            auto_open_report: bool,
            readiness_selection: tuple[Mapping[str, Sequence[str]], str] | None,
            summary_config: Mapping[str, Any] | None,
        ):
            window = self.window
            jury_startup_callback = self.jury_startup_callback
            text = self.text
            if window._process is not None or window._console_controller.is_running or window._new_analysis_reset_pending:
                return
            frozen_selection = readiness_selection is not None
            roles, level = readiness_selection or (
                window._selected_llm_roles(), window._selected_jury_level()
            )
            selection = (
                {role: list(roles.get(role, ())) for role in ("jury1", "jury2")},
                str(level), window._settings_revision, frozen_selection,
            )
            values = dict(environment or {})
            window._jury_startup_request = (
                list(command), values, auto_open_report, selection,
                dict(summary_config) if isinstance(summary_config, Mapping) else None,
            )
            checking = text["jury_startup_checking"]
            window.llm_status.setText(checking)
            window._snapshot_failure = None
            window.phase_label.setToolTip("")
            window.phase_label.setText(checking)
            window.current_activity.setText(
                text["current_activity"].format(activity=checking)
            )
            window._update_run_controls()
            window._queue_load(
                "jury_startup",
                lambda delta=values: jury_startup_callback(delta),
            )
            if "jury_startup" not in window._loading_kinds:
                window._complete_jury_startup(None, "queue_failed")

        def _complete_jury_startup(self, payload, error):
            window = self.window
            text = self.text
            pending = window._jury_startup_request
            window._jury_startup_request = None
            window._update_run_controls()
            if pending is None:
                return
            command, environment, auto_open_report, selection, summary_config = pending
            selected_roles, selected_level, selected_revision, frozen_selection = selection
            changed = selected_revision != window._settings_revision
            if not frozen_selection:
                changed = changed or (
                    selected_roles != window._selected_llm_roles()
                    or selected_level != window._selected_jury_level()
                )
            if changed:
                message = text["jury_startup_changed"]
                window.llm_status.setText(message)
                window.phase_label.setText(message)
                window.current_activity.setText(
                    text["current_activity"].format(activity=message)
                )
                window._release_child_database_bootstrap()
                return
            if not error and isinstance(payload, Mapping) and payload.get("ok") is True:
                window._after_jury_readiness(
                    command,
                    environment=environment,
                    auto_open_report=auto_open_report,
                    summary_config=summary_config,
                )
                return
            result = payload if not error and isinstance(payload, Mapping) else {}
            selector = str(result.get("selector") or "").strip()
            detail = ""
            message_key = result.get("message_key")
            if isinstance(message_key, str) and message_key in text:
                detail = text[message_key]
                if message_key == "cli_setup_codex_config_rejected":
                    field = result.get("config_field")
                    line = result.get("config_line")
                    if (
                        isinstance(field, str)
                        and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", field)
                        and type(line) is int and 1 <= line <= 1_000_000
                    ):
                        detail = text.get(
                            "cli_setup_codex_config_rejected_detail", detail,
                        ).format(field=field, line=line)
            if not detail:
                detail = str(result.get("message") or text["provider_check_error"]).strip()
            warning = f"{selector}: {detail}" if selector else detail
            if selector:
                window._atlante_jury_chooser.show_cli_startup_failure(selector, detail)
            # A check that did not finish found nothing to correct in the setup.
            unfinished = message_key in ("jury_startup_check_timeout", "jury_startup_check_failed")
            failed = text["jury_startup_unfinished" if unfinished else "jury_startup_failed"]
            window.llm_status.setText(failed)
            window.phase_label.setText(failed)
            window.current_activity.setText(
                text["current_activity"].format(activity=failed)
            )
            selected = window._selected_llm_roles()
            open_role = next(
                (role for role in ("jury1", "jury2") if selector in selected[role]),
                "jury1",
            )
            window._show_provider_check_warning(
                warning,
                open_llm_role=open_role,
                open_llm_failure=(selector, detail) if selector else None,
            )
            window._release_child_database_bootstrap()

        def _complete_jury_readiness(self, payload, error):
            window = self.window
            text = self.text
            pending = window._jury_readiness_request
            window._jury_readiness_request = None
            window._update_run_controls()
            if pending is None:
                return
            command, environment, auto_open_report, selection, summary_config = pending
            selected_roles, selected_level, selected_revision, frozen_selection = selection
            changed = selected_revision != window._settings_revision
            if not frozen_selection:
                changed = changed or (
                    selected_roles != window._selected_llm_roles()
                    or selected_level != window._selected_jury_level()
                )
            if changed:
                changed = text["jury_readiness_changed"]
                window.llm_status.setText(changed)
                window.phase_label.setText(changed)
                window.current_activity.setText(
                    text["current_activity"].format(activity=changed)
                )
                window._release_child_database_bootstrap()
                return
            if not error and isinstance(payload, Mapping) and payload.get("ok") is True:
                window._after_jury_readiness(
                    command,
                    environment=environment,
                    auto_open_report=auto_open_report,
                    summary_config=summary_config,
                )
                return
            result = payload if not error and isinstance(payload, Mapping) else {}
            message = window._provider_catalog_error(result)
            selector = str(result.get("selector") or "")
            if selector:
                message = f"{selector}: {message}"
            failed = text["jury_readiness_failed"]
            window.llm_status.setText(failed)
            window.phase_label.setText(failed)
            window.current_activity.setText(
                text["current_activity"].format(activity=failed)
            )
            window._show_provider_check_warning(message)
            window._release_child_database_bootstrap()

        def _after_jury_readiness(
            self,
            command: Sequence[str],
            *,
            environment: Mapping[str, str] | None,
            auto_open_report: bool,
            preserve_run_environment: bool = False,
            summary_config: Mapping[str, Any] | None = None,
        ):
            window = self.window
            if not window._ensure_library_store_ready(allow_recovered=False):
                window._release_child_database_bootstrap()
                return
            launch_kwargs = {
                "environment": environment,
                "auto_open_report": auto_open_report,
            }
            if preserve_run_environment:
                launch_kwargs["preserve_run_environment"] = True
            if isinstance(summary_config, Mapping):
                launch_kwargs["summary_config"] = dict(summary_config)
            window._launch_process(command, **launch_kwargs)

        def _set_llm_preflight_status(self, state: str, *, providers: int = 0, models: int = 0):
            window = self.window
            text = self.text
            window._llm_preflight_status = state
            label = getattr(window, "llm_discovery_status", None)
            if label is not None:
                if state == "checking":
                    label.setText(text["llm_discovery_checking"])
                elif state == "ready":
                    label.setText(text["llm_discovery_ready"].format(
                        providers=providers, models=models,
                    ))
                elif state == "changed":
                    label.setText(text["llm_discovery_changed"])
                elif state == "error":
                    label.setText(text["llm_discovery_failed"])
                else:
                    label.setText(text["llm_discovery_idle"])
                color = (
                    "#63d98a" if window._dark else "#187343"
                ) if state == "ready" else (
                    "#ff746c" if window._dark else "#b42318"
                ) if state == "error" else ""
                label.setStyleSheet(f"color: {color};" if color else "")
            button = getattr(window, "llm_preflight_button", None)
            if button is not None:
                button.setEnabled(state != "checking" and not window._load_closed)

        def _start_llm_preflight(self):
            window = self.window
            llm_preflight_loader = self.llm_preflight_loader
            if (
                llm_preflight_loader is None or window._load_closed
                or window._llm_preflight_busy
            ):
                return
            window._llm_preflight_busy = True
            window._llm_preflight_generation_snapshot = dict(
                window._provider_check_generations
            )
            self._mark_states_before_preflight()
            window._set_llm_preflight_status("checking")
            window._queue_load("llm_preflight", llm_preflight_loader)
            if "llm_preflight" not in window._loading_kinds:
                window._llm_preflight_busy = False
                window._set_llm_preflight_status("error")

        def _mark_states_before_preflight(self):
            for state in self.window._provider_check_state.values():
                state["before_preflight"] = True

        def _provider_catalog_error(self, catalog: Mapping[str, Any]) -> str:
            text = self.text
            try:
                status_code = int(catalog.get("status_code"))
            except (TypeError, ValueError):
                status_code = None
            if status_code == 401:
                return text["provider_check_401"]
            if status_code == 403:
                return text["provider_check_403"]
            message = str(catalog.get("message") or "").strip()
            return message or text["provider_check_error"]

        def _llm_preflight_provider_summary(self, result: Mapping[str, Any]) -> str:
            window = self.window
            text = self.text
            provider_id = str(result.get("provider") or "")
            provider_name = window._llm_provider_name(provider_id)
            message = str(result.get("message") or "").strip()
            models = [str(model) for model in result.get("models", ())
                      if isinstance(model, str) and model]
            if result.get("ok") is not True:
                if result.get("status_code") in {401, 403}:
                    message = window._provider_catalog_error(result)
                elif result.get("installed") is False and provider_id not in {"ollama", "freetoken"}:
                    message = text["llm_discovery_not_installed"]
                elif result.get("authenticated") is False:
                    message = text["llm_discovery_not_signed_in"]
                else:
                    message = window._provider_catalog_error(result)
                return text["llm_discovery_provider_error"].format(provider=provider_name, message=message)
            if result.get("installed") is True and not result.get("options"):
                return f"{provider_name}: {text['llm_discovery_not_routable']}"
            if models:
                shown = models[:3]
                if len(models) > len(shown):
                    shown.append(text["llm_discovery_more_models"].format(count=len(models) - len(shown)))
                summary = text["llm_discovery_provider_models"].format(count=len(models), models=", ".join(shown))
                return f"{provider_name}: {summary}"
            return f"{provider_name}: {message or text['llm_discovery_provider_no_models']}"

        def _llm_provider_name(self, provider_id: str) -> str:
            return {
                "claude_cli": "Claude Code", "codex_cli": "ChatGPT",
                "openai_compatible": "OpenAI compatible",
                "gemini_cli": "Gemini CLI", "antigravity_cli": "Antigravity CLI",
                "opencode_cli": "OpenCode CLI", "cursor_cli": "Cursor CLI",
                "copilot_cli": "GitHub Copilot CLI",
                "antigravity": "Antigravity", "ollama": "Ollama", "ollama_local": "Ollama",
                "freetoken": "FreeToken", "freetoken_authenticated": "FreeToken", "openai": "OpenAI",
                "anthropic": "Anthropic", "gemini": "Gemini",
                "openrouter": "OpenRouter", "typesafe": "TypeSafe",
                "xai": "Grok (xAI)",
                "glm": "GLM", "mistral": "Mistral", "opencode": "OpenCode",
            }.get(provider_id, provider_id)

        def _provider_status_text(self, provider_id: str) -> str:
            window = self.window
            text = self.text
            state = window._provider_check_state.get(provider_id) or {}
            status = state.get("status") or "idle"
            if status == "checking":
                return text["provider_check_checking"]
            if status == "success":
                if provider_id == "host":
                    return text["provider_check_host_configured"]
                models = state.get("models") or []
                if models:
                    shown = [str(model) for model in models[:4]]
                    if len(models) > len(shown):
                        shown.append(text["llm_discovery_more_models"].format(
                            count=len(models) - len(shown),
                        ))
                    return text["provider_check_models"].format(
                        count=len(models), models=", ".join(shown),
                    )
                return str(state.get("message") or text["provider_check_no_models"])
            if status == "error":
                return str(state.get("message") or text["provider_check_error"])
            if status == "stale":
                return text["provider_check_changed"]
            return text["provider_check_idle"]

        def _apply_llm_preflight(self, payload: Any, error: Any):
            window = self.window
            window._llm_preflight_busy = False
            if error or not isinstance(payload, Mapping):
                window._set_llm_preflight_status("error")
                window._resolve_pending_jury_action_summary()
                return
            results = payload.get("providers")
            if not isinstance(results, Sequence) or isinstance(results, (str, bytes)):
                window._set_llm_preflight_status("error")
                window._resolve_pending_jury_action_summary()
                return
            successful_providers = 0
            model_count = 0
            detail_lines = []
            detail_tooltip_lines = []
            for result in results:
                if not isinstance(result, Mapping):
                    continue
                provider_id = str(result.get("provider") or "").strip()
                if not provider_id:
                    continue
                detail = window._llm_preflight_provider_summary(result)
                detail_lines.append(detail)
                detail_tooltip_lines.append(
                    f"{provider_id}: " + ", ".join(
                        str(model) for model in result.get("models", ())
                        if isinstance(model, str) and model
                    ) if result.get("models") else detail
                )
                if window._provider_check_generations.get(provider_id, 0) != (
                    window._llm_preflight_generation_snapshot.get(provider_id, 0)
                ):
                    continue
                current = window._provider_check_state.get(provider_id) or {}
                if current.get("status") == "checking" or (
                    current.get("source") == "check" and current.get("status") == "success"
                ) or (
                    # The CLI itself answered while this check was running: its
                    # success is newer than the error found here.
                    result.get("ok") is not True
                    and current.get("source") == "cli_inspect"
                    and current.get("status") == "success"
                    and not current.get("before_preflight")
                ) or (
                    # Reported missing while this check was running.
                    result.get("installed") is not False
                    and current.get("installed") is False
                    and not current.get("before_preflight")
                ):
                    if current.get("status") == "success":
                        successful_providers += 1
                        model_count += len(current.get("models") or ())
                    continue
                if result.get("installed") is True:
                    note_cli_found(window, provider_id)
                if result.get("ok") is True:
                    window._record_provider_catalog(provider_id, result, source="startup")
                    successful_providers += 1
                    model_count += len(window._provider_check_state[provider_id]["models"])
                else:
                    window._llm_catalogs.pop(provider_id, None)
                    window._provider_check_state[provider_id] = {
                        "status": "error", "source": "startup",
                        "message": window._provider_catalog_error(result),
                        "status_code": result.get("status_code"),
                        "installed": result.get("installed"),
                        "authenticated": result.get("authenticated"),
                    }
                    if result.get("installed") is False:
                        note_cli_missing(window, provider_id, self.text)
                    window._update_provider_check_controls(provider_id)
            details = getattr(window, "llm_discovery_details", None)
            if details is not None:
                details.setPlainText("\n".join(detail_lines))
                details.setToolTip("\n".join(detail_tooltip_lines))
            window._refresh_llm_choices()
            window._refresh_llm_status()
            window._set_llm_preflight_status(
                "ready" if successful_providers else "error",
                providers=successful_providers, models=model_count,
            )
            window._resolve_pending_jury_action_summary()

        def _record_provider_catalog(
            self, provider_id: str, catalog: Mapping[str, Any], *, source: str,
        ):
            window = self.window
            clean_catalog = dict(catalog)
            models = [str(item) for item in catalog.get("models", ())
                      if isinstance(item, str) and item]
            clean_catalog["provider"] = provider_id
            clean_catalog["models"] = models
            clean_catalog["options"] = [
                dict(option) for option in catalog.get("options", ())
                if isinstance(option, Mapping)
            ]
            window._llm_catalogs[provider_id] = clean_catalog
            window._refresh_ai_summary_models()
            window._provider_check_state[provider_id] = {
                "status": "success", "source": source,
                "models": models, "catalog": clean_catalog,
            }
            window._refresh_provider_model_editors(provider_id)
            window._update_provider_check_controls(provider_id)
            if source != "cli_inspect":
                window._resolve_pending_jury_action_summary()

        def _refresh_llm_status(self, *_args, preview=None):
            window = self.window
            text = self.text
            window._refresh_jury_model_buttons()
            preview = preview if isinstance(preview, Mapping) else window._selected_llm_preview()
            available = bool(preview.get("available"))
            reason = str(preview.get("reason") or "")
            if window._llm_role_preferences_invalid:
                status = text["llm_role_preferences_invalid"]
            elif available:
                status = text["llm_ready"]
            elif "jury1" in reason.casefold() and "no eligible lane" in reason.casefold():
                status = text["llm_jury1_required"]
            elif reason and reason != "no_verify_backend":
                status = text["llm_invalid_reason"].format(reason=reason)
            else:
                status = text["llm_unavailable"]
            window.llm_status.setText(status)
            can_change = window._process is None
            for jury1, jury2 in window.llm_role_choices.values():
                jury1.setEnabled(
                    can_change and (
                        not bool(jury1.property("summaryRememberedOnly"))
                        or jury1.isChecked()
                    )
                )
                jury2.setEnabled(
                    can_change and (
                        not bool(jury2.property("summaryRememberedOnly"))
                        or jury2.isChecked()
                    )
                )
            for button in window.jury_buttons:
                button.setEnabled(can_change)
            for proxy in getattr(window, "_atlas_options_controls", {}).get("severity", ()):
                proxy.setEnabled(can_change)

    return JuryStartupController


def build_jury_startup_controller(window, QtCore, QtWidgets, **dependencies):
    return _jurystartupcontroller_class(QtCore, QtWidgets)(window, **dependencies)
