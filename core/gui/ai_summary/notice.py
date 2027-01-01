"""AI summary notices, selector controls and selection state for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import import_module

from core.gui.ai_summary.reason import localized_summary_reason


@lru_cache(maxsize=None)
def _aisummarynoticecontroller_class(QtCore):
    class AISummaryNoticeController:
        def __init__(self, window, *, QtGui, report_choice, text):
            self.window = window
            self.report_choice = report_choice
            self.QtGui = QtGui
            self.text = text

        def _set_ai_summary_notice(self, message: str, kind: str, *, visible: bool = True):
            window = self.window
            status = getattr(window, "ai_summary_status", None)
            notice = getattr(window, "ai_summary_notice", None)
            if status is None or notice is None:
                return
            status.setText(message)
            status.setVisible(visible)
            notice.setVisible(visible)
            status.setProperty("noticeKind", kind)
            # The Sources page shows this notice for an error/invalid state and
            # while a requested regeneration runs ("busy") or has finished ("done").
            notice.setVisible(bool(visible and kind in {"error", "invalid", "busy", "done"}))
            window._refresh_ai_summary_notice_theme()

        def _refresh_ai_summary_notice_theme(self):
            window = self.window
            icon_label = getattr(window, "ai_summary_notice_icon", None)
            status = getattr(window, "ai_summary_status", None)
            notice = getattr(window, "ai_summary_notice", None)
            if icon_label is None or status is None or notice is None:
                return
            kind = status.property("noticeKind") or "info"
            tone = {"invalid": "warning", "busy": "info", "done": "ready"}.get(kind, kind)
            key = "check" if tone == "ready" else "warning" if tone in {"warning", "error"} else "info"
            window._apply_semantic_notice_theme(notice, icon_label, status, tone, key)
            if kind == "busy":
                self._advance_ai_summary_spinner(int(getattr(window, "_spinner_frame", 0)))
            status.setAccessibleName(status.text())

        def _apply_semantic_notice_theme(self, frame, icon_label, label, kind: str, icon_key: str):
            window = self.window
            QtGui = self.QtGui
            if frame is None or icon_label is None or label is None:
                return
            colors = {
                "info": ("#1769c2", "#74b8ff"),
                "ready": ("#218447", "#69d391"),
                "warning": ("#9a6500", "#f2c15c"),
                "error": ("#bd3447", "#ff8797"),
            }
            light, dark = colors.get(kind, colors["info"])
            color = dark if window._dark else light
            red, green, blue, _alpha = QtGui.QColor(color).getRgb()
            object_name = frame.objectName()
            frame.setProperty("noticeKind", kind)
            frame.setStyleSheet(
                f"QFrame#{object_name} {{"
                f"background: rgba({red}, {green}, {blue}, {28 if window._dark else 18});"
                f"border: 1px solid rgba({red}, {green}, {blue}, 80); border-radius: 7px;"
                f"}} QFrame#{object_name} QLabel {{ background: transparent; border: 0; }}"
            )
            from ..presentation.icons import icon as atlas_icon
            icon_label.setPixmap(atlas_icon(QtCore, QtGui, icon_key, color, 18).pixmap(18, 18))
            icon_label.setProperty("noticeIconKey", icon_key)
            label.setStyleSheet(f"color: {color}; font-weight: normal; background: transparent;")

        def _advance_ai_summary_spinner(self, frame: int):
            window = self.window
            status = getattr(window, "ai_summary_status", None)
            icon_label = getattr(window, "ai_summary_notice_icon", None)
            if status is None or icon_label is None or status.property("noticeKind") != "busy":
                return
            from core.gui.desktop import _spinner_icon
            color = "#74b8ff" if window._dark else "#1769c2"
            icon_label.setPixmap(_spinner_icon(QtCore, self.QtGui, frame, color=color).pixmap(18, 18))

        def _refresh_ai_summary_controls(self, *, active: bool = False):
            window = self.window
            text = self.text
            status = getattr(window, "ai_summary_status", None)
            button = getattr(window, "ai_summary_retry_button", None)
            if status is None or button is None:
                return
            run_dir = window._run_dir
            if not isinstance(run_dir, str) or not run_dir:
                window._set_ai_summary_notice("", "info", visible=False)
                button.hide()
                return
            enabled = window._ai_summary_enabled(run_dir)
            if enabled is None:
                window._set_ai_summary_notice(
                    text.get("ai_summary_status_unavailable", "AI summary status is unavailable."),
                    "error", visible=bool(window._display_run_done),
                )
                button.hide()
                return
            if not enabled:
                window._set_ai_summary_notice("", "info", visible=False)
                button.hide()
                return
            report_path = None if active else window._current_report_path()
            summary = self.report_choice(run_dir, report_path).summary if report_path else ""
            has_summary = summary == "ready"
            regenerated = getattr(window, "_summary_regenerated_run_dir", None) == run_dir
            failed = bool(
                window._summary_unavailable_reason and window._summary_unavailable_run_dir == run_dir
            )
            writing = window._summary_in_progress()
            if writing and (failed or window._stopping):
                window._set_ai_summary_notice(text.get(
                    "ai_summary_status_without",
                    "The report is being written without the AI summary…",
                ), "busy")
            elif writing or (
                regenerated and not has_summary and window._snapshot_loading_run == run_dir
            ) or (
                window._summary_generation_process is not None
                and window._summary_generation_run_dir == run_dir
            ):
                window._set_ai_summary_notice(
                    text.get("ai_summary_status_running", "AI summary in progress…"), "busy",
                )
            elif window._summary_generation_error and window._summary_generation_error_run_dir == run_dir:
                window._set_ai_summary_notice(text.get(
                    "ai_summary_status_regeneration_failed" if has_summary else "ai_summary_status_failed",
                    "Summary regeneration failed; the previous summary remains available." if has_summary else "AI summary generation failed. You can retry it.",
                ), "error")
            elif has_summary and regenerated:
                window._set_ai_summary_notice(text.get("ai_summary_status_regenerated", "AI summary regenerated."), "done")
            elif has_summary:
                window._set_ai_summary_notice(text.get("ai_summary_status_ready", "AI summary is ready."), "ready")
            elif failed:
                window._set_ai_summary_notice(text.get(
                    "ai_summary_status_post_run_failed",
                    "The AI summary could not be created ({reason}). The report is complete; you can regenerate the summary later.",
                ).format(reason=localized_summary_reason(
                    window._summary_unavailable_reason, text)[:300]), "error")
            elif summary == "unusable":
                window._set_ai_summary_notice(
                    text.get("ai_summary_status_invalid", "AI summary is invalid or stale. The original report remains available."),
                    "invalid",
                )
            elif (
                summary == "missing" and window._display_run_done
                and window._display_references_only is not True
            ):
                window._set_ai_summary_notice(text.get(
                    "ai_summary_status_missing",
                    "The AI summary was not created. The report is complete; you can create the summary now.",
                ), "invalid")
            else:
                window._set_ai_summary_notice("", "info", visible=False)
            has_summary = has_summary or summary == "unusable"
            button.setText(text.get(
                "ai_summary_regenerate" if has_summary else "ai_summary_retry",
                "Regenerate AI summary" if has_summary else "Retry AI summary",
            ))
            button.setVisible(bool(window._display_run_done and not active))
            button.setEnabled(window._summary_generation_process is None)

        def _summary_unavailable_notice(self, selector: str) -> str:
            window = self.window
            text = self.text
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            options = dict(window._configured_ai_summary_options())
            label = window._ai_summary_selection_label(
                selector, eligible_options=options,
            )
            backend, separator, _model = str(selector or "").partition(":")
            provider = {
                "antigravity_cli": "antigravity",
                "ollama_local": "ollama",
                "freetoken_authenticated": "freetoken",
            }.get(backend, backend)
            provider_name = window._llm_provider_name(backend) if backend else text["llm_model"]
            state = window._provider_check_state.get(provider) or {}
            catalog = window._llm_catalogs.get(provider) or {}
            route = _local_cli_route(backend) if backend else None
            local_status = window._local_cli_status.get(route) or {}
            if (
                state.get("installed") is False
                or catalog.get("installed") is False
                or local_status.get("installed") is False
            ):
                reason = text["llm_discovery_not_installed"]
            elif state.get("status") == "error":
                reason = (
                    str(state["message"])
                    if state.get("source") == "cli_inspect" and state.get("message")
                    else text["llm_discovery_not_signed_in"]
                    if route and state.get("authenticated") is False
                    else str(state.get("message") or text["provider_check_error"])
                )
            elif state.get("status") == "stale":
                reason = text["provider_check_changed"]
            elif catalog.get("model_inventory_available") is False:
                reason = text["ai_summary_inventory_unverified"].format(
                    provider=provider_name,
                )
            elif state.get("status") == "success" or catalog:
                if _model in (catalog.get("models") or ()):
                    reason = text["ai_summary_inventory_unverified"].format(
                        provider=provider_name,
                    )
                    return text["ai_summary_model_unavailable_reason"].format(
                        model=label, reason=reason,
                    )
                return text["ai_summary_model_not_listed"].format(
                    model=label, provider=provider_name,
                )
            elif window._llm_preflight_status in {"ready", "error"}:
                return text["ai_summary_catalog_unverified"].format(
                    model=label, provider=provider_name,
                )
            else:
                return text["ai_summary_model_unavailable_context"].format(
                    model=label,
                )
            return text["ai_summary_model_unavailable_reason"].format(
                model=label, reason=reason,
            )

        def _ai_summary_selection_label(
            self, selector: str, *, eligible_options=None,
        ) -> str:
            window = self.window
            selector = str(selector or "")
            if eligible_options is None:
                eligible_options = dict(window._configured_ai_summary_options())
            if selector in eligible_options:
                return str(eligible_options[selector])
            backend, separator, model = selector.partition(":")
            if separator and backend and model:
                return f"{window._llm_provider_name(backend)}: {model}"
            return selector

        def _ai_summary_selection_state(
            self, selector: str, *, eligible_selectors=None,
        ) -> str:
            window = self.window
            _local_cli_route = import_module("core.gui.desktop")._local_cli_route
            selector = str(selector or "")
            if not selector:
                return "unavailable"
            if eligible_selectors is None:
                eligible_selectors = {
                    value for value, _label in window._configured_ai_summary_options()
                }
            if selector in eligible_selectors:
                return "available"
            backend, separator, model = selector.partition(":")
            if not separator or not backend or not model:
                return "unavailable"
            provider = {
                "antigravity_cli": "antigravity",
                "ollama_local": "ollama",
                "freetoken_authenticated": "freetoken",
            }.get(backend, backend)
            state = window._provider_check_state.get(provider) or {}
            catalog = window._llm_catalogs.get(provider)
            local_route = _local_cli_route(backend)
            local_status = window._local_cli_status.get(local_route) or {}
            if (
                local_status.get("installed") is False
                or state.get("status") in {"error", "stale", "success"}
                or catalog is not None
            ):
                return "unavailable"
            return "pending"

        def _on_ai_summary_selection_toggled(self, selector: str, checked: bool):
            window = self.window
            if checked:
                window._set_ai_summary_selector(selector)

        def _show_ai_summary_chooser(self):
            window = self.window
            window._show_jury_models(
                str(getattr(window, "_llm_picker_role", "jury1")),
                summary_mode=True,
            )

        def _set_ai_summary_selector(self, selector: str):
            window = self.window
            window._ai_summary_selector = str(selector or "")
            settings = QtCore.QSettings("Callimachus", "Callimachus")
            settings.setValue("ai_summary_selector", window._ai_summary_selector)
            settings.sync()
            window._refresh_ai_summary_models()

        def _save_ai_summary_preference(self, *_args):
            window = self.window
            settings = QtCore.QSettings("Callimachus", "Callimachus")
            selector = str(getattr(window, "_ai_summary_selector", "") or "")
            settings.setValue("ai_summary_enabled", window.ai_summary_enabled.isChecked())
            settings.setValue("ai_summary_selector", selector)
            settings.sync()
            chooser = getattr(window, "_atlante_jury_chooser", None)
            if chooser is not None:
                if not window.ai_summary_enabled.isChecked() and chooser.summary_mode:
                    chooser.refresh(str(getattr(window, "_llm_picker_role", "jury1")))
                else:
                    chooser._update_header_role()
            window._refresh_ai_summary_models()

    return AISummaryNoticeController


def build_ai_summary_notice_controller(window, QtCore, **dependencies):
    return _aisummarynoticecontroller_class(QtCore)(window, **dependencies)
