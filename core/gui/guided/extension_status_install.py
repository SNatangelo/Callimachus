# core/gui/guided/extension_status_install.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch browser extension status and install (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache
from typing import Mapping

from .theme import _status_foregrounds, _status_badge_surfaces

# A link that comes back within these status checks (about 5 seconds) was only
# late: the extension retries by itself after 1 and 3 seconds.
_LATE_LINK_CHECKS = 4


@lru_cache(maxsize=None)
def build_extension_status_controller(QtCore, QtGui, BrowserInstallWorker, install_extension, extension_status, open_browser_url, native_access_issue, _EXTENSION_ACK_TIMEOUT_MS):
    class ExtensionStatusController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels
            self._had_link = False
            self._checks_without_link = 0

        def install_browser_extension(
            self, _checked=False, *, show_instructions=True, repair_only=False, after_install=None,
        ):
            window = self._window
            labels = self._labels
            if window._browser_install_thread is not None:
                if callable(after_install):
                    window._browser_install_after.append(after_install)
                return True
            window._browser_install_after = [after_install] if callable(after_install) else []
            window._browser_install_show_result = show_instructions
            window._browser_install_close_when_finished = False
            window.install_extension_button.setEnabled(False)
            window.statusBar().showMessage(labels["guided_fetch_extension_installing"], 0)
            thread = QtCore.QThread(window)
            state_root = window._browser_capture_service.state_root
            def installer(browser="chrome"):
                kwargs = {"state_root": state_root}
                if repair_only:
                    kwargs["_repair_only"] = True
                return install_extension(browser, **kwargs)

            worker = BrowserInstallWorker(
                installer
            )
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.finished.connect(thread.quit)
            window._connect_gui_signal(
                worker.finished, window._browser_extension_install_worker_finished,
            )
            thread.finished.connect(worker.deleteLater)
            window._connect_gui_signal(
                thread.finished, window._browser_extension_install_thread_finished,
            )
            window._browser_install_thread = thread
            window._browser_install_worker = worker
            window._browser_install_outcome = None
            thread.start()
            return True

        def browser_extension_install_worker_finished(self, outcome):
            window = self._window
            window._browser_install_outcome = outcome

        def browser_extension_install_message(self, result, status):
            window = self._window
            labels = self._labels
            if window._is_current_guided_fetch_link(status):
                return labels["guided_fetch_extension_connected_result"]
            if result.get("extension_installed") is True:
                if result.get("registered") is True:
                    return labels["guided_fetch_extension_setup_registered"]
                return labels["guided_fetch_extension_registration_failed"]
            reason = result.get("install_reason")
            if result.get("install_requested") is True and reason == "restart_required":
                message = labels["guided_fetch_extension_install_restart_required"]
            elif result.get("install_requested") is True and reason == "automatic_install_pending":
                message = labels["guided_fetch_extension_install_automatic_pending"]
            elif reason == "authorization_unavailable":
                message = labels["guided_fetch_extension_authorization_unavailable"]
            elif reason == "authorization_failed":
                message = labels["guided_fetch_extension_authorization_failed"]
            elif reason in {"cancelled", "permission_denied"}:
                message = labels["guided_fetch_extension_install_cancelled"]
            elif reason == "failed":
                message = labels["guided_fetch_extension_install_failed"]
            elif result.get("opened") is True:
                message = labels["guided_fetch_extension_store_opened"]
            else:
                store_url = str(result.get("url") or (
                    "https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk"
                ))
                message = labels["guided_fetch_extension_store_not_opened"].format(
                    url=store_url,
                )
                return message
            if result.get("opened") is not True:
                store_url = str(result.get("url") or (
                    "https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk"
                ))
                message += "\n\n" + labels["guided_fetch_extension_store_recovery"].format(
                    url=store_url,
                )
            return message

        def browser_extension_install_thread_finished(self):
            window = self._window
            labels = self._labels
            window._join_worker_thread(window._browser_install_thread)
            outcome = window._browser_install_outcome
            window._browser_install_thread = None
            window._browser_install_worker = None
            window._browser_install_outcome = None
            close_when_finished = window._browser_install_close_when_finished
            window._browser_install_close_when_finished = False
            callbacks = window._browser_install_after
            window._browser_install_after = []
            result = None
            error = (
                outcome.get("error") if isinstance(outcome, Mapping)
                else labels.get(
                    "guided_fetch_extension_no_result",
                    "The extension setup did not return a result.",
                )
            )
            if error is None:
                result = outcome.get("result")
                if not isinstance(result, Mapping):
                    error = labels.get(
                        "guided_fetch_extension_invalid_result",
                        "The extension setup did not return a valid result.",
                    )
            if close_when_finished:
                callbacks = []
            elif error is not None:
                window._set_extension_status_failure(
                    "guided_fetch_connection_setup_failed_detail", error,
                )
                window.statusBar().showMessage(
                    labels["guided_fetch_extension_setup_failed"], 12_000,
                )
                if window._browser_install_show_result:
                    window._application_modal_warning(
                        labels.get(
                            "guided_fetch_extension_setup_title",
                            "Install browser extension",
                        ),
                        str(error),
                    )
            else:
                status = window._refresh_browser_extension_status() or {"status": "unknown"}
                message = window._browser_extension_install_message(result, status)
                window.statusBar().showMessage(message, 15_000)
                if result.get("opened") is not True:
                    window.statusBar().setToolTip(message)
                if window._browser_install_show_result:
                    window._application_modal_information(
                        labels.get(
                            "guided_fetch_extension_setup_title",
                            "Install browser extension",
                        ),
                        message,
                    )
            if not close_when_finished and error is None:
                for callback in callbacks:
                    callback(result)
            if close_when_finished:
                window.close()

        def set_extension_status_state(self, tone, title_key, detail_key, status):
            window = self._window
            labels = self._labels
            previous_tone = window._extension_status_tone
            previous_action = (
                window.install_extension_button.text(),
                window.install_extension_button.isHidden(),
                window._extension_status_title_key,
                window._extension_status_detail_key,
            )
            window._extension_status_tone = tone
            if window._extension_status_title_key != title_key:
                window._extension_status_title_key = title_key
                window.browser_extension_status.setText(labels[title_key])
            if window._extension_status_detail_key != detail_key:
                window._extension_status_detail_key = detail_key
                window.browser_extension_detail.setText(labels[detail_key])
            window._extension_status_action_mode = (
                "reconnect"
                if isinstance(status, Mapping)
                and (
                    status.get("extension_installed") is True
                    or status.get("_status_read_error") is True
                )
                else "install"
            )
            action_label = (
                labels["guided_fetch_connection_reconnect"]
                if window._extension_status_action_mode == "reconnect"
                else labels["guided_fetch_assisted_browser"]
            )
            if window.install_extension_button.text() != action_label:
                window.install_extension_button.setText(action_label)
            should_hide = tone == "green"
            if window.install_extension_button.isHidden() != should_hide:
                window.install_extension_button.setVisible(not should_hide)
            should_enable = (
                not window._proceed_preparing
                and not window._extension_status_waiting
                and not window._extension_status_setup_pending
                and window._browser_install_thread is None
            )
            if window.install_extension_button.isEnabled() != should_enable:
                window.install_extension_button.setEnabled(should_enable)
            # A new title or detail text needs its wrapped height reserved again.
            if previous_action != (
                window.install_extension_button.text(),
                window.install_extension_button.isHidden(),
                window._extension_status_title_key,
                window._extension_status_detail_key,
            ):
                QtCore.QTimer.singleShot(0, window, window._update_action_layouts)
            window.extension_status_box.setProperty("statusTone", tone)
            show_access_warning = bool(native_access_issue) and tone != "green"
            if window.browser_extension_access_warning.isHidden() == show_access_warning:
                window.browser_extension_access_warning.setVisible(show_access_warning)
            host, extension = (
                labels.get(f"guided_fetch_extension_value_{str(value).lower()}", str(value))
                for value in (status.get("host_registered"), status.get("extension_installed"))
            )
            window.browser_extension_status.setToolTip(
                labels.get(
                    "guided_fetch_extension_facts",
                    "Native host registered: {host}\nExtension installed: {extension}",
                ).format(host=host, extension=extension)
                + f"\n\n{labels['guided_fetch_extension_binding_tooltip']}"
                + (
                    f"\n\n{window._extension_status_error_text}"
                    if window._extension_status_error_text else ""
                )
            )
            if tone == "blue":
                if not window._extension_status_spinner_timer.isActive():
                    window._extension_status_spinner_timer.start()
            else:
                window._extension_status_spinner_timer.stop()
                window._extension_status_spinner_phase = 0
            if (
                tone != previous_tone
                or window._extension_status_last_theme != window._dark_theme
            ):
                window._apply_extension_status_appearance()

        def apply_extension_status_appearance(self):
            window = self._window
            from ..presentation.icons import icon as atlas_icon

            tone = window._extension_status_tone
            foregrounds = _status_foregrounds(dark=window._dark_theme)
            icon_key = {
                "green": "check", "amber": "warning",
                "blue": "loading", "red": "alert", "neutral": "info",
            }.get(tone, "warning")
            pixmap = atlas_icon(
                QtCore, QtGui, icon_key, color=foregrounds.get(tone, foregrounds["neutral"]),
                size=28,
            ).pixmap(QtCore.QSize(28, 28))
            if tone == "blue":
                rotated = QtGui.QPixmap(28, 28)
                rotated.fill(QtCore.Qt.GlobalColor.transparent)
                painter = QtGui.QPainter(rotated)
                painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
                painter.translate(14, 14)
                painter.rotate(window._extension_status_spinner_phase)
                painter.drawPixmap(-14, -14, pixmap)
                painter.end()
                pixmap = rotated
            window.browser_extension_icon.setPixmap(pixmap)
            surface, border = _status_badge_surfaces(tone, dark=window._dark_theme)
            title_color = foregrounds.get(tone, foregrounds["neutral"])
            detail_color = (
                title_color if tone in {"red", "amber"} else foregrounds["neutral"]
            )
            link_color = "#7ab4ff" if window._dark_theme else "#175fe6"
            window.extension_status_box.setStyleSheet(
                "QFrame#guidedFetchExtensionStatusBox { "
                f"background-color: {surface}; border: 1px solid {border}; border-radius: 7px; "
                "} QPushButton#browserExtensionStatusAction { "
                f"background: transparent; border: 0; padding: 2px 0; color: {link_color}; "
                "text-align: left; font-weight: 600; } "
                "QPushButton#browserExtensionStatusAction:hover { "
                "background: transparent; text-decoration: underline; } "
                "QPushButton#browserExtensionStatusAction:disabled { "
                "background: transparent; border: 0; } "
                "QWidget#guidedFetchExtensionStatusContent { "
                "background: transparent; border: 0; } "
                "QLabel#browserExtensionStatusIcon, "
                "QLabel#browserExtensionStatus, QLabel#browserExtensionStatusDetail, "
                "QLabel#browserExtensionAccessWarning { "
                "background: transparent; border: 0; } "
                f"QLabel#browserExtensionStatus {{ color: {title_color}; font-weight: 700; }} "
                f"QLabel#browserExtensionStatusDetail {{ color: {detail_color}; }} "
                f"QLabel#browserExtensionAccessWarning {{ color: {foregrounds['amber']}; }}"
            )
            window._extension_status_last_theme = window._dark_theme

        def advance_extension_status_spinner(self):
            window = self._window
            if window._extension_status_tone != "blue":
                window._extension_status_spinner_timer.stop()
                return
            window._extension_status_spinner_phase = (
                window._extension_status_spinner_phase + 45
            ) % 360
            window._apply_extension_status_appearance()

        def refresh_browser_extension_status(self):
            window = self._window
            labels = self._labels
            try:
                status = extension_status(service=window._browser_capture_service)
            except Exception as exc:
                status = {"status": "unknown", "_status_read_error": True}
                window._extension_status_attempt_id += 1
                window._extension_status_waiting = False
                window._extension_status_setup_pending = False
                window._extension_status_failure_key = (
                    "guided_fetch_connection_status_failed_detail"
                )
                window._extension_status_error_text = str(exc)
                window._extension_status_wait_timer.stop()
                window._extension_status_last_status = status
                window._set_extension_status_state(
                    "red", "guided_fetch_connection_error",
                    window._extension_status_failure_key, status,
                )
                return status
            if not isinstance(status, Mapping):
                status = {"status": "unknown"}
            window._extension_status_last_status = status
            if window._extension_status_failure_key == (
                "guided_fetch_connection_status_failed_detail"
            ):
                window._extension_status_failure_key = None
                window._extension_status_error_text = None
            if window._is_current_guided_fetch_link(status):
                self._had_link = True
                self._checks_without_link = 0
                if (
                    window._extension_status_waiting
                    or window._extension_status_setup_pending
                    or window._extension_status_failure_key is not None
                ):
                    window._extension_status_attempt_id += 1
                window._extension_status_waiting = False
                window._extension_status_setup_pending = False
                window._extension_status_failure_key = None
                window._extension_status_error_text = None
                window._extension_status_wait_timer.stop()
                window._set_extension_status_state(
                    "green", "guided_fetch_connection_linked",
                    "guided_fetch_connection_linked_detail", status,
                )
                if window.statusBar().currentMessage() == labels[
                    "guided_fetch_connection_pending"
                ]:
                    window.statusBar().clearMessage()
            elif window._extension_status_failure_key is not None:
                window._extension_status_waiting = False
                window._extension_status_setup_pending = False
                window._extension_status_wait_timer.stop()
                window._set_extension_status_state(
                    "red", "guided_fetch_connection_error",
                    window._extension_status_failure_key, status,
                )
            elif window._extension_status_waiting or window._extension_status_setup_pending:
                detail_key = (
                    "guided_fetch_connection_setup_detail"
                    if window._extension_status_setup_pending
                    else "guided_fetch_connection_pending_detail"
                )
                window._set_extension_status_state(
                    "blue", "guided_fetch_connection_pending", detail_key, status,
                )
            elif (
                status.get("extension_installed") is True
                and status.get("host_registered") is True
                and window._extension_status_tone == "green"
                and self._checks_without_link < _LATE_LINK_CHECKS
            ):
                self._checks_without_link += 1
            elif (
                status.get("extension_installed") is True
                and status.get("host_registered") is True
                and not native_access_issue
            ):
                window._set_extension_status_state(
                    "neutral",
                    "guided_fetch_connection_returns" if self._had_link
                    else "guided_fetch_connection_automatic",
                    "guided_fetch_connection_returns_detail" if self._had_link
                    else "guided_fetch_connection_automatic_detail", status,
                )
            else:
                detail_key = (
                    "guided_fetch_connection_unlinked_detail"
                    if status.get("extension_installed") is True
                    else "guided_fetch_connection_missing_detail"
                )
                window._set_extension_status_state(
                    "amber", "guided_fetch_connection_unlinked", detail_key, status,
                )
            return status

        def set_extension_status_failure(self, detail_key, error=None):
            window = self._window
            labels = self._labels
            window._extension_status_attempt_id += 1
            window._extension_status_waiting = False
            window._extension_status_setup_pending = False
            window._extension_status_failure_key = detail_key
            window._extension_status_error_text = str(error) if error else None
            window._extension_status_wait_timer.stop()
            window._set_extension_status_state(
                "red", "guided_fetch_connection_error", detail_key,
                window._extension_status_last_status,
            )
            window.statusBar().showMessage(
                labels["guided_fetch_connection_error"], 10_000,
            )

        def extension_status_ack_timeout(self):
            window = self._window
            if not window._extension_status_waiting:
                return
            window._set_extension_status_failure(
                "guided_fetch_connection_timeout_detail",
            )

        def begin_extension_status_ack_wait(self):
            window = self._window
            window._extension_status_attempt_id += 1
            window._extension_status_failure_key = None
            window._extension_status_error_text = None
            window._extension_status_setup_pending = False
            window._extension_status_waiting = True
            window._extension_status_wait_timer.start(_EXTENSION_ACK_TIMEOUT_MS)
            window._refresh_browser_extension_status()

        def extension_status_action(self):
            window = self._window
            if (
                window._extension_status_waiting
                or window._extension_status_setup_pending
                or window._browser_install_thread is not None
                or window._proceed_preparing
            ):
                return
            reconnect_requested = window._extension_status_action_mode == "reconnect"
            retrying_status_read = window._extension_status_failure_key == (
                "guided_fetch_connection_status_failed_detail"
            )
            status = window._refresh_browser_extension_status()
            if status.get("_status_read_error") is True:
                return
            if retrying_status_read or (
                reconnect_requested
                and status.get("extension_installed") is not True
            ):
                return
            if window._extension_status_tone == "green":
                return
            window._extension_status_failure_key = None
            window._extension_status_error_text = None
            if status.get("extension_installed") is not True:
                window._extension_status_setup_pending = True
                window._set_extension_status_state(
                    "blue", "guided_fetch_connection_pending",
                    "guided_fetch_connection_setup_detail", status,
                )
                window._install_browser_extension(
                    show_instructions=True,
                    after_install=window._manual_extension_setup_finished,
                )
                return
            window._start_guided_fetch_reconnect()

        def manual_extension_setup_finished(self, result):
            window = self._window
            window._extension_status_setup_pending = False
            if (
                isinstance(result, Mapping)
                and result.get("extension_installed") is True
                and result.get("registered") is not True
            ):
                window._set_extension_status_failure(
                    "guided_fetch_connection_setup_failed_detail",
                )
                return
            window._refresh_browser_extension_status()

        def start_guided_fetch_reconnect(self):
            window = self._window
            if not window._refresh_guided_session_lease():
                window._set_extension_status_failure(
                    "guided_fetch_connection_setup_failed_detail",
                )
                return
            window._extension_status_attempt_id += 1
            attempt_id = window._extension_status_attempt_id
            window._extension_status_failure_key = None
            window._extension_status_error_text = None
            window._extension_status_setup_pending = False
            window._extension_status_waiting = True
            window._extension_status_wait_timer.start(_EXTENSION_ACK_TIMEOUT_MS)
            status = window._refresh_browser_extension_status()
            if status.get("_status_read_error") is True:
                return
            if status.get("host_registered") is True:
                window._open_guided_fetch_extension_panel(attempt_id)
            else:
                window._install_browser_extension(
                    show_instructions=False,
                    repair_only=True,
                    after_install=lambda result: window._finish_guided_fetch_repair(
                        attempt_id, result,
                    ),
                )

        def finish_guided_fetch_repair(self, attempt_id, result):
            window = self._window
            if (
                attempt_id != window._extension_status_attempt_id
                or not window._extension_status_waiting
            ):
                return
            if not isinstance(result, Mapping) or result.get("registered") is not True:
                window._set_extension_status_failure(
                    "guided_fetch_connection_setup_failed_detail",
                )
                return
            status = window._refresh_browser_extension_status()
            if status.get("_status_read_error") is True:
                return
            if status.get("host_registered") is not True:
                window._set_extension_status_failure(
                    "guided_fetch_connection_setup_failed_detail",
                )
                return
            window._open_guided_fetch_extension_panel(attempt_id)

        def open_guided_fetch_extension_panel(self, attempt_id):
            window = self._window
            labels = self._labels
            if (
                attempt_id != window._extension_status_attempt_id
                or not window._extension_status_waiting
            ):
                return
            status = window._refresh_browser_extension_status()
            if status.get("_status_read_error") is True:
                return
            if status.get("host_registered") is not True:
                window._set_extension_status_failure(
                    "guided_fetch_connection_setup_failed_detail",
                )
                return
            try:
                outcome = open_browser_url(None, "chrome")
            except Exception as exc:
                window._set_extension_status_failure(
                    "guided_fetch_connection_open_failed_detail", exc,
                )
                return
            if not isinstance(outcome, Mapping) or outcome.get("opened") is not True:
                window._set_extension_status_failure(
                    "guided_fetch_connection_open_failed_detail",
                    outcome.get("reason") if isinstance(outcome, Mapping) else None,
                )
                return
            window._refresh_browser_extension_status()
            if window._extension_status_waiting:
                window.statusBar().showMessage(
                    labels["guided_fetch_connection_pending"], 0,
                )

        def refresh_guided_session_lease(self):
            window = self._window
            labels = self._labels
            try:
                return window._browser_capture_service.store.refresh_active_guided_session(
                    window._guided_session_id, window._run_dir,
                )
            except (OSError, RuntimeError, ValueError):
                window.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_session_refresh_failed",
                        "Guided fetch could not refresh its browser session.",
                    ),
                    10_000,
                )
                return False

    return ExtensionStatusController
