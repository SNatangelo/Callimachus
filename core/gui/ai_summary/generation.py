"""AI summary generation, model options and catalog readiness for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from importlib import import_module
from typing import Any

from core.gui.cli_presence import cli_missing
from core.gui.jury.role_select import show_selection


@lru_cache(maxsize=None)
def _aisummarygenerationcontroller_class(QtCore):
    class AISummaryGenerationController:
        def __init__(self, window, *, run_environment_defaults, text, verify_candidates_loader):
            self.window = window
            self.run_environment_defaults = run_environment_defaults
            self.text = text
            self.verify_candidates_loader = verify_candidates_loader

        def _regenerate_ai_summary(self):
            window = self.window
            run_environment_defaults = self.run_environment_defaults
            text = self.text
            application_argv = import_module("core.gui.desktop").application_argv
            is_frozen = import_module("core.gui.desktop").is_frozen
            resource_root = import_module("core.gui.desktop").resource_root
            user_data_root = import_module("core.gui.desktop").user_data_root
            run_dir = window._run_dir
            if not isinstance(run_dir, str) or not window._display_run_done:
                return
            enabled = window._ai_summary_enabled(run_dir)
            if enabled is None:
                window._set_ai_summary_notice(text.get("ai_summary_status_unavailable", "AI summary status is unavailable."), "error")
                return
            if not enabled:
                return
            try:
                arguments = ["--run", run_dir, "--ai-summary", "--ai-summary-regenerate"]
                arguments.extend(("--ai-summary-language", "it" if str(window._language).lower().startswith("it") else "en"))
                command = application_argv(*arguments, source_root=resource_root())
                from core.app.settings.config import gui_dispatch_defaults
                process = QtCore.QProcess(window)
                environment = QtCore.QProcessEnvironment.systemEnvironment()
                for name in window._settings_environment_names:
                    environment.remove(name)
                for name, value in gui_dispatch_defaults(run_environment_defaults, {}).items():
                    environment.insert(str(name), str(value))
                process.setProcessEnvironment(environment)
                process.setWorkingDirectory(str(user_data_root() if is_frozen() else resource_root()))
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                window._summary_generation_error = True
                window._summary_generation_error_run_dir = run_dir
                window._set_ai_summary_notice(text.get("ai_summary_status_failed", "AI summary generation failed. You can retry it."), "error")
                return
            window._summary_generation_run_dir = run_dir
            window._summary_regenerated_run_dir = None
            window._summary_generation_error = False
            window._summary_generation_error_run_dir = None
            window._summary_generation_process = process
            process.finished.connect(
                lambda code, _status, process=process, run_dir=run_dir:
                    window._finish_ai_summary_generation(process, run_dir, int(code) == 0)
            )
            process.errorOccurred.connect(
                lambda _error, process=process, run_dir=run_dir:
                    window._finish_ai_summary_generation(process, run_dir, False)
            )
            window._refresh_ai_summary_controls()
            process.start(command[0], command[1:])

        def _finish_ai_summary_generation(self, process, run_dir: str, succeeded: bool):
            window = self.window
            if process is not window._summary_generation_process:
                return
            window._summary_generation_process = None
            window._summary_generation_error = not succeeded
            window._summary_generation_error_run_dir = run_dir if not succeeded else None
            # Shows the green tick for the summary just written.
            window._summary_regenerated_run_dir = run_dir if succeeded else None
            process.deleteLater()
            if succeeded:
                # A new report replaced the current one: read again which one that is.
                if window._snapshot_loading_run == run_dir:
                    window._invalidate_load("snapshot")
                    window._snapshot_loading_run = None
                window._request_snapshot(force=True)
                window._refresh_history_after_mutation()
            if window._run_dir == run_dir:
                window._update_run_controls()

        def _record_native_summary_failure(
            self, provider_id: str, result: Mapping[str, Any], message: str,
            *, action: str = "inspect",
        ):
            window = self.window
            state = str(result.get("state") or "error")
            account_failure = state in {
                "missing", "login_required", "expired", "update_required",
                "route_blocked", "account_route_blocked",
            } or result.get("installed") is False
            inspection_failure = action != "verify" and state in {
                "error", "network_error", "unsupported", "account_denied",
            }
            if not (account_failure or inspection_failure):
                return
            # A current native failure supersedes older generic discovery,
            # including a startup inventory that has not returned yet.
            window._provider_check_generations[provider_id] = (
                window._provider_check_generations.get(provider_id, 0) + 1
            )
            window._provider_check_requests.pop(provider_id, None)
            window._invalidate_load(f"provider_check:{provider_id}")
            window._provider_check_state[provider_id] = {
                "status": "error", "source": "cli_inspect", "message": message,
                "installed": result.get("installed"),
                "authenticated": result.get("authenticated"),
            }
            window._refresh_ai_summary_models()
            window._update_provider_check_controls(provider_id)

        def _refresh_ai_summary_models(self):
            window = self.window
            text = self.text
            selector = str(getattr(window, "_ai_summary_selector", "") or QtCore.QSettings("Callimachus", "Callimachus").value("ai_summary_selector", "") or "")
            options = window._configured_ai_summary_options()
            option_labels = dict(options)
            if selector:
                window._ai_summary_selector = selector
            availability = window._ai_summary_selection_state(
                selector, eligible_selectors=set(option_labels),
            )
            selection_label = window._ai_summary_selection_label(
                selector, eligible_options=option_labels,
            )
            selection_hint = ""
            if selector and availability != "available":
                hint_key = (
                    "ai_summary_model_not_verified"
                    if availability == "pending"
                    else "ai_summary_model_unavailable_context"
                )
                selection_hint = text.get(hint_key, "").format(
                    model=selection_label,
                )
            group = getattr(window, "_ai_summary_choice_group", None)
            exclusive = group.exclusive() if group is not None else False
            if group is not None:
                group.setExclusive(False)
            try:
                for value, checkbox in getattr(window, "_ai_summary_choices", {}).items():
                    available = value in option_labels
                    previous = checkbox.blockSignals(True)
                    try:
                        checkbox.setEnabled(available)
                        checkbox.setChecked(available and value == window._ai_summary_selector)
                        if value == selector and not available:
                            checkbox.setToolTip(selection_hint)
                            checkbox.setAccessibleDescription(selection_hint)
                    finally:
                        checkbox.blockSignals(previous)
            finally:
                if group is not None:
                    group.setExclusive(exclusive)
            button = getattr(window, "ai_summary_model", None)
            if button is None:
                return
            label = option_labels.get(window._ai_summary_selector, "")
            if not label and selector:
                label = selection_label
            # A chosen model keeps its provider icon while its check is still
            # pending; the tooltip says whether it is usable.
            shown_selector = window._ai_summary_selector if label else ""
            label = show_selection(window, button, shown_selector, label)
            button.setText(label or text.get("ai_summary_choose_model", "Choose a model"))
            button.setToolTip(selection_hint)
            button.setAccessibleDescription(selection_hint)
            button.setEnabled(window.ai_summary_enabled.isChecked())
            action_button = getattr(
                window, "_jury_action_summary_model_button", None,
            )
            if action_button is not None:
                action_label = label or text.get(
                    "ai_summary_choose_model", "Choose a model",
                )
                action_button.setText(action_button.fontMetrics().elidedText(
                    action_label, QtCore.Qt.TextElideMode.ElideRight,
                    max(1, action_button.width() - 24),
                ))
                action_button.setToolTip(selection_hint or selection_label)
                action_button.setAccessibleName(selection_label)
                action_button.setAccessibleDescription(selection_hint)
            chooser = getattr(window, "_atlante_jury_chooser", None)
            if chooser is not None:
                chooser._refresh_cli_model_test_feedback()
                if chooser.summary_mode:
                    chooser._refresh_badges()
                    chooser._update_summary()

        def _configured_ai_summary_options(self):
            # Discovery already requires a model and usable credential route.
            # Its "configured" flag describes Jury policy, not Summary eligibility.
            window = self.window
            verify_candidates_loader = self.verify_candidates_loader
            candidates = [(None, option, True) for option in (verify_candidates_loader() or ())]
            for provider, catalog in sorted(window._llm_catalogs.items()):
                state = window._provider_check_state.get(provider) or {}
                if state.get("status") in {"stale", "error"}:
                    continue
                available = catalog.get(
                    "model_inventory_available", catalog.get("ok"),
                ) if isinstance(catalog, Mapping) else None
                if available is False:
                    continue
                for option in catalog.get("options", ()) if isinstance(catalog, Mapping) else ():
                    candidates.append((provider, option, available is True))
            options = {}
            for provider, option, available in candidates:
                if not isinstance(option, Mapping):
                    continue
                backend = str(option.get("backend") or provider or "")
                if cli_missing(window, backend):
                    continue
                model = str(option.get("model") or "")
                selector = str(option.get("selector") or f"{backend}:{model}")
                if (
                    backend and model and backend.casefold() != "typesafe"
                    and (available or option.get("configured") is True)
                ):
                    options.setdefault(selector, str(option.get("label") or selector))
            return list(options.items())

        def _summary_catalog_pending_for(self, selector: str) -> bool:
            window = self.window
            backend, separator, _model = str(selector or "").partition(":")
            if not separator or not backend:
                return False
            provider = {
                "antigravity_cli": "antigravity",
                "ollama_local": "ollama",
                "freetoken_authenticated": "freetoken",
            }.get(backend, backend)
            state = window._provider_check_state.get(provider) or {}
            older_preflight = (
                state.get("source") == "cli_inspect"
                and state.get("status") == "error"
                and window._llm_preflight_generation_snapshot.get(provider, 0)
                != window._provider_check_generations.get(provider, 0)
            )
            if not older_preflight and (
                window._initial_llm_preflight_pending
                or window._llm_preflight_busy
                or window._llm_preflight_status == "checking"
            ):
                return True
            if state.get("status") == "checking":
                return True
            chooser = getattr(window, "_atlante_jury_chooser", None)
            native_busy = getattr(chooser, "_cli_setup_busy", {}).get(provider)
            return bool(
                (native_busy and native_busy[0] in {
                    "checking", "inspect", "discovering_models",
                })
                or (
                    getattr(chooser, "_cli_discovery_busy", False)
                    and getattr(chooser, "_cli_discovery_provider", "") == provider
                )
            )

        def _verify_action_summary_selector_eligible(self, selector: str) -> bool:
            window = self.window
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            eligible = {
                value for value, _label in window._configured_ai_summary_options()
            }
            if selector not in eligible:
                return False
            backend, separator, model = str(selector or "").partition(":")
            if not separator or not backend or not model:
                return False
            route = _local_cli_route(backend)
            if not route:
                return True
            provider = {
                "antigravity_cli": "antigravity",
            }.get(backend, backend)
            state = window._provider_check_state.get(provider) or {}
            catalog = window._llm_catalogs.get(provider) or {}
            if (
                catalog.get("model_inventory_available") is False
                or (window._local_cli_status.get(route) or {}).get("installed") is False
            ):
                return False
            if state.get("status") != "success" or model not in (catalog.get("models") or ()):
                return False
            if state.get("source") == "cli_inspect":
                return catalog.get("model_inventory_available") is True
            return bool(
                state.get("source") in {"startup", "check"}
                and catalog.get("ok") is True
                and catalog.get("authenticated") is True
            )

        def _summary_model_catalog_is_loading(self) -> bool:
            window = self.window
            return any(
                isinstance(state, Mapping) and state.get("status") == "checking"
                for state in window._provider_check_state.values()
            )

        def _cancel_pending_jury_summary_acceptance(self, dialog=None):
            window = self.window
            pending = getattr(window, "_jury_action_summary_pending", None)
            if not isinstance(pending, Mapping):
                return
            if dialog is not None and pending.get("dialog") is not dialog:
                return
            window._jury_action_summary_pending = None
            continue_button = pending.get("continue_button")
            if continue_button is not None:
                continue_button.setEnabled(True)
            status_label = pending.get("status_label")
            if status_label is not None:
                status_label.clear()
                status_label.setVisible(False)

        def _resolve_pending_jury_action_summary(self):
            window = self.window
            pending = getattr(window, "_jury_action_summary_pending", None)
            if not isinstance(pending, Mapping):
                return
            dialog = pending.get("dialog")
            summary_enabled = pending.get("summary_enabled")
            selector = str(pending.get("selector") or "")
            if (
                dialog is None
                or window._jury_action_dialog is not dialog
                or not dialog.isVisible()
                or window._load_closed
            ):
                window._cancel_pending_jury_summary_acceptance(dialog)
                return
            if (
                summary_enabled is None
                or not summary_enabled.isChecked()
                or str(getattr(window, "_ai_summary_selector", "") or "") != selector
            ):
                window._cancel_pending_jury_summary_acceptance(dialog)
                return
            eligible = window._verify_action_summary_selector_eligible(selector)
            if not eligible and window._summary_catalog_pending_for(selector):
                return
            window._jury_action_summary_pending = None
            continue_button = pending.get("continue_button")
            if continue_button is not None:
                continue_button.setEnabled(True)
            status_label = pending.get("status_label")
            if eligible:
                if status_label is not None:
                    status_label.clear()
                    status_label.setVisible(False)
                dialog.accept()
            elif status_label is not None:
                status_label.setText(window._summary_unavailable_notice(selector))
                status_label.setVisible(True)

    return AISummaryGenerationController


def build_ai_summary_generation_controller(window, QtCore, **dependencies):
    return _aisummarygenerationcontroller_class(QtCore)(window, **dependencies)
