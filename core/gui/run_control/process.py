"""Run process start, launch and completion for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import codecs
import json
import secrets
from collections.abc import Mapping, Sequence
from functools import lru_cache, partial
from typing import Any

from core.app.suspended_lookups import LOOKUPS_ENV
from core.gui.analysis.activity_text import (
    SnapshotFailure, _local_retry_time, completed_activity_key,
)
from core.gui.analysis.commands import _command_spec
from core.gui.run_control.suspended_lookups import build_suspended_lookups_controller

# A fork child inherits its parent's policy: the CLI refuses policy options
# such as --challenge-mode on these commands.
_FORK_FLAGS = (
    "--fork-frozen-fetch-verify",
    "--fork-completed-verify",
    "--fork-completed-source-correction",
    "--fork-reference-only-fetch",
)


@lru_cache(maxsize=None)
def _runprocesscontroller_class(QtCore):
    class RunProcessController:
        def __init__(self, window, *, command_builder, jury_readiness_callback, jury_startup_callback, latest_loader, run_environment_defaults, stop_session_finalize, text):
            self.window = window
            self.command_builder = command_builder
            self.jury_readiness_callback = jury_readiness_callback
            self.jury_startup_callback = jury_startup_callback
            self.latest_loader = latest_loader
            self.run_environment_defaults = run_environment_defaults
            self.stop_session_finalize = stop_session_finalize
            self.text = text
            self.suspended_lookups = build_suspended_lookups_controller(window, QtCore, text=text)

        def _selected_mode(self) -> str:
            window = self.window
            button = window.mode_group.checkedButton()
            return str(button.property("mode")) if button is not None else "standard"

        def _start_is_blocked(self) -> bool:
            """Something else runs or is about to: a new analysis must not take its place."""
            window = self.window
            return (
                window._process is not None
                or window._console_controller.is_running
                or window._guided_window is not None
                or window._parse_review_host.is_kept
                or window._new_analysis_reset_pending
                or window._jury_startup_request is not None
                or window._jury_readiness_request is not None
            )

        def _start_analysis(self):
            window = self.window
            command_builder = self.command_builder
            jury_startup_callback = self.jury_startup_callback
            text = self.text
            if not window._ensure_library_store_ready(allow_recovered=False):
                return
            if self._start_is_blocked():
                return
            paper = getattr(window, "_paper_path", "")
            references_only = False
            if paper:
                roles = window._selected_llm_roles()
                jury1_configured = bool(roles.get("jury1"))
                jury2_configured = bool(roles.get("jury2"))
                if jury1_configured != jury2_configured:
                    missing_role = "jury2" if jury1_configured else "jury1"
                    choice = window._confirm_one_jury_run(missing_role)
                    if choice == "choose":
                        window._show_jury_models(missing_role)
                        return
                    if choice != "references_only":
                        return
                    references_only = True
                elif not jury1_configured and not jury2_configured:
                    if not window._confirm_no_jury_run():
                        return
                    references_only = True
            summary_selector = str(getattr(window, "_ai_summary_selector", "") or "")
            summary_backend, separator, summary_model = summary_selector.partition(":")
            summary_enabled = window.ai_summary_enabled.isChecked()
            if summary_enabled:
                reason = ""
                if not separator or not summary_backend or not summary_model:
                    reason = "ai_summary_model_required"
                elif summary_selector not in {
                    selector for selector, _label
                    in window._configured_ai_summary_options()
                }:
                    reason = (
                        "ai_summary_model_catalog_loading"
                        if window._summary_model_catalog_is_loading()
                        else "ai_summary_model_unavailable"
                    )
                if reason:
                    message = text.get(reason, text.get(
                        "ai_summary_model_required",
                        "Choose a configured model for the AI summary.",
                    ))
                    self._refuse_start(message)
                    # Neither label above is on screen: ask in a window.
                    choice = window._confirm_summary_model_run(message)
                    if choice == "choose":
                        window._show_ai_summary_chooser()
                        return
                    if choice != "without_summary":
                        return
                    # This run only: the tick and the saved model stay.
                    summary_enabled = False
            # A run may have started behind the questions above.
            if self._start_is_blocked():
                return
            summary_config = {
                "enabled": summary_enabled,
                "backend": summary_backend if separator else None,
                "model": summary_model if separator else None,
                "language": "it" if str(window._language).lower().startswith("it") else "en",
            }
            command, run_dir, environment = _command_spec(
                command_builder(paper, window._selected_mode(), window._selected_jury_level())
            )
            if window.skip_parse_review.isChecked():
                command = [item for item in command if item != "--manual-review"]
            elif "--manual-review" not in command:
                command.append("--manual-review")
            if window._ignore_saved_answers:
                command.append("--ignore-saved-answers")
            selected_preview = (
                {"available": False}
                if references_only else window._selected_llm_preview()
            )
            if (
                not references_only
                and not selected_preview.get("available")
                and any(window._selected_llm_roles().values())
            ):
                if jury_startup_callback is not None:
                    failed = text["jury_startup_failed"]
                    self._refuse_start(failed)
                    window.current_activity.setText(
                        text["current_activity"].format(activity=failed)
                    )
                    roles = window._selected_llm_roles()
                    role = next(
                        (item for item in ("jury1", "jury2") if roles[item]),
                        "jury1",
                    )
                    window._show_provider_check_warning(
                        text["jury_startup_invalid"], open_llm_role=role,
                    )
                else:
                    window.llm_status.setText(text["jury_readiness_failed"])
                    window._show_provider_check_warning(text["jury_readiness_invalid"])
                return
            if selected_preview.get("available"):
                environment = {**(environment or {}), **dict(selected_preview.get("overlay") or {})}
                command = [item for item in command if item != "--references-only"]
            else:
                environment = {
                    **(environment or {}),
                    "CITATION_VERIFIER_VERIFY_BACKENDS": "",
                    "CITATION_VERIFIER_VERIFY_JURY1_ONLY": "",
                    "CITATION_VERIFIER_VERIFY_JURY2_ONLY": "",
                }
                if "--references-only" not in command:
                    command.append("--references-only")
            if run_dir:
                window._summary_launch_config_by_dir[run_dir] = summary_config
            if not paper or not command:
                window.phase_label.setText(text["phase_waiting"])
                return
            if run_dir:
                window._run_dir = run_dir
                window._pending_new_analysis_run_dir = run_dir
                window._display_run_done = False
                window._display_references_only = None
                window._run_environment_by_dir[run_dir] = dict(environment or {})
            window._start_process(command, environment=environment)

        def _refuse_start(self, message: str):
            """Say why nothing starts; how an unreadable run ended is no longer on show."""
            window = self.window
            if window._snapshot_failure is not None:
                window._snapshot_failure = None
                window._set_error_state(False)
                window.phase_label.setToolTip("")
            window.llm_status.setText(message)
            window.phase_label.setText(message)

        def _start_process(
            self,
            command: Sequence[str],
            *,
            environment: Mapping[str, str] | None = None,
            auto_open_report: bool = True,
            readiness_selection: tuple[Mapping[str, Sequence[str]], str] | None = None,
            skip_jury_startup: bool = False,
            skip_jury_readiness: bool = False,
            preserve_run_environment: bool = False,
        ):
            # Returns False when it refuses to start anything (library store
            # not ready, a readiness/start-up request or a process already
            # active), so a caller that prepared a new run folder can undo it.
            window = self.window
            jury_readiness_callback = self.jury_readiness_callback
            jury_startup_callback = self.jury_startup_callback
            run_environment_defaults = self.run_environment_defaults
            text = self.text
            if not window._ensure_library_store_ready(allow_recovered=False):
                window._release_child_database_bootstrap()
                return False
            if run_environment_defaults is not None:
                from core.app.settings.config import gui_dispatch_defaults
                defaults = gui_dispatch_defaults(run_environment_defaults, environment or {})
                environment = {**(environment or {}), **defaults}
            if window._jury_readiness_request is not None or window._jury_startup_request is not None:
                window._release_child_database_bootstrap()
                return False
            pipeline_command = (
                "--input" in command or "--resume" in command
                or any(item in command for item in _FORK_FLAGS)
            )
            resume_is_references_only = (
                "--resume" in command
                and (skip_jury_startup or window._display_references_only is True)
            )
            if window._process is not None or window._console_controller.is_running or window._new_analysis_reset_pending:
                return False
            summary_config = (
                window._summary_launch_config_by_dir.pop(window._run_dir, None)
                if window._run_dir else None
            )
            if isinstance(summary_config, Mapping):
                summary_config = dict(summary_config)
            else:
                summary_config = None
            if (
                jury_startup_callback is not None
                and pipeline_command
                and "--references-only" not in command
                and not resume_is_references_only
                and "--await-source-correction" not in command
            ):
                return window._queue_jury_startup(
                    command,
                    environment=environment,
                    auto_open_report=auto_open_report,
                    readiness_selection=readiness_selection,
                    summary_config=summary_config,
                )
            if (
                skip_jury_readiness
                or jury_readiness_callback is None
                or "--references-only" in command
            ):
                after_readiness_kwargs = {
                    "environment": environment,
                    "auto_open_report": auto_open_report,
                }
                if preserve_run_environment:
                    after_readiness_kwargs["preserve_run_environment"] = True
                after_readiness_kwargs["summary_config"] = summary_config
                return window._after_jury_readiness(
                    command, **after_readiness_kwargs
                )
            if window._process is not None or window._console_controller.is_running or window._new_analysis_reset_pending:
                return False
            frozen_selection = readiness_selection is not None
            roles, level = readiness_selection or (
                window._selected_llm_roles(), window._selected_jury_level()
            )
            selection = (
                {role: list(roles.get(role, ())) for role in ("jury1", "jury2")},
                str(level), window._settings_revision, frozen_selection,
            )
            window._jury_readiness_request = (
                list(command), dict(environment or {}), auto_open_report,
                selection, summary_config,
            )
            checking = text["jury_readiness_checking"]
            window.llm_status.setText(checking)
            window._snapshot_failure = None
            window.phase_label.setToolTip("")
            window.phase_label.setText(checking)
            window.current_activity.setText(
                text["current_activity"].format(activity=checking)
            )
            window._update_run_controls()
            window._queue_load("jury_readiness", lambda delta=dict(environment or {}): jury_readiness_callback(delta))
            if "jury_readiness" not in window._loading_kinds:
                window._complete_jury_readiness(None, "queue_failed")

        def _launch_process(
            self,
            command: Sequence[str],
            *,
            environment: Mapping[str, str] | None = None,
            auto_open_report: bool = True,
            preserve_run_environment: bool = False,
            summary_config: Mapping[str, Any] | None = None,
        ):
            window = self.window
            text = self.text
            if (
                window._library_busy
                or window._process is not None
                or window._console_controller.is_running
                or window._new_analysis_reset_pending
            ):
                window._release_child_database_bootstrap()
                return
            command = window._command_with_manual_policy(command)
            window._pending_new_analysis_run_dir = None
            launch_environment = dict(environment or {})
            launch_environment.pop("CALLIMACHUS_AI_SUMMARY_CONFIG", None)
            if isinstance(summary_config, Mapping) and summary_config.get("enabled"):
                launch_environment["CALLIMACHUS_AI_SUMMARY_CONFIG"] = json.dumps(
                    dict(summary_config), ensure_ascii=False, sort_keys=True,
                    separators=(",", ":"),
                )
            if window._run_dir and not preserve_run_environment:
                window._run_environment_by_dir[window._run_dir] = dict(launch_environment)
            window._console_controller.begin_capture()
            window._summary_unavailable_reason = None
            window._summary_unavailable_run_dir = None
            window._cancel_stop_escalation()
            window._forced_stop_process = None
            window._cooldown_until = None
            window._provider_rate_limit_retry = None
            window._manuscript_refusal = None
            window._rejected_search_keys = {}
            window.cooldown_status.hide()
            window._process = QtCore.QProcess(window)
            window._analysis_stdout_decoder = codecs.getincrementaldecoder("utf-8")(
                errors="replace"
            )
            window._analysis_stderr_decoder = codecs.getincrementaldecoder("utf-8")(
                errors="replace"
            )
            window._auto_open_report_on_finish = auto_open_report
            window._process.readyReadStandardOutput.connect(
                lambda: window._read_output(stream="stdout")
            )
            window._process.readyReadStandardError.connect(
                lambda: window._read_output(stream="stderr")
            )
            window._process.finished.connect(window._on_process_finished)
            window._process.errorOccurred.connect(window._on_process_error)
            process_environment = QtCore.QProcessEnvironment.systemEnvironment()
            for name in window._settings_environment_names:
                process_environment.remove(name)
            process_environment.remove("CALLIMACHUS_AI_SUMMARY_CONFIG")
            process_environment.remove(LOOKUPS_ENV)
            for name, value in launch_environment.items():
                process_environment.insert(str(name), str(value))
            lookups = self.suspended_lookups.launch_mode(window._run_dir)
            if lookups is not None:
                process_environment.insert(LOOKUPS_ENV, lookups)
            from core.fetch.transport.network_consent import CONTROL_ENV
            from ..network_permissions import PermissionController
            pending_correction = window._source_correction_pending
            consent_key = (pending_correction.get("key") if pending_correction else None) or secrets.token_hex(32)
            window._source_correction_control_key = consent_key
            active_process = window._process
            def send_network_decision(line):
                if (
                    window._process is active_process and not window._stopping
                    and active_process.state() != QtCore.QProcess.ProcessState.NotRunning
                ):
                    active_process.write((line + "\n").encode("utf-8"))
            window._network_consent_controller = PermissionController(
                consent_key, window._get_network_permissions_store(),
                window._ask_network_permission, send_network_decision,
                on_error=window._network_permission_error,
                on_control=window._source_correction_acknowledged,
            )
            process_environment.insert(CONTROL_ENV, consent_key)
            process_environment.insert("CALLIMACHUS_DESKTOP_CONTROL", "1")
            process_environment.insert("PYTHONIOENCODING", "utf-8:replace")
            window._process.setProcessEnvironment(process_environment)
            window._stopping = False
            window._last_phase_progress = None
            window._snapshot_failure = None
            window._set_error_state(False)
            window.phase_label.setToolTip("")
            window.current_activity.setText(
                text["current_activity"].format(activity=text["running"])
            )
            window.phase_progress.setRange(0, 0)
            window.phase_progress_percent.setText("—")
            window._update_run_controls()
            window.phase_label.setText(text["running"])
            window._poll_timer.start()
            window._refresh_llm_status()
            if pending_correction is not None:
                active_process.started.connect(lambda: window._send_source_correction(active_process))
            window._process.start(command[0], list(command[1:]))

        def _command_with_manual_policy(self, command: Sequence[str]) -> list[str]:
            window = self.window
            configured = list(command)
            if not window.skip_manual_checks.isChecked() or "--proceed" not in configured:
                return configured
            if any(flag in configured for flag in _FORK_FLAGS):
                return configured
            if "--challenge-mode" in configured:
                index = configured.index("--challenge-mode")
                if index + 1 < len(configured):
                    configured[index + 1] = "off"
            else:
                configured.extend(("--challenge-mode", "off"))
            return configured

        def _on_process_error(self, error):
            window = self.window
            text = self.text
            if window._process is None:
                return
            partial_report_run_dir = (
                window._partial_report_run_dir
                if error == QtCore.QProcess.ProcessError.FailedToStart
                else None
            )
            process_error = window._process.errorString()
            message = f"{text['process_error']}: {window._process.errorString()}"
            window.phase_label.setText(message)
            window._show_phase_activity()
            window._console_controller.append_output(f"{message}\n")
            if error == QtCore.QProcess.ProcessError.FailedToStart:
                if window._source_correction_dialog is not None and window._source_correction_pending is not None:
                    window._source_correction_dialog.delivery_failed(message)
                window._set_error_state(True)
                window._cancel_stop_escalation()
                window._forced_stop_process = None
                window._process = None
                window._stopping = False
                window._poll_timer.stop()
                window._refresh_llm_status()
                window._update_run_controls()
                if window._new_analysis_reset_pending:
                    window._clear_analysis()
                elif window._release_child_database_bootstrap(refresh=False):
                    if window._source_query_active():
                        window._request_source_query()
                    else:
                        window._request_source_page()
                    window._request_snapshot(force=True)
                if window._leave_uncreated_verify_fork():
                    window._set_error_state(True)
                    window.phase_label.setText(message)
                    window._show_phase_activity()
                    window.statusBar().showMessage(message, 30000)
                elif window._run_dir and window._snapshot_loaded_run != window._run_dir:
                    self._remember_unread_outcome()
                if partial_report_run_dir is not None:
                    window._partial_report_run_dir = None
                    window._show_partial_report_error(process_error)

        def _on_process_finished(self, exit_code: int, _exit_status):
            window = self.window
            latest_loader = self.latest_loader
            stop_session_finalize = self.stop_session_finalize
            text = self.text
            process = window._process
            if process is not None:
                window._read_output(final=True)
            if window._source_correction_dialog is not None and window._source_correction_pending is not None:
                window._source_correction_dialog.delivery_failed(text["split_source_delivery_failed"])
            auto_open_report = window._auto_open_report_on_finish
            window._auto_open_report_on_finish = True
            forced_stop = (
                process is not None and window._forced_stop_process is process
            )
            stopped_identity = window._stopped_session_identity
            window._stopped_session_identity = None
            if (
                stopped_identity is not None and stopped_identity[0] is process
                and process.state() == QtCore.QProcess.ProcessState.NotRunning
                and stop_session_finalize is not None
            ):
                try:
                    stop_session_finalize(stopped_identity[1], stopped_identity[2])
                except Exception as exc:
                    # Leave the durable active guard in place on any failure.
                    window._console_controller.append_output(
                        f"[Stop] Could not reconcile the exited session ({type(exc).__name__}).\n"
                    )
            window._cancel_stop_escalation()
            window._forced_stop_process = None
            window._process = None
            child_bootstrap_finished = window._release_child_database_bootstrap(
                refresh=False
            )
            # A child refused before it was created has no run to show or to resume.
            if exit_code in (0, 10):
                window._verify_fork_parent = None
            elif window._leave_uncreated_verify_fork() and exit_code == 2:
                exit_code = 1
            window._cooldown_until = None
            window.cooldown_status.hide()
            window._poll_timer.stop()
            window._stopping = False
            window._refresh_llm_status()
            if window._partial_report_run_dir is not None:
                window._update_run_controls()
                window._finish_guided_fetch_partial_report(
                    exit_code, _exit_status, forced_stop
                )
            if window._new_analysis_reset_pending:
                window._clear_analysis()
                return
            # Without a run there is nothing to load, and no load to wait for.
            if window._background_loading and window._run_dir:
                window._pending_finish = (exit_code, _exit_status, forced_stop, auto_open_report)
                window.phase_label.setText(text["loading_run"])
                window._invalidate_load("snapshot")
                window._snapshot_loading_run = None
                if child_bootstrap_finished:
                    if window._source_query_active():
                        window._request_source_query()
                    else:
                        window._request_source_page()
                window._request_snapshot(force=True)
                window._invalidate_load("latest")
                window._latest_loaded = False
                window._queue_load("latest", latest_loader)
                return
            snapshot = window._refresh_snapshot()
            window._refresh_static_tabs()
            window._finish_process_after_snapshot(
                snapshot, exit_code, _exit_status, forced_stop, auto_open_report
            )

        def _remember_unread_outcome(self):
            """Keep how the process ended on show while its run cannot be read."""
            window = self.window
            if window._background_loading and window._run_dir:
                window._snapshot_failure = SnapshotFailure(
                    window._run_dir, outcome=(
                        window.phase_label.text(), window.phase_label.toolTip(),
                        bool(window.phase_label.property("error")),
                        bool(window.phase_label.property("warning")),
                    ),
                )

        def _finish_process_after_snapshot(
            self, snapshot, exit_code: int, _exit_status, forced_stop: bool,
            auto_open_report: bool,
        ):
            window = self.window
            text = self.text
            if window._new_analysis_reset_pending:
                window._clear_analysis()
                return
            window.phase_label.setToolTip("")
            window._set_error_state(False)
            if forced_stop:
                window._set_error_state(False, warning=True)
                window.phase_label.setText(text["process_stopped_unclean"])
            elif _exit_status == QtCore.QProcess.ExitStatus.CrashExit:
                window._set_error_state(True)
                window.phase_label.setText(text["process_crashed"])
                window.phase_label.setToolTip(
                    text["process_exit_detail"].format(exit_code=exit_code)
                )
            elif exit_code == 10:
                if snapshot is None:
                    window._set_error_state(True)
                    window.phase_label.setText(text["snapshot_unavailable"])
                    window._show_phase_activity()
                    window._update_run_controls()
                    return
                if window._parse_review_available:
                    window._open_parse_review(window._run_dir)
                elif snapshot.get("phase") == "resolve":
                    # Later: the question must not hold up the end of this process.
                    QtCore.QTimer.singleShot(
                        0, window, partial(self.suspended_lookups.offer, window._run_dir),
                    )
                elif window.skip_manual_checks.isChecked():
                    if window._skip_pending_manual_tasks(window._run_dir):
                        window._resume_after_manual_skip(window._run_dir)
                elif window._guided_fetch_available:
                    window._open_guided_fetch(window._run_dir)
                elif snapshot.get("identity_review_only") is True:
                    window._resume_after_manual_skip(window._run_dir)
            elif exit_code == 130:
                window.phase_label.setText(text["process_interrupted"])
            elif exit_code == 22:
                # Orderly provider rate-limit stop: a warning, not a failure.
                window._set_error_state(False, warning=True)
                retry = _local_retry_time(window._provider_rate_limit_retry)
                window.phase_label.setText(
                    text["provider_rate_limited_until"].format(time=retry)
                    if retry else text["provider_rate_limited"]
                )
                window.statusBar().showMessage(window.phase_label.text(), 30000)
            elif exit_code != 0:
                window._set_error_state(True)
                message_key = {
                    1: "process_failed_startup",
                    2: "process_failed_pipeline",
                    3: "process_run_locked",
                    4: "process_run_taken_over",
                    20: "process_gate_failed",
                    21: "process_report_untrusted",
                }.get(exit_code, "process_failed")
                window.phase_label.setText(
                    (exit_code == 2 and window._manuscript_refusal)
                    or text[message_key].format(exit_code=exit_code)
                )
                window.phase_label.setToolTip(
                    text["process_exit_detail"].format(exit_code=exit_code)
                )
            elif snapshot is None:
                window._set_error_state(True)
                window.phase_label.setText(text["process_done_unreadable"])
                if window._snapshot_failure is not None:
                    window.phase_label.setToolTip(window._snapshot_failure.reason)
            elif snapshot.get("phase") == "done":
                window.current_activity.setText(
                    text["current_activity"].format(
                        activity=text[completed_activity_key(snapshot)]
                    )
                )
                report_path = window._current_report_path()
                if auto_open_report and report_path:
                    window._open_report_path(str(window._run_dir or ""), report_path)
            if forced_stop or _exit_status == QtCore.QProcess.ExitStatus.CrashExit or exit_code not in {0, 10} or (
                exit_code == 0 and snapshot is None
            ):
                window._show_phase_activity()
            if snapshot is None and (
                forced_stop or exit_code != 0
                or _exit_status == QtCore.QProcess.ExitStatus.CrashExit
            ):
                self._remember_unread_outcome()
            window._update_run_controls()
            if exit_code == 3 and not forced_stop:
                # Later: the question must not hold up the end of this process.
                QtCore.QTimer.singleShot(
                    0, window, partial(
                        window._run_takeover_controller.offer_after_refusal, window._run_dir,
                    ),
                )

        def _console_process_state_changed(self):
            window = self.window
            window._update_run_controls()
            window._update_history_actions()

    return RunProcessController


def build_run_process_controller(window, QtCore, **dependencies):
    return _runprocesscontroller_class(QtCore)(window, **dependencies)
