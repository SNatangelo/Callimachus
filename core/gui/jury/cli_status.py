"""CLI status, discovery and model-test feedback for the Jury chooser."""

from __future__ import annotations

from ..cli_presence import note_cli_found, note_cli_missing, reports_missing
from ..cli_setup import cli_setup_message
from .catalog import _CLI_PROVIDERS, _CONTEXT_RAG_NAMES, _provider_label, canonical_provider
from collections.abc import Mapping, Sequence
from typing import Any


class CliStatusController:
    """Owns CLI status queueing, application and model discovery; state stays on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser
        self.reinspected: set[str] = set()  # asked again, no other answer since

    def _cli_status_snapshot(self, provider: str) -> tuple[Any, ...]:
        chooser = self.chooser
        provider = canonical_provider(provider)
        context = tuple(
            (name, chooser._cli_setting_value(name))
            for name in sorted(_CONTEXT_RAG_NAMES)
        )
        updates = getattr(chooser.window, "_provider_check_updates", lambda _p: {})(provider)
        return (context, tuple(sorted(updates.items())))

    def _cli_status_model(self, provider: str) -> str:
        del provider
        return ""

    def _set_cli_discovery_label(self, provider: str) -> None:
        chooser = self.chooser
        if provider in _CLI_PROVIDERS:
            key = "jury_cli_discover_models"
            default = "Refresh model list"
        else:
            key = "provider_check_button"
            default = "Check models"
        chooser.window.llm_picker_check.setText(chooser.text.get(key, default))
        if provider in _CLI_PROVIDERS:
            # Refreshing the model list is a secondary step for a ready account.
            chooser.window.llm_picker_check.setVisible(
                chooser._cli_setup_actions.get(provider) == "verify"
            )
        chooser._update_action_row_layout()

    def _refresh_cli_setup_spinner(self) -> None:
        chooser = self.chooser
        provider = canonical_provider(chooser.active_provider)
        busy = provider in chooser._cli_setup_busy
        discovery_busy = chooser._cli_discovery_busy and provider == chooser._cli_discovery_provider
        try:
            from ..desktop import _spinner_icon

            frame = int(getattr(chooser.window, "_spinner_frame", 0))
            color = "#7ab4ff" if getattr(chooser.window, "_dark", False) else "#175fe6"
            icon = _spinner_icon(chooser.QtCore, chooser.QtGui, frame, color=color)
            if hasattr(chooser, "cli_setup_button"):
                chooser.cli_setup_button.setIcon(icon if busy else chooser.QtGui.QIcon())
            chooser.window.llm_picker_check.setIcon(
                icon if discovery_busy else chooser.QtGui.QIcon()
            )
        except (AttributeError, RuntimeError, TypeError):
            pass

    def _set_cli_setup_busy(
        self, provider: str, action: str, snapshot: tuple[Any, ...], *,
        busy: bool, state: str = "",
    ) -> None:
        chooser = self.chooser
        provider = canonical_provider(provider)
        if busy:
            chooser._cli_setup_busy[provider] = (state or action, snapshot)
        else:
            current = chooser._cli_setup_busy.get(provider)
            if current is not None and current[1] == snapshot:
                chooser._cli_setup_busy.pop(provider, None)
        if provider != chooser.active_provider or chooser.directory_open:
            return
        if busy:
            chooser._refresh_cli_model_test_feedback()
            controller = chooser._controller_map().get(provider)
            if (
                getattr(controller, "_busy", False)
                and getattr(controller, "_auth_challenge", None) is not None
                and getattr(controller, "_operation_snapshot", None) == snapshot
            ):
                chooser.cli_setup_button.setText(chooser.text.get(
                    "cli_setup_continue_signin", "Continue sign-in",
                ))
                chooser._update_action_row_layout()
                chooser.cli_setup_button.setEnabled(True)
                chooser._refresh_cli_setup_spinner()
                return
            state_key = {
                "checking": "cli_setup_checking",
                "installing": "cli_setup_installing",
                "updating": "cli_setup_updating",
                "logging_in": "cli_setup_logging_in",
                "auth": "cli_setup_logging_in",
                "verifying": "cli_setup_verifying",
            }.get(state, "cli_setup_working")
            chooser.cli_setup_button.setText(
                chooser.text.get(state_key, chooser.text.get("cli_setup_working", "Working…"))
            )
            chooser._update_action_row_layout()
            chooser.cli_setup_button.setEnabled(False)
        chooser._refresh_cli_setup_spinner()

    def _set_cli_discovery_busy(self, provider: str, busy: bool) -> None:
        chooser = self.chooser
        provider = canonical_provider(provider)
        if busy:
            chooser._cli_discovery_busy = True
            chooser._cli_discovery_provider = provider
            chooser.window.llm_picker_check.setText(chooser.text.get(
                "jury_cli_discovering_models", "Discovering models…",
            ))
            chooser._update_action_row_layout()
            chooser.window.llm_picker_check.setEnabled(False)
        elif provider == getattr(chooser, "_cli_discovery_provider", None):
            chooser._cli_discovery_busy = False
            chooser._cli_discovery_provider = ""
            if provider == chooser.active_provider:
                chooser._set_cli_discovery_label(provider)
                chooser.window.llm_picker_check.setEnabled(
                    callable(getattr(chooser.window, "_cli_setup_factory", None))
                )
            else:
                refresh_check = getattr(chooser.window, "_refresh_jury_picker_check", None)
                if callable(refresh_check):
                    refresh_check()
        chooser._refresh_cli_setup_spinner()

    def _schedule_cli_status(self):
        chooser = self.chooser
        provider = canonical_provider(chooser.active_provider)
        if chooser.directory_open or provider not in _CLI_PROVIDERS:
            chooser._cli_status_debounce.stop()
            return
        factory = getattr(chooser.window, "_cli_setup_factory", None)
        chooser._cli_status_queue.activate(provider)
        snapshot = chooser._cli_status_snapshot(provider)
        controller = chooser._controller_map().get(provider)
        if controller is not None and getattr(controller, "_busy", False):
            chooser._set_cli_setup_busy(
                provider, getattr(controller, "_current_action", "inspect"), snapshot,
                busy=True, state=getattr(controller, "_state", "checking"),
            )
            return
        cached = chooser._cli_status_queue.cached(provider, snapshot)
        if cached is not None:
            chooser._set_cli_setup_busy(provider, "inspect", snapshot, busy=False)
            chooser._set_cli_discovery_busy(provider, False)
            chooser._apply_cli_status(provider, snapshot, cached)
            return
        if not callable(factory):
            chooser.cli_setup_button.setText(chooser.text.get(
                "cli_setup_check_account", "Check account",
            ))
            chooser._update_action_row_layout()
            chooser.cli_setup_button.setEnabled(False)
            return
        chooser._cli_setup_actions[provider] = None
        chooser._cli_step_ctl.refresh_hint(provider)
        chooser.window.llm_picker_check.hide()
        chooser.cli_setup_button.setText(chooser.text.get("cli_setup_checking", "Checking CLI…"))
        chooser._update_action_row_layout()
        chooser.cli_setup_button.setEnabled(False)
        chooser._cli_set_status_busy(provider, snapshot)
        chooser.window.llm_picker_status.setText(
            f"{_provider_label(chooser.window, provider)}: "
            + chooser.text.get("cli_setup_checking", "Checking CLI and account…")
        )
        chooser._cli_status_debounce.stop()
        chooser._cli_status_debounce.start()

    def _cli_set_status_busy(self, provider: str, snapshot: tuple[Any, ...]) -> None:
        chooser = self.chooser
        chooser._set_cli_account_warning(False)
        chooser._cli_setup_busy[provider] = ("checking", snapshot)
        chooser._set_cli_discovery_busy(provider, True)
        chooser.window.llm_picker_check.setText(chooser.text.get(
            "cli_setup_checking", "Checking CLI…",
        ))
        chooser._update_action_row_layout()

    def _queue_active_cli_status(self):
        chooser = self.chooser
        provider = canonical_provider(chooser.active_provider)
        if chooser.directory_open or provider not in _CLI_PROVIDERS:
            return
        snapshot = chooser._cli_status_snapshot(provider)
        controller = chooser._controller_map().get(provider)
        if controller is not None and getattr(controller, "_busy", False):
            chooser._set_cli_setup_busy(
                provider, getattr(controller, "_current_action", "inspect"), snapshot,
                busy=True, state=getattr(controller, "_state", "checking"),
            )
            return
        cached = chooser._cli_status_queue.cached(provider, snapshot)
        if cached is not None:
            chooser._apply_cli_status(provider, snapshot, cached)
            return
        chooser._cli_status_queue.request(
            provider, snapshot, model=chooser._cli_status_model(provider),
            updates=getattr(chooser.window, "_provider_check_updates", lambda _p: {})(provider),
        )

    def _check_model_discovery(self):
        chooser = self.chooser
        provider = canonical_provider(chooser.active_provider)
        if provider in _CLI_PROVIDERS:
            chooser._discover_cli_models(provider)
        else:
            check = getattr(chooser.window, "_check_jury_models", None)
            if callable(check):
                check()

    def _discover_cli_models(self, provider: str) -> bool:
        chooser = self.chooser
        provider = canonical_provider(provider)
        if provider not in _CLI_PROVIDERS or chooser.directory_open:
            return False
        controller = chooser._controller_map().get(provider)
        if controller is not None and getattr(controller, "_busy", False):
            chooser.window.llm_picker_status.setText(chooser.text.get(
                "cli_setup_busy", "A CLI action is still in progress.",
            ))
            return False
        if not callable(getattr(chooser.window, "_cli_setup_factory", None)):
            return False
        snapshot = chooser._cli_status_snapshot(provider)
        updates = getattr(chooser.window, "_provider_check_updates", lambda _p: {})(provider)
        chooser._cli_status_queue.invalidate(provider)
        chooser._cli_status_queue.activate(provider)
        chooser._cli_set_status_busy(provider, snapshot)
        chooser.window.llm_picker_status.setText(
            f"{_provider_label(chooser.window, provider)}: "
            + chooser.text.get("jury_cli_discovering_models", "Discovering models…")
        )
        return chooser._cli_status_queue.request(
            provider, snapshot, model=None, updates=updates,
        )

    def _can_test_cli_model(
        self, provider: str, snapshot: tuple[Any, ...], result: Mapping[str, Any],
    ) -> bool:
        chooser = self.chooser
        state = result.get("state")
        if state in {"authenticated", "verified"}:
            return True
        if (
            provider != "antigravity" or state != "account_unverified"
            or result.get("installed") is not True or result.get("message_key") is not None
        ):
            return False
        # A guarded catalog allows an explicit test using the CLI's saved session.
        # Account access is confirmed only by the test result.
        models = result.get("models")
        return (
            isinstance(models, list) and any(isinstance(model, str) and model.strip() for model in models)
        ) or chooser._cli_unverified_login_snapshots.get(provider) == snapshot

    def _set_cli_account_warning(self, active: bool) -> None:
        chooser = self.chooser
        status = chooser.window.llm_picker_status
        if status.property("cliAccountWarning") == active:
            return
        status.setProperty("cliAccountWarning", active)
        status.style().unpolish(status)
        status.style().polish(status)
        status.updateGeometry()

    def _apply_cli_status(
        self, provider: str, snapshot: tuple[Any, ...], result: Mapping[str, Any],
    ) -> None:
        chooser = self.chooser
        state = str(result.get("state") or "error")
        account_blocked = (
            state in {"route_blocked", "account_route_blocked"}
            or result.get("message_key") == "cli_setup_account_route_blocked"
        )
        if state == "missing" or result.get("installed") is False:
            chooser._cli_unverified_login_snapshots.pop(provider, None)
            action = "install"
        elif state == "update_required":
            action = "update"
            # Look for a published newer version now; the notifier dedupes this.
            request = getattr(
                getattr(chooser.window, "_cli_update_notifier", None), "request_check", None,
            )
            if callable(request):
                request(provider)
        elif account_blocked:
            chooser._cli_unverified_login_snapshots.pop(provider, None)
            action = "inspect"
        elif state == "account_unverified":
            if (
                result.get("message_key") == "cli_setup_account_route_blocked"
                or chooser._cli_unverified_login_snapshots.get(provider) != snapshot
            ):
                chooser._cli_unverified_login_snapshots.pop(provider, None)
            action = "verify" if chooser._can_test_cli_model(provider, snapshot, result) else "login"
        elif state == "login_required":
            chooser._cli_unverified_login_snapshots.pop(provider, None)
            action = "login"
        elif state in {"authenticated", "verified"} or result.get("authenticated") is True:
            chooser._cli_unverified_login_snapshots.pop(provider, None)
            action = "verify"
        else:
            action = "inspect"
        chooser._cli_setup_actions[provider] = action
        chooser._refresh_provider_state()
        chooser._header_ctl.apply_level()
        models = result.get("models")
        chooser._record_cli_models(
            provider, models if isinstance(models, list) else None, result=result,
        )
        if provider == chooser.active_provider and not chooser.directory_open:
            button_key = {
                "install": "cli_setup_install", "login": "cli_setup_login",
                "update": "cli_setup_update", "verify": "cli_setup_test_model",
                "inspect": "cli_setup_check_again",
            }.get(action)
            chooser.cli_setup_button.setText(
                chooser.text.get(button_key, {
                    "install": "Install CLI", "login": "Sign in",
                    "update": "Update CLI", "verify": "Test model",
                    "inspect": "Check again",
                }[action])
            )
            chooser._update_action_row_layout()
            chooser.cli_setup_button.setEnabled(
                provider not in chooser._cli_setup_busy
                and callable(getattr(chooser.window, "_cli_setup_factory", None))
            )
            chooser.window.llm_picker_check.setEnabled(
                not chooser._cli_discovery_busy
                and callable(getattr(chooser.window, "_cli_setup_factory", None))
            )
            chooser._set_cli_discovery_label(provider)
            message_key = result.get("message_key")
            if not isinstance(message_key, str):
                message_key = {
                    "missing": "cli_setup_missing",
                    "login_required": "cli_setup_login_required",
                    "update_required": "cli_setup_update_required",
                    "authenticated": "cli_setup_authenticated",
                    "account_route_blocked": "cli_setup_account_route_blocked",
                    "route_blocked": "cli_setup_account_route_blocked",
                    "account_unverified": (
                        "cli_setup_agy_account_pending" if action == "verify"
                        else "cli_setup_account_unverified"
                    ),
                }.get(state, "cli_setup_error")
            detail = cli_setup_message(chooser.text, {**result, "message_key": message_key})
            chooser.window.llm_picker_status.setText(
                f"{_provider_label(chooser.window, provider)}: {detail}"
            )
            chooser._cli_step_ctl.refresh_hint(provider, detail)
            chooser._set_cli_account_warning(account_blocked)
            previous_test = chooser._cli_model_test_result
            if (
                action in {"install", "update", "login"}
                or account_blocked
            ) and (
                previous_test is not None and previous_test[:2] == (provider, snapshot)
                and previous_test[3] == "success"
            ):
                if account_blocked:
                    chooser._cli_model_test_result = None
                else:
                    chooser.show_cli_startup_failure(f"{provider}:{previous_test[2]}", detail)
                    return
            chooser._refresh_cli_model_test_feedback()

    def show_cli_startup_failure(self, selector: str, detail: str) -> None:
        chooser = self.chooser
        provider, separator, model = selector.partition(":")
        provider = canonical_provider(provider)
        if provider not in _CLI_PROVIDERS or not separator or not model:
            return
        chooser._cli_model_test_result = (
            provider, chooser._cli_status_snapshot(provider), model, "startup_error", detail,
        )
        chooser._refresh_cli_model_test_feedback()

    def _refresh_cli_model_test_feedback(self) -> None:
        chooser = self.chooser
        provider = canonical_provider(chooser.active_provider)
        button = chooser.cli_setup_button
        outcome, detail = "idle", ""
        heading, feedback = "", ""
        button_outcome = "idle"
        startup_error = False
        if not chooser.directory_open and provider in _CLI_PROVIDERS:
            model, _ = chooser._verification_model(provider)
            key = (provider, chooser._cli_status_snapshot(provider), model)
            result = chooser._cli_model_test_result
            if result is not None and result[:3] != key:
                chooser._cli_model_test_result = result = None
            if provider not in chooser._cli_setup_busy:
                if result is not None:
                    outcome, detail = result[3:]
                    startup_error = outcome == "startup_error"
                    if startup_error:
                        outcome = "error"
                        heading_key, heading_default = "cli_setup_startup_blocked", "Start blocked"
                    elif outcome == "success":
                        heading_key, heading_default = "cli_setup_test_passed", "Model verified"
                    else:
                        heading_key, heading_default = "cli_setup_test_failed", "Model test failed"
                    heading = chooser.text.get(heading_key, heading_default)
                    feedback = f"{model} — {detail}"
                if chooser._cli_setup_actions.get(provider) == "verify":
                    if not startup_error:
                        button_outcome = outcome
                    label_key, fallback = (
                        ("cli_setup_retry_verify", "Retry model test") if heading and not startup_error
                        else ("cli_setup_test_model", "Test model")
                    )
                    button.setText(chooser.text.get(label_key, fallback))
                    if outcome == "idle":
                        detail = chooser.text.get("cli_setup_quota_notice", "Sends a short request using the selected model.")
                    chooser._update_action_row_layout()
        box = chooser.cli_model_feedback_box
        if box.property("modelTestOutcome") != outcome:
            box.setProperty("modelTestOutcome", outcome)
            chooser._apply_cli_model_feedback_theme()
        chooser.cli_model_feedback_heading.setText(heading)
        chooser.cli_model_feedback.setText(feedback)
        box.setVisible(bool(heading))
        button.setToolTip(detail)
        if button.property("providerCheckState") != button_outcome:
            button.setProperty("providerCheckState", button_outcome)
            button.style().unpolish(button)
            button.style().polish(button)

    def _apply_cli_model_feedback_theme(self) -> None:
        chooser = self.chooser
        box = chooser.cli_model_feedback_box
        outcome = box.property("modelTestOutcome")
        if outcome not in {"success", "error"}:
            return
        dark = bool(getattr(chooser.window, "_dark", False))
        if outcome == "success":
            background, edge, ink = (
                ("#17362a", "#63d98a", "#ddf9e9") if dark else ("#edf9f0", "#348247", "#153e25")
            )
        else:
            palette = chooser._palette()
            background, edge, ink = (
                palette["error_background"], palette["error_border"], palette["error_text"]
            )
        box.setStyleSheet(
            f"QFrame#juryCliModelFeedbackBox {{ background: {background}; border: 1px solid {edge}; "
            f"border-radius: 6px; }}"
            f"QLabel {{ background: transparent; color: {ink}; }}"
            "QLabel#juryCliModelFeedbackHeading { font-weight: 650; }"
        )

    def _record_cli_models(
        self, provider: str, values: Sequence[Any] | None, *, result: Mapping[str, Any],
    ) -> None:
        chooser = self.chooser
        window = chooser.window
        if reports_missing(result):
            # The program is gone: its inventory goes with it.
            if note_cli_missing(window, provider, chooser.text):
                self._refresh_model_views(provider)
            return
        if result.get("installed") is True and note_cli_found(window, provider):
            # A local check started before this answer may not undo it.
            invalidate = getattr(window, "_invalidate_local_cli_check", None)
            if callable(invalidate):
                invalidate(provider)
            self._refresh_model_views(provider)
        catalogs = getattr(chooser.window, "_llm_catalogs", {})
        previous = catalogs.get(provider) if isinstance(catalogs, Mapping) else {}
        previous = previous or {}
        # Only a CLI that was found and gave access outranks a startup check
        # still running; after any other answer that check keeps its error.
        found = (
            result.get("installed") is not False
            and result.get("state") in {"authenticated", "verified", "account_unverified"}
            and result.get("message_key") != "cli_setup_account_route_blocked"
        )
        check_states = getattr(chooser.window, "_provider_check_state", None) or {}
        if not found and check_states.get(provider):
            check_states[provider]["before_preflight"] = True
        if values is None:
            unavailable = (
                result.get("installed") is False
                or result.get("state") in {
                    "missing", "login_required", "route_blocked",
                    "account_route_blocked", "expired", "update_required",
                }
                or result.get("message_key") == "cli_setup_account_route_blocked"
            )
            if not unavailable or not previous.get("models"):
                return
            # The CLI is still there (sign-in, update or route problem): this
            # changes Summary availability, not the existing inventory, Jury
            # catalog contract or provider status.
            catalogs[provider] = {**previous, "model_inventory_available": False}
            refresh_summary = getattr(chooser.window, "_refresh_ai_summary_models", None)
            if callable(refresh_summary):
                refresh_summary()
            return
        models = list(dict.fromkeys(
            value.strip() for value in values
            if isinstance(value, str) and value.strip()
        ))
        backend = "antigravity_cli" if provider == "antigravity" else provider
        model_env = {
            "codex_cli": "CODEX_CLI_MODEL",
            "claude_cli": "CLAUDE_CLI_MODEL",
            "antigravity_cli": "ANTIGRAVITY_CLI_MODEL",
        }.get(backend)
        previous_options = {
            str(option.get("selector") or ""): option
            for option in previous.get("options", ())
            if isinstance(option, Mapping)
        } if isinstance(previous, Mapping) else {}
        options = [
            {
                "selector": f"{backend}:{model}",
                "backend": backend,
                "model": model,
                "model_env": model_env,
                "label": f"{backend}: {model}",
                "configured": bool(previous_options.get(f"{backend}:{model}", {}).get("configured")),
                "jury1_selected": bool(previous_options.get(f"{backend}:{model}", {}).get("jury1_selected")),
                "jury2_selected": bool(previous_options.get(f"{backend}:{model}", {}).get("jury2_selected")),
            }
            for model in models
        ]
        # A discovered inventory permits choosing a model; it is not proof
        # of account authentication (notably for the Gemini CLI route).
        available = bool(models) and found
        catalog = {
            "provider": provider, "models": models, "options": options,
            "model_inventory_available": available,
        }
        state = (getattr(chooser.window, "_provider_check_state", None) or {}).get(provider) or {}
        if (
            isinstance(previous, Mapping) and dict(previous) == catalog
            and state.get("status") not in {"error", "stale"}
        ):
            return
        recorder = getattr(chooser.window, "_record_provider_catalog", None)
        if callable(recorder):
            recorder(provider, catalog, source="cli_inspect")
        else:
            llm_catalogs = getattr(chooser.window, "_llm_catalogs", None)
            if not isinstance(llm_catalogs, dict):
                llm_catalogs = {}
                chooser.window._llm_catalogs = llm_catalogs
            check_state = getattr(chooser.window, "_provider_check_state", None)
            if not isinstance(check_state, dict):
                check_state = {}
                chooser.window._provider_check_state = check_state
            llm_catalogs[provider] = catalog
            check_state[provider] = {
                "status": "success", "source": "cli_inspect",
                "models": models, "catalog": catalog,
            }
        recorded = (getattr(chooser.window, "_provider_check_state", None) or {}).get(provider)
        if recorded and not found:
            recorded["before_preflight"] = True
        if recorded and not models and result.get("state") in {"authenticated", "verified"}:
            recorded["message"] = chooser.text["cli_setup_models_unavailable"]
            update_controls = getattr(chooser.window, "_update_provider_check_controls", None)
            if callable(update_controls):
                update_controls(provider)
        self._refresh_model_views(provider)

    def _refresh_model_views(self, provider: str) -> None:
        chooser = self.chooser
        for name in (
            "_refresh_llm_choices", "_refresh_llm_status", "_refresh_jury_picker_check",
        ):
            refresh = getattr(chooser.window, name, None)
            if callable(refresh):
                refresh()
        if provider == chooser.active_provider:
            chooser._set_cli_discovery_label(provider)
            chooser.window.llm_picker_check.setEnabled(
                callable(getattr(chooser.window, "_cli_setup_factory", None))
            )

    def presence_changed(self, provider: str, *, installed: bool) -> None:
        """The local check found the CLI gone, or back: ask it again.

        Every earlier inspection answer, remembered or still running, is dropped.
        """
        chooser = self.chooser
        provider = canonical_provider(provider)
        controller = chooser._controller_map().get(provider)
        if provider not in _CLI_PROVIDERS or getattr(controller, "_busy", False):
            return
        if installed:
            self.reinspected.add(provider)
        chooser._cli_status_queue.invalidate(provider)
        busy = chooser._cli_setup_busy.get(provider)
        if busy is not None and busy[0] in {"checking", "discovering_models"}:
            chooser._cli_setup_busy.pop(provider, None)
            chooser._set_cli_discovery_busy(provider, False)
        if not callable(getattr(chooser.window, "_cli_setup_factory", None)):
            return
        if provider == chooser.active_provider and not chooser.directory_open:
            chooser._schedule_cli_status()
        elif installed:
            chooser._cli_status_queue.request(
                provider, chooser._cli_status_snapshot(provider),
                updates=getattr(
                    chooser.window, "_provider_check_updates", lambda _p: {},
                )(provider),
            )

    def replace_outdated_error(self, provider: str, result: Mapping[str, Any]) -> None:
        """A newer answer without a model list still ends an older error.

        Call it only with an answer the CLI has just given, never with a
        remembered one. Only a CLI that was found and answered about its account
        counts. The line then says what is known: signed in, account still to be
        verified (Antigravity, never reported as signed in) or not confirmed.
        """
        window, text = self.chooser.window, self.chooser.text
        states = getattr(window, "_provider_check_state", None)
        outcome = result.get("state")
        if (
            not isinstance(states, dict)
            or outcome not in {"authenticated", "verified", "account_unverified"}
            or result.get("installed") is False
        ):
            return
        known = states.get(provider) or {}
        if outcome != "account_unverified" or result.get("message_key") is None:
            # Newer than a startup check still running: that check may not undo it.
            known.pop("before_preflight", None)
        if isinstance(result.get("models"), list):
            return
        checking = not known and getattr(window, "_llm_preflight_busy", False)
        if known.get("status") != "error" and not checking:
            return
        state = {
            "status": "success", "source": "cli_inspect", "models": [],
            "installed": True, "authenticated": outcome != "account_unverified",
        }
        if outcome != "account_unverified":
            catalog = getattr(window, "_llm_catalogs", {}).get(provider) or {}
            if catalog.get("model_inventory_available") is True:
                state.update(models=list(catalog.get("models") or ()), catalog=catalog)
            state["message"] = text["cli_setup_models_unavailable"]
        elif result.get("message_key") is None:
            state["message"] = text["cli_setup_agy_account_pending"]
        else:
            state.update(status="error", message=cli_setup_message(text, result))
        states[provider] = state
        for name, arguments in (
            ("_refresh_ai_summary_models", ()), ("_update_provider_check_controls", (provider,)),
        ):
            refresh = getattr(window, name, None)
            if callable(refresh):
                refresh(*arguments)

    def _on_cli_status_result(self, envelope: Mapping[str, Any]) -> None:
        chooser = self.chooser
        provider = canonical_provider(envelope.get("provider"))
        generation = envelope.get("generation")
        snapshot = envelope.get("snapshot")
        result = envelope.get("result")
        if (
            provider not in _CLI_PROVIDERS or type(generation) is not int
            or not isinstance(snapshot, tuple) or not isinstance(result, Mapping)
            or not chooser._cli_status_queue.is_current(provider, generation)
        ):
            return
        if chooser._cli_unverified_login_snapshots.get(provider) != chooser._cli_status_snapshot(provider):
            chooser._cli_unverified_login_snapshots.pop(provider, None)
        if snapshot != chooser._cli_status_snapshot(provider):
            busy = chooser._cli_setup_busy.get(provider)
            if busy is not None and busy[0] == "checking" and busy[1] == snapshot:
                chooser._cli_setup_busy.pop(provider, None)
                chooser._set_cli_discovery_busy(provider, False)
                if provider == chooser.active_provider and not chooser.directory_open:
                    chooser._schedule_cli_status()
            return
        if result.get("state") == "cancelled":
            # No evidence was produced: keep the previous state, free the busy
            # controls and let the user (or the next request) check again.
            chooser._cli_setup_busy.pop(provider, None)
            chooser._set_cli_discovery_busy(provider, False)
            if provider == chooser.active_provider and not chooser.directory_open:
                chooser._cli_step_ctl.show_interrupted(provider)
            return
        if (
            result.get("state") in {
                "missing", "login_required", "route_blocked", "account_route_blocked",
            }
            or result.get("message_key") == "cli_setup_account_route_blocked"
        ):
            chooser._cli_unverified_login_snapshots.pop(provider, None)
        if result.get("state") != "missing":
            self.reinspected.discard(provider)
        else:
            queue_local_check = getattr(
                chooser.window, "_queue_local_cli_check", None,
            )
            invalidate = getattr(chooser.window, "_invalidate_local_cli_check", None)
            if callable(invalidate):
                # A check still running is older than this answer.
                invalidate(provider)
            if callable(queue_local_check):
                queue_local_check(provider)
        chooser._cli_setup_busy.pop(provider, None)
        chooser._set_cli_discovery_busy(provider, False)
        self.replace_outdated_error(provider, result)
        if provider == chooser.active_provider and not chooser.directory_open:
            chooser._apply_cli_status(provider, snapshot, result)
        else:
            models = result.get("models")
            chooser._record_cli_models(
                provider, models if isinstance(models, list) else None, result=result,
            )
        record_failure = getattr(chooser.window, "_record_native_summary_failure", None)
        if callable(record_failure):
            record_failure(provider, result, cli_setup_message(chooser.text, result))
        resolve_summary = getattr(chooser.window, "_resolve_pending_jury_action_summary", None)
        if callable(resolve_summary):
            resolve_summary()

    def _shutdown_cli_status_queue(self, *_args) -> None:
        chooser = self.chooser
        if chooser._cli_status_shutdown:
            return
        chooser._cli_status_shutdown = True
        chooser._cli_status_debounce.stop()
        chooser._cli_status_queue.shutdown()
