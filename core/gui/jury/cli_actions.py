"""CLI setup state, progress and actions for the Jury chooser."""

from __future__ import annotations

import logging

from ..cli_setup import cli_setup_message
from .catalog import _CLI_PROVIDERS, _provider_label, canonical_provider
from collections.abc import Mapping
from typing import Any

_LOG = logging.getLogger(__name__)


class CliSetupActionController:
    """Owns CLI setup state/progress handling and setup actions; state stays on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser

    def _on_cli_setup_state_changed(
        self, provider: str, action: str, result: Mapping[str, Any],
        snapshot: tuple[Any, ...], model: str = "",
    ) -> None:
        chooser = self.chooser
        provider = canonical_provider(provider)
        if provider not in _CLI_PROVIDERS or action not in {"inspect", "install", "update", "login", "verify"}:
            return
        safe_result = dict(result)
        state = str(safe_result.get("state") or "error")
        # The wizard cleared its busy flag before reporting, so an update notice
        # refused because this provider was busy may be shown again now.
        retry = getattr(
            getattr(chooser.window, "_cli_update_notifier", None), "retry_deferred", None,
        )
        if callable(retry):
            try:
                retry()
            except Exception as exc:
                # The wizard swallows a raising handler: a notifier fault must
                # not drop this state update for the Jury.
                _LOG.warning("CLI update notice retry failed: %s", type(exc).__name__)
        if action == "verify":
            safe_result.pop("models", None)
            if (
                state != "cancelled" and model and provider == chooser.active_provider
                and not chooser.directory_open and snapshot == chooser._cli_status_snapshot(provider)
                and chooser._verification_model(provider)[0] == model
            ):
                success = state == "verified"
                fallback_key = "cli_setup_verified" if success else "cli_setup_test_failed"
                message_key = str(result.get("message_key") or (
                    "cli_setup_missing" if state == "missing" else fallback_key
                ))
                if message_key not in chooser.text:
                    message_key = fallback_key
                detail = cli_setup_message(chooser.text, {**result, "message_key": message_key})
                chooser._cli_model_test_result = (provider, snapshot, model, "success" if success else "error", detail)
        if chooser._cli_unverified_login_snapshots.get(provider) != snapshot:
            chooser._cli_unverified_login_snapshots.pop(provider, None)
        if state in {
            "missing", "login_required", "route_blocked", "account_route_blocked",
            "expired",
        } or safe_result.get("message_key") == "cli_setup_account_route_blocked" or (
            action == "login" and state in {
                "error", "network_error", "unsupported", "account_denied",
            }
        ):
            chooser._cli_unverified_login_snapshots.pop(provider, None)
        elif (
            provider == "antigravity"
            # An update does not sign in: it neither proves nor undoes a sign-in.
            and action in {"install", "login"}
            and state == "account_unverified"
            and safe_result.get("installed") is True
            and safe_result.get("authenticated") is False
            and safe_result.get("message_key") is None
        ):
            chooser._cli_unverified_login_snapshots[provider] = snapshot
        elif action in {"install", "login"} and state == "account_unverified":
            chooser._cli_unverified_login_snapshots.pop(provider, None)
        elif state in {"authenticated", "verified"}:
            chooser._cli_unverified_login_snapshots.pop(provider, None)
        if state == "cancelled":
            chooser._cli_setup_previous_status.pop(provider, None)
            chooser._cli_status_queue.invalidate(provider)
            if provider == chooser.active_provider and not chooser.directory_open:
                chooser._schedule_cli_status()
            return
        failure = state in {
            "error", "network_error", "unsupported", "account_denied",
            "model_unavailable", "rate_limited", "quota_exhausted",
        }
        fresh = True
        if action == "verify":
            # The test is bound to this exact selected model. Keep only prior
            # provider-wide account evidence when a model request fails.
            if state == "verified":
                safe_result.update(
                    state="authenticated", installed=True, authenticated=True,
                    message_key="cli_setup_authenticated",
                )
            elif failure or (
                provider == "antigravity" and state == "account_unverified"
                and safe_result.get("message_key") == "cli_setup_account_unverified"
            ):
                previous = chooser._cli_setup_previous_status.get(provider)
                previous_result = previous[1] if previous and previous[0] == snapshot else None
                if (
                    previous_result is not None
                    and chooser._can_test_cli_model(provider, snapshot, previous_result)
                ):
                    safe_result, fresh = dict(previous_result), False
        elif failure and action == "install" and safe_result.get("installed") is False:
            safe_result.update(state="missing", installed=False, authenticated=False)
        elif failure and action == "update" and safe_result.get("update_completed") is not True:
            safe_result.update(state="update_required", installed=True)
        elif failure and action == "login":
            safe_result.update(state="login_required", installed=True, authenticated=False)
        elif action in {"install", "update", "login"} and state in {
            "authenticated", "verified", "account_unverified", "login_required",
        }:
            safe_result.setdefault("installed", True)
        current_snapshot = chooser._cli_status_snapshot(provider)
        if snapshot != current_snapshot:
            chooser._cli_setup_previous_status.pop(provider, None)
            chooser._cli_unverified_login_snapshots.pop(provider, None)
            chooser._cli_status_queue.invalidate(provider)
            if provider == chooser.active_provider and not chooser.directory_open:
                chooser._schedule_cli_status()
            return
        chooser._cli_status_queue.remember(provider, snapshot, safe_result)
        if safe_result.get("state") == "update_required":
            # A wizard result for a provider not on screen never reaches
            # _apply_cli_status; the notifier dedupes the two calls per run.
            request = getattr(
                getattr(chooser.window, "_cli_update_notifier", None), "request_check", None,
            )
            if callable(request):
                request(provider)
        if state == "missing":
            queue_local_check = getattr(chooser.window, "_queue_local_cli_check", None)
            if callable(queue_local_check):
                queue_local_check(provider)
        chooser._cli_setup_previous_status.pop(provider, None)
        if fresh:
            chooser._cli_status_ctl.replace_outdated_error(provider, safe_result)
        cached = chooser._cli_status_queue.cached(provider, snapshot)
        if cached is not None and provider == chooser.active_provider and not chooser.directory_open:
            chooser._apply_cli_status(provider, snapshot, cached)
        elif fresh:
            # Another card is open: this provider's list and state still change.
            models = safe_result.get("models")
            chooser._record_cli_models(
                provider, models if isinstance(models, list) else None, result=safe_result,
            )
        if (
            action in {"install", "login"}
            and state == "account_unverified"
            and safe_result.get("installed") is True
            and safe_result.get("authenticated") is False
            and chooser._cli_unverified_login_snapshots.get(provider) == snapshot
        ):
            chooser._cli_status_queue.invalidate(provider)
            chooser._cli_setup_busy[provider] = ("discovering_models", snapshot)
            chooser._set_cli_discovery_busy(provider, True)
            if provider == chooser.active_provider and not chooser.directory_open:
                chooser.window.llm_picker_status.setText(
                    f"{_provider_label(chooser.window, provider)}: "
                    + chooser.text.get(
                        "jury_cli_discovering_models", "Discovering models…",
                    )
                )
            updates = getattr(
                chooser.window, "_provider_check_updates", lambda _p: {},
            )(provider)
            chooser._cli_status_queue.request(
                provider, snapshot, model=None, updates=updates,
            )
        record_failure = getattr(chooser.window, "_record_native_summary_failure", None)
        if callable(record_failure):
            record_failure(
                provider, safe_result, cli_setup_message(chooser.text, safe_result),
                action=action,
            )
        resolve_summary = getattr(chooser.window, "_resolve_pending_jury_action_summary", None)
        if callable(resolve_summary):
            resolve_summary()

    def _on_cli_setup_action_started(
        self, provider: str, action: str, snapshot: tuple[Any, ...],
    ) -> None:
        chooser = self.chooser
        provider = canonical_provider(provider)
        if provider not in _CLI_PROVIDERS:
            return
        if action in {"install", "update"}:
            invalidate = getattr(
                chooser.window, "_invalidate_local_cli_check", None,
            )
            if callable(invalidate):
                invalidate(provider)
        chooser._cli_setup_previous_status[provider] = (
            snapshot, chooser._cli_status_queue.cached(provider, snapshot),
        )
        if action != "inspect":
            chooser._cli_model_test_result = None
        chooser._cli_status_queue.invalidate(provider)
        chooser._set_cli_setup_busy(provider, action, snapshot, busy=True)

    def _on_cli_setup_progress(
        self, provider: str, action: str, snapshot: tuple[Any, ...],
        event: Mapping[str, Any],
    ) -> None:
        chooser = self.chooser
        provider = canonical_provider(provider)
        if provider not in _CLI_PROVIDERS:
            return
        state = str(event.get("state") or "")
        if event.get("busy") is False:
            chooser._set_cli_setup_busy(provider, action, snapshot, busy=False)
            if action in {"install", "update"}:
                invalidate = getattr(
                    chooser.window, "_invalidate_local_cli_check", None,
                )
                queue = getattr(chooser.window, "_queue_local_cli_check", None)
                if callable(invalidate):
                    invalidate(provider)
                if callable(queue):
                    queue(provider)
            return
        if state:
            chooser._set_cli_setup_busy(provider, action, snapshot, busy=True, state=state)
            if provider == chooser.active_provider and not chooser.directory_open:
                key = {
                    "installing": "cli_setup_installing",
                    "updating": "cli_setup_updating",
                    "logging_in": "cli_setup_logging_in",
                    "auth": "cli_setup_logging_in",
                    "verifying": "cli_setup_verifying",
                    "checking": "cli_setup_checking",
                }.get(state)
                if key:
                    chooser.window.llm_picker_status.setText(
                        f"{_provider_label(chooser.window, provider)}: "
                        + chooser.text.get(key, chooser.text.get("cli_setup_working", "Working…"))
                    )

    def _verification_model(self, provider: str) -> tuple[str | None, str]:
        chooser = self.chooser
        provider = canonical_provider(provider)
        if chooser.summary_mode:
            summary_selector = chooser._selected_summary_selector()
            selected = [summary_selector] if (
                summary_selector
                and canonical_provider(summary_selector.partition(":")[0]) == provider
                and summary_selector.partition(":")[2]
            ) else []
        else:
            role = str(getattr(chooser.window, "_llm_picker_role", "jury1"))
            selected_by_role = getattr(chooser.window, "_selected_llm_roles", lambda: {})()
            selected = [
                str(selector) for selector in selected_by_role.get(role, ())
                if canonical_provider(str(selector).partition(":")[0]) == provider
                and str(selector).partition(":")[2]
            ]
        highlighted = chooser._highlighted_cli_model(provider)
        if chooser.summary_mode and highlighted:
            checkbox = getattr(chooser.window, "_ai_summary_choices", {}).get(highlighted)
            if checkbox is None or not checkbox.isEnabled():
                highlighted = None
        if len(selected) == 1:
            return selected[0].partition(":")[2], ""
        if len(selected) > 1:
            if highlighted and highlighted in selected:
                return highlighted.partition(":")[2], ""
            return None, "cli_setup_model_ambiguous"
        if highlighted:
            return highlighted.partition(":")[2], ""
        return None, "cli_setup_model_required"

    def _highlighted_cli_model(self, provider: str) -> str | None:
        chooser = self.chooser
        try:
            item = chooser.window.llm_choices.currentItem()
            if item is None or item.parent() is None:
                return None
            if canonical_provider(item.data(0, chooser.QtCore.Qt.ItemDataRole.UserRole)) != provider:
                return None
            label = str(item.text(0) or "")
        except (AttributeError, RuntimeError, TypeError):
            return None
        labels = getattr(chooser.window, "_llm_option_labels", {})
        candidates = [
            str(selector) for selector, option_label in labels.items()
            if canonical_provider(str(selector).partition(":")[0]) == provider
            and str(option_label) == label
        ]
        return candidates[0] if len(candidates) == 1 else None

    def _retry_cli_action(self, provider: str, action: str, previous_model: str = "") -> bool:
        chooser = self.chooser
        provider = canonical_provider(provider)
        if provider not in _CLI_PROVIDERS:
            return False
        model = None
        if action == "verify":
            selected, message_key = chooser._verification_model(provider)
            if not selected or selected != previous_model:
                chooser.window.llm_picker_status.setText(chooser.text.get(
                    "cli_setup_model_changed",
                    chooser.text.get(message_key, "The selected Jury model changed."),
                ))
                return False
            model = selected
        controller = chooser._controller_map().get(provider)
        if controller is None:
            return False
        snapshot = chooser._cli_status_snapshot(provider)
        updates = getattr(chooser.window, "_provider_check_updates", lambda _p: {})(provider)
        return controller.start(action, snapshot=snapshot, model=model, updates=updates)

    def _open_cli_setup(self):
        chooser = self.chooser
        provider = canonical_provider(chooser.active_provider)
        factory = getattr(chooser.window, "_cli_setup_factory", None)
        if provider not in _CLI_PROVIDERS or not callable(factory):
            return
        action = chooser._cli_setup_actions.get(provider) or "inspect"
        controllers = chooser._controller_map()
        controller = controllers.get(provider)
        if controller is None:
            from ..cli_setup import CliSetupWizard

            window = chooser.window

            def invoke_chooser(method, *args):
                current = getattr(window, "_atlante_jury_chooser", None)
                callback = getattr(current, method, None)
                if callable(callback):
                    return callback(*args)
                return None

            controller = CliSetupWizard(
                chooser.window, chooser.QtCore, chooser.QtGui, chooser.QtWidgets,
                chooser.text, provider=provider, updates={}, factory=factory,
                inline_verification=True,
                state_changed=lambda *args: invoke_chooser(
                    "_on_cli_setup_state_changed", *args,
                ),
                action_started=lambda *args: invoke_chooser(
                    "_on_cli_setup_action_started", *args,
                ),
                progress_changed=lambda *args: invoke_chooser(
                    "_on_cli_setup_progress", *args,
                ),
                popup_changed=lambda *args: invoke_chooser(
                    "_on_cli_setup_popup_changed", *args,
                ),
                retry_requested=lambda *args: invoke_chooser(
                    "_retry_cli_action", *args,
                ),
            )
            controllers[provider] = controller
        snapshot = chooser._cli_status_snapshot(provider)
        if chooser._cli_unverified_login_snapshots.get(provider) != snapshot:
            chooser._cli_unverified_login_snapshots.pop(provider, None)
        cached = chooser._cli_status_queue.cached(provider, snapshot)
        if action == "verify" and (cached is None or not chooser._can_test_cli_model(provider, snapshot, cached)):
            if cached is None:
                chooser._schedule_cli_status()
            else:
                chooser._apply_cli_status(provider, snapshot, cached)
            return False
        if (
            getattr(controller, "_busy", False)
            and getattr(controller, "_auth_challenge", None) is not None
            and getattr(controller, "_operation_snapshot", None) == snapshot
        ):
            return controller.show()
        model = None
        if action == "verify":
            model, message_key = chooser._verification_model(provider)
            if not model:
                chooser.window.llm_picker_status.setText(
                    chooser.text.get(message_key, "Select one model for this Jury lane first.")
                )
                return
        updates = getattr(chooser.window, "_provider_check_updates", lambda _p: {})(provider)
        if not controller.start(
            action, snapshot=snapshot, model=model, updates=updates,
        ):
            return
