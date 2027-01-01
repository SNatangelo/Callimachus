# core/gui/desktop.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional Callimachus desktop shell.

This module deliberately has no Qt import at module scope.  The desktop starts
the existing CLI driver in a child process and reads only injected projections;
it never changes run, cache, or environment state itself.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
import codecs
import hashlib
import json
from html import escape
import math
import os
import posixpath
import re
import secrets
import shlex
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.app.desktop import cache_row_matches_query
from core.app.runtime_paths import (
    application_argv,
    is_frozen,
    resource_root,
    settings_template_file,
    user_data_root,
)
from core.gui.ai_summary.generation import build_ai_summary_generation_controller
from core.gui.ai_summary.notice import build_ai_summary_notice_controller
from core.gui.analysis.activity_text import (
    SnapshotFailure,
    _ai_summary_unavailable_reason,
    _cooldown_activity, _cooldown_seconds,
    _is_activity_separator,
    _local_retry_time,
    _provider_rate_limit_stop,
    _rate_limit_excluded_model, _announce_credential_rejected, _announce_rejected_search_keys,
    _safe_activity_text,
    _two_numbered_lists_stop, _web_search_key_stop, _pandoc_keys_stop,
)
from core.gui.analysis.commands import _command_spec
from core.gui.background_load.completion import build_background_completion_controller
from core.gui.background_load.requests import build_background_requests_controller
from core.gui.docs_panel.panel import build_docs_panel_controller
from core.gui.guided_host.open import build_guided_open_controller
from core.gui.guided_host.partial_report import build_guided_partial_report_controller
from core.gui.history.actions import build_history_actions_controller
from core.gui.history.fork import build_history_fork_controller
from core.gui.history.page import (
    build_history_page_controller,
    history_row_is_exportable,
    history_row_is_resumable,
    history_row_is_selectable,
    history_row_is_verify_forkable,
)
from core.gui.jury_panel.checks import build_jury_checks_controller
from core.gui.jury_panel.picker import build_jury_picker_controller
from core.gui.jury_panel.roles import build_jury_roles_controller
from core.gui.jury_panel.startup import build_jury_startup_controller
from core.gui.library.operations import build_library_operations_controller
from core.gui.library.page import (
    build_library_page_controller,
    cache_row_key,
)
from core.gui.library.pending import build_library_pending_controller
from core.gui.presentation.stylesheet import _LOCALE_DIR, _documentation_css, _stylesheet
from core.gui.report_export.export import build_report_export_controller
from core.gui.report_export.open import build_report_open_controller
from core.gui.reviews.parse_host import ParseReviewHost
from core.gui.run_control.process import build_run_process_controller
from core.gui.run_control.progress import build_run_progress_controller
from core.gui.run_control.resume import build_run_resume_controller
from core.gui.run_control.takeover import build_run_takeover_controller
from core.gui.settings.preferences import (
    _LLM_ROLE_PREFERENCE_KEY,
    _is_secret_setting_name,
    _load_language_preference,
    _masked_setting,
    _save_language_preference,
    install_qt_translations,
    read_llm_role_preferences,
)
from core.gui.shell.chrome import _MAC_NATIVE_LEADING_RESERVE
from core.gui.settings_page.editors import build_settings_editors_controller
from core.gui.settings_page.page import build_settings_page_controller
from core.gui.settings_page.preferences import build_settings_preferences_controller
from core.gui.settings_page.providers import build_settings_providers_controller
from core.gui.settings_page.search import build_settings_search_controller
from core.gui.sources.claims import build_sources_claims_controller
from core.gui.sources.details import build_sources_details_controller
from core.gui.sources.loading import build_sources_loading_controller
from core.gui.sources.outcomes import (
    OUTCOME_ICONS,
    OUTCOME_SEVERITY,
    outcome_color,
    worst_outcome,
)
from core.gui.sources.page import build_sources_page_controller
from core.gui.sources.summary_html import (
    _fetch_text_state,
    _jury1_diagnostics_html,
    _registered_doi_url,
    _source_summary_html,
    _source_summary_title,
)
from core.gui.sources.table import (
    build_sources_table_controller,
    source_resolve_state,
)
from core.gui.window_shell.chrome import build_shell_chrome_controller
from core.gui.window_shell.theme import build_shell_theme_controller
from core.gui.window_shell.resize_scrollbars import install_resize_scrollbar_suppressor


_STOP_ESCALATION_GRACE_MS = 10_000
# Stop during the AI summary still writes the report without it; a large one takes a while.
_REPORT_STOP_ESCALATION_GRACE_MS = 120_000
_SOURCE_SERVICE_CHECK_TIMEOUT_MS = 15_000
_JURY1_CHOOSER_FIRST_SESSION_COMPLETE_KEY = "jury1_chooser_first_session_complete"
_LOCAL_CLI_ROUTES = frozenset({
    "codex_cli", "claude_cli", "gemini_cli", "antigravity_cli", "opencode_cli",
})
_LOCAL_CLI_LOOKUP_ENV = (
    "PATH", "PATHEXT", "HOME", "USERPROFILE", "NVM_BIN", "NVM_DIR",
    "XDG_CONFIG_HOME", "NPM_CONFIG_PREFIX", "npm_config_prefix",
    "APPDATA", "LOCALAPPDATA", "PROGRAMFILES",
)


def _local_cli_route(value: Any) -> str:
    route = str(value or "").strip().casefold()
    route = {
        "codex-cli": "codex_cli",
        "claude-code": "claude_cli",
        "antigravity": "antigravity_cli",
    }.get(route, route)
    return route if route in _LOCAL_CLI_ROUTES else ""


def _local_cli_environment() -> dict[str, str]:
    values = os.environ
    result = {}
    for name in _LOCAL_CLI_LOOKUP_ENV:
        value = values.get(name)
        if value is not None:
            result[name] = str(value)
    return result


def load_translations(language: str = "en") -> dict[str, str]:
    """Load a complete external catalogue, falling back to English."""
    candidate = _LOCALE_DIR / f"{language}.json"
    fallback = _LOCALE_DIR / "en.json"
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = json.loads(fallback.read_text(encoding="utf-8"))
    return {str(key): str(value) for key, value in data.items()}


def _document_file_filter(label: str) -> str:
    from core.parse.extract import supported_extensions

    return f"{label} ({' '.join('*' + suffix for suffix in supported_extensions())})"


def _commands_displayed_prefix() -> str:
    if is_frozen():
        return Path(sys.executable).name
    return "py run.py" if sys.platform == "win32" else "python3 run.py"


def _parse_commands_arguments(
    value: str, *, displayed_prefix: str
) -> tuple[list[str] | None, str | None]:
    """Parse CLI arguments and remove at most one optional application prefix."""
    try:
        if sys.platform == "win32":
            lexer = shlex.shlex(value, posix=True)
            lexer.whitespace_split = True
            lexer.commenters = ""
            lexer.escape = ""
            tokens = list(lexer)
        else:
            tokens = shlex.split(value, posix=True)
    except ValueError:
        return None, "commands_status_invalid_arguments"

    prefixes = [("py", "run.py"), ("python", "run.py"), ("python3", "run.py")]
    folded_display = displayed_prefix.strip().casefold()
    if folded_display in {"py run.py", "python run.py", "python3 run.py"}:
        display_tokens = tuple(folded_display.split())
    else:
        # A frozen executable name is one argv token even when it contains spaces.
        display_tokens = (displayed_prefix,)
    if display_tokens:
        prefixes.append(display_tokens)

    for prefix in prefixes:
        if len(tokens) >= len(prefix) and tuple(
            token.casefold() for token in tokens[:len(prefix)]
        ) == tuple(token.casefold() for token in prefix):
            tokens = tokens[len(prefix):]
            break

    if not tokens:
        return None, "commands_status_invalid_empty"
    if tokens[0].casefold() == "app":
        return None, "commands_status_invalid_app"
    return tokens, None


def _open_local_path(path: str, QtCore, QtGui, *, platform_name: str | None = None) -> bool:
    """Open a local report even when Windows has no default HTML association."""
    target = Path(path)
    if not target.exists():
        return False
    if (platform_name or sys.platform) == "win32":
        from core.infra.platforms.local_files import windows as windows_local_files

        return windows_local_files.open_path(target)
    return bool(QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(target))))


def create_desktop_window(
    *,
    language: str | None = None,
    command_builder: Callable[[str, str, str], Sequence[str] | Mapping[str, Any]] | None = None,
    resume_command_builder: Callable[[str], Sequence[str] | Mapping[str, Any]] | None = None,
    snapshot_loader: Callable[[str], Mapping[str, Any]] | None = None,
    overview_loader: Callable[[str], Mapping[str, Any]] | None = None,
    source_page_loader: Callable[[str, int, int], Mapping[str, Any]] | None = None,
    latest_loader: Callable[[], Mapping[str, Any] | None] | None = None,
    latest_resume_loader: Callable[[], Mapping[str, Any] | None] | None = None,
    source_detail_loader: Callable[[str, str], Mapping[str, Any]] | None = None,
    source_correction_target_loader: Callable[[str, str], Mapping[str, Any]] | None = None,
    source_correction_command_builder: Callable[[str, bool], Mapping[str, Any]] | None = None,
    source_correction_receipt_loader: Callable[[str, str, Mapping[str, Any]], Mapping[str, Any] | None] | None = None,
    claim_results_loader: Callable[[str], Mapping[str, Any]] | None = None,
    history_loader: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    history_brief_loader: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    history_page_loader: Callable[[int, int], Mapping[str, Any]] | None = None,
    history_detail_loader: Callable[[str], Mapping[str, Any]] | None = None,
    cache_loader: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    cache_page_loader: Callable[..., Mapping[str, Any]] | None = None,
    settings_loader: Callable[[], Mapping[str, Any]] | None = None,
    settings_saver: Callable[[Mapping[str, str]], None] | None = None,
    credential_recovery_state_loader: Callable[[], Mapping[str, Any]] | None = None,
    credential_recovery_callback: Callable[[], Mapping[str, Any]] | None = None,
    run_environment_defaults: Mapping[str, str] | None = None,
    source_contact_loader: Callable[[], Mapping[str, Any]] | None = None,
    source_service_check_callback: Callable[[str, Mapping[str, str]], Mapping[str, Any]] | None = None,
    settings_transfer_callback: Callable[[str, Mapping[str, Any]], Mapping[str, Any]] | None = None,
    signing_key_generator: Callable[..., Mapping[str, Any]] | None = None,
    verify_preview_loader: Callable[[str], Mapping[str, Any]] | None = None,
    verify_candidates_loader: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    verify_selection_preview_loader: Callable[[Mapping[str, list[str]], str], Mapping[str, Any]] | None = None,
    llm_preflight_loader: Callable[[], Mapping[str, Any]] | None = None,
    jury_startup_callback: Callable[[Mapping[str, str]], Mapping[str, Any]] | None = None,
    provider_check_callback: Callable[[str, Mapping[str, str]], Mapping[str, Any]] | None = None,
    cli_setup_factory: Callable[[str, str, dict[str, str]], Any] | None = None,
    verify_catalog_preview_loader: Callable[[Mapping[str, Mapping[str, Any]], Mapping[str, list[str]], str], Mapping[str, Any]] | None = None,
    jury_readiness_callback: Callable[[Mapping[str, str]], Mapping[str, Any]] | None = None,
    preference_loader: Callable[[], str | None] | None = None,
    preference_saver: Callable[[str], None] | None = None,
    docs_loader: Callable[[], Mapping[str, str] | str] | None = None,
    resume_callback: Callable[[Mapping[str, Any]], Any] | None = None,
    report_callback: Callable[[Mapping[str, Any]], Any] | None = None,
    export_report_callback: Callable[..., Any] | None = None,
    skip_manual_callback: Callable[[str], int] | None = None,
    ocr_pending_count_loader: Callable[[str], int] | None = None,
    verify_fork_options_loader: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
    verify_fork_command_builder: Callable[[Mapping[str, Any], Mapping[str, Sequence[str]], Mapping[str, Mapping[str, Any]]], Any] | None = None,
    verify_fork_selector: Callable[[Sequence[Mapping[str, Any]]], Mapping[str, Sequence[str]] | None] | None = None,
    delete_cache_callback: Callable[[Sequence[Mapping[str, Any]]], Any] | None = None,
    clear_cache_callback: Callable[[], Any] | None = None,
    clear_temporary_copies_callback: Callable[[], int] | None = None,
    library_import_callback: Callable[[list[str], Callable[[dict[str, Any]], None]], list[dict[str, Any]]] | None = None,
    library_save_callback: Callable[[list[dict[str, Any]], Callable[[dict[str, Any]], None]], list[dict[str, Any]]] | None = None,
    library_pending_loader: Callable[[], list[dict[str, Any]]] | None = None,
    library_identity_callback: Callable[[dict[str, Any], str, str], dict[str, Any]] | None = None,
    library_transfer_callback: Callable[..., Mapping[str, Any]] | None = None,
    library_store_recovery_callback: Callable[..., Any] | None = None,
    delete_history_callback: Callable[[Sequence[Mapping[str, Any]]], Any] | None = None,
    stop_session_capture: Callable[[str, int], Any] | None = None,
    stop_session_finalize: Callable[[str, Any], bool] | None = None,
    run_driver_loader: Callable[[str], Mapping[str, Any]] | None = None,
    run_driver_closer: Callable[[str, Any], bool] | None = None,
    open_path_callback: Callable[[str], Any] | None = None,
    guided_controller_factory: Callable[[str], Any] | None = None,
    guided_window_factory: Callable[..., Any] | None = None,
    parse_review_controller_factory: Callable[[str], Any] | None = None,
    parse_review_window_factory: Callable[..., Any] | None = None,
    poll_interval_ms: int = 700,
    background_loading: bool = False,
):
    """Create, but do not show, the main desktop window.

    All stateful operations are injected at the boundary.  The default shell is
    useful in CI and documentation builds; the application entry point supplies
    the CLI command and read-only repository projections.
    """
    QtCore, QtGui, QtWidgets = _load_qt()
    from core.gui.shell.chrome import configure_style
    from .console.controller import create_console_controller
    from .console.page import build_console_page
    from .sources.paging import SourcePagingState, create_source_paging_controller
    configure_style(QtWidgets)
    from .reviews.library import create_library_review_dialog, library_reason_text
    open_path_callback = open_path_callback or (
        lambda path: _open_local_path(path, QtCore, QtGui)
    )
    preference_loader = preference_loader or _load_language_preference
    preference_saver = preference_saver or _save_language_preference
    language = language or preference_loader() or "en"
    text = load_translations(language)
    install_qt_translations(language)
    command_builder = command_builder or (lambda _paper, _mode, _level: ())
    resume_command_builder = resume_command_builder or (lambda _run: ())
    snapshot_loader = snapshot_loader or (lambda _run: {})
    overview_loader = overview_loader or snapshot_loader
    latest_loader = latest_loader or (lambda: None)
    claim_results_loader = claim_results_loader or (lambda _run: {"claims": []})
    history_loader = history_loader or (lambda: ())
    cache_loader = cache_loader or (lambda: ())
    settings_loader = settings_loader or (lambda: {})
    settings_saver = settings_saver or (lambda _updates: None)
    signing_key_generator = signing_key_generator or (lambda: {"created": False})
    delete_history_callback = delete_history_callback or (lambda _rows: None)
    verify_preview_loader = verify_preview_loader or (lambda _level: {})
    verify_candidates_loader = verify_candidates_loader or (lambda: ())
    verify_selection_preview_enabled = (
        verify_selection_preview_loader is not None
        or verify_catalog_preview_loader is not None
    )
    verify_selection_preview_loader = verify_selection_preview_loader or (lambda _roles, _level: {})
    verify_fork_options_loader = verify_fork_options_loader or (lambda: ())
    docs_loader = docs_loader or (lambda: {"README.md": text["no_documentation"]})

    class LoadSignals(QtCore.QObject):
        completed = QtCore.Signal(str, int, object, object)

    class LibrarySignals(QtCore.QObject):
        completed = QtCore.Signal(str, object, object)
        progress = QtCore.Signal(str, object)

    class ReportExportProgressDialog(QtWidgets.QDialog):
        def __init__(self, parent, cancel_callback):
            super().__init__(parent)
            self._cancel_callback = cancel_callback

        def reject(self):
            self._cancel_callback()

        def closeEvent(self, event):
            event.ignore()
            self._cancel_callback()

    class DesktopWindow(QtWidgets.QMainWindow):

        def __init__(self):
            super().__init__()
            self._history_page_controller = build_history_page_controller(
                self,
                QtCore,
                QtWidgets,
                export_report_callback=export_report_callback,
                history_detail_loader=history_detail_loader,
                history_page_loader=history_page_loader,
                text=text,
            )
            self._history_actions_controller = build_history_actions_controller(
                self,
                QtCore,
                QtWidgets,
                delete_history_callback=delete_history_callback,
                history_detail_loader=history_detail_loader,
                history_loader=history_loader,
                history_page_loader=history_page_loader,
                report_callback=report_callback,
                text=text,
            )
            self._history_fork_controller = build_history_fork_controller(
                self,
                QtCore,
                QtWidgets,
                history_loader=history_loader,
                text=text,
                verify_fork_command_builder=verify_fork_command_builder,
                verify_fork_options_loader=verify_fork_options_loader,
                verify_fork_selector=verify_fork_selector,
                verify_selection_preview_enabled=verify_selection_preview_enabled,
            )
            self._library_page_controller = build_library_page_controller(
                self,
                QtCore,
                QtWidgets,
                cache_page_loader=cache_page_loader,
                text=text,
            )
            self._library_pending_controller = build_library_pending_controller(
                self,
                QtCore,
                QtWidgets,
                cache_loader=cache_loader,
                create_library_review_dialog=create_library_review_dialog,
                library_identity_callback=library_identity_callback,
                library_import_callback=library_import_callback,
                library_pending_loader=library_pending_loader,
                library_reason_text=library_reason_text,
                library_save_callback=library_save_callback,
                library_transfer_callback=library_transfer_callback,
                open_path_callback=open_path_callback,
                text=text,
            )
            self._library_operations_controller = build_library_operations_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                _document_file_filter=_document_file_filter,
                clear_cache_callback=clear_cache_callback,
                delete_cache_callback=delete_cache_callback,
                library_import_callback=library_import_callback,
                library_store_recovery_callback=library_store_recovery_callback,
                library_transfer_callback=library_transfer_callback,
                text=text,
            )
            self._sources_loading_controller = build_sources_loading_controller(
                self,
                QtCore,
                claim_results_loader=claim_results_loader,
                text=text,
            )
            self._sources_claims_controller = build_sources_claims_controller(
                self,
                QtCore,
                QtWidgets,
                text=text,
            )
            self._sources_table_controller = build_sources_table_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                source_detail_loader=source_detail_loader,
                text=text,
            )
            self._sources_details_controller = build_sources_details_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                source_correction_command_builder=source_correction_command_builder,
                source_correction_receipt_loader=source_correction_receipt_loader,
                source_correction_target_loader=source_correction_target_loader,
                source_detail_loader=source_detail_loader,
                text=text,
            )
            self._settings_page_controller = build_settings_page_controller(
                self, QtCore, QtWidgets, QtGui=QtGui,
                clear_temporary_copies_callback=clear_temporary_copies_callback,
                provider_check_callback=provider_check_callback,
                text=text,
            )
            self._settings_search_controller = build_settings_search_controller(
                self,
                QtCore,
                QtWidgets,
                text=text,
            )
            self._settings_editors_controller = build_settings_editors_controller(
                self,
                QtCore,
                QtWidgets,
                text=text,
            )
            self._settings_providers_controller = build_settings_providers_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                credential_recovery_callback=credential_recovery_callback,
                credential_recovery_state_loader=credential_recovery_state_loader,
                provider_check_callback=provider_check_callback,
                signing_key_generator=signing_key_generator,
                source_service_check_callback=source_service_check_callback,
                text=text,
            )
            self._settings_preferences_controller = build_settings_preferences_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                preference_saver=preference_saver,
                settings_loader=settings_loader,
                settings_saver=settings_saver,
                settings_transfer_callback=settings_transfer_callback,
                text=text,
            )
            self._jury_startup_controller = build_jury_startup_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                jury_startup_callback=jury_startup_callback,
                llm_preflight_loader=llm_preflight_loader,
                text=text,
            )
            self._jury_checks_controller = build_jury_checks_controller(
                self,
                QtCore,
                QtWidgets,
                provider_check_callback=provider_check_callback,
                settings_saver=settings_saver,
                text=text,
            )
            self._jury_picker_controller = build_jury_picker_controller(
                self,
                QtCore,
                QtWidgets,
                llm_preflight_loader=llm_preflight_loader,
                provider_check_callback=provider_check_callback,
                settings_loader=settings_loader,
                text=text,
            )
            self._jury_roles_controller = build_jury_roles_controller(
                self,
                QtCore,
                QtWidgets,
                settings_saver=settings_saver,
                text=text,
                verify_candidates_loader=verify_candidates_loader,
                verify_catalog_preview_loader=verify_catalog_preview_loader,
                verify_selection_preview_loader=verify_selection_preview_loader,
            )
            self._run_process_controller = build_run_process_controller(
                self,
                QtCore,
                command_builder=command_builder,
                jury_readiness_callback=jury_readiness_callback,
                jury_startup_callback=jury_startup_callback,
                latest_loader=latest_loader,
                run_environment_defaults=run_environment_defaults,
                stop_session_finalize=stop_session_finalize,
                text=text,
            )
            self._run_resume_controller = build_run_resume_controller(
                self,
                QtCore,
                QtWidgets,
                history_loader=history_loader,
                latest_resume_loader=latest_resume_loader,
                ocr_pending_count_loader=ocr_pending_count_loader,
                resume_callback=resume_callback,
                resume_command_builder=resume_command_builder,
                skip_manual_callback=skip_manual_callback,
                stop_session_capture=stop_session_capture,
                text=text,
            )
            self._run_takeover_controller = build_run_takeover_controller(
                self,
                QtCore,
                QtWidgets,
                driver_loader=run_driver_loader,
                driver_closer=run_driver_closer,
                history_detail_loader=history_detail_loader,
                text=text,
            )
            self._run_progress_controller = build_run_progress_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                snapshot_loader=snapshot_loader,
                text=text,
            )
            self._shell_chrome_controller = build_shell_chrome_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                credential_recovery_callback=credential_recovery_callback,
                credential_recovery_state_loader=credential_recovery_state_loader,
                settings_loader=settings_loader,
                text=text,
            )
            self._shell_theme_controller = build_shell_theme_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                cache_loader=cache_loader,
                docs_loader=docs_loader,
                history_loader=history_loader,
                settings_loader=settings_loader,
                text=text,
            )
            self._resize_scrollbar_suppressor = install_resize_scrollbar_suppressor(
                self, QtCore, QtWidgets,
            )
            self._background_requests_controller = build_background_requests_controller(
                self,
                QtCore,
                QtWidgets,
                cache_loader=cache_loader,
                cache_page_loader=cache_page_loader,
                docs_loader=docs_loader,
                history_brief_loader=history_brief_loader,
                history_detail_loader=history_detail_loader,
                history_loader=history_loader,
                history_page_loader=history_page_loader,
                latest_loader=latest_loader,
                overview_loader=overview_loader,
                settings_loader=settings_loader,
                snapshot_loader=snapshot_loader,
                text=text,
            )
            self._background_completion_controller = build_background_completion_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                text=text,
            )
            self._ai_summary_notice_controller = build_ai_summary_notice_controller(
                self,
                QtCore,
                QtGui=QtGui,
                report_choice=lambda run_dir, path: (
                    self._report_open_controller._shown_report_choice(run_dir, path)
                ),
                text=text,
            )
            self._ai_summary_generation_controller = build_ai_summary_generation_controller(
                self,
                QtCore,
                run_environment_defaults=run_environment_defaults,
                text=text,
                verify_candidates_loader=verify_candidates_loader,
            )
            self._report_open_controller = build_report_open_controller(
                self,
                QtWidgets,
                export_report_callback=export_report_callback,
                open_path_callback=open_path_callback,
                text=text,
            )
            self._report_export_controller = build_report_export_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                ReportExportProgressDialog=ReportExportProgressDialog,
                export_report_callback=export_report_callback,
                text=text,
            )
            self._docs_panel_controller = build_docs_panel_controller(
                self,
                QtCore,
                QtWidgets,
                QtGui=QtGui,
                text=text,
            )
            self._guided_open_controller = build_guided_open_controller(
                self,
                QtCore,
                QtWidgets,
                guided_controller_factory=guided_controller_factory,
                guided_window_factory=guided_window_factory,
                report_callback=report_callback,
                resume_command_builder=resume_command_builder,
                text=text,
            )
            self._guided_partial_report_controller = build_guided_partial_report_controller(
                self,
                QtCore,
                QtWidgets,
                report_callback=report_callback,
                text=text,
            )
            self._sources_page_controller = build_sources_page_controller(
                self,
                QtCore,
                QtWidgets,
                source_correction_command_builder=source_correction_command_builder,
                source_correction_target_loader=source_correction_target_loader,
                text=text,
            )
            status_bar = self.statusBar()
            status_bar.setVisible(False)
            status_bar.messageChanged.connect(
                lambda message: status_bar.setVisible(bool(message))
            )
            self._run_dir: str | None = None
            self._background_loading = background_loading
            self._source_page_mode = background_loading and source_page_loader is not None
            self._load_tokens: dict[str, int] = {}
            self._load_futures: dict[str, Any] = {}
            self._loading_kinds: set[str] = set()
            self._local_cli_status: dict[str, dict[str, Any]] = {}
            self._local_cli_check_requests: dict[str, tuple[Any, ...]] = {}
            self._local_cli_check_generations: dict[str, int] = {}
            self._local_cli_install_generations: dict[str, int] = {}
            self._report_export_cancel_event: threading.Event | None = None
            self._report_export_close_pending = False
            self._report_export_dialog = None
            self._report_export_spinner = None
            self._report_export_message = None
            self._report_export_cancel_button = None
            self._source_service_check_watchdogs: dict[str, tuple[int, Any]] = {}
            self._settings_environment_names = set(_load_settings_environment_preferences())
            self._load_signals = LoadSignals()
            self._load_signals.completed.connect(self._load_completed)
            self._load_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="callimachus-gui") if (
                background_loading or llm_preflight_loader is not None
                or provider_check_callback is not None or jury_readiness_callback is not None
                or jury_startup_callback is not None
                or source_service_check_callback is not None or settings_transfer_callback is not None
                or export_report_callback is not None
            ) else None
            self._load_closed = False
            self._credential_recovery_offered = False
            self._library_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="callimachus-library") if library_import_callback or library_save_callback or library_pending_loader or library_identity_callback or library_transfer_callback or library_store_recovery_callback else None
            self._library_signals = LibrarySignals(self)
            self._library_signals.completed.connect(self._library_completed)
            self._library_signals.progress.connect(self._library_progress_updated)
            self._library_busy = False
            self._library_import_rows: list[dict[str, str]] = []
            self._library_skeleton_effects: list[Any] = []
            self._library_dialog = None
            self._snapshot_loading_run: str | None = None
            self._snapshot_loaded_run: str | None = None
            self._snapshot_report_run: str | None = None
            self._snapshot_report_path: str | None = None
            self._next_snapshot_at = 0.0
            self._pending_finish = None
            self._snapshot_failure: SnapshotFailure | None = None
            self._latest_run_row: Mapping[str, Any] | None = None
            self._latest_load_error: str | None = None
            self._latest_loaded = False
            self._display_run_done = False
            self._display_references_only: bool | None = None
            self._history_rows: list[Mapping[str, Any]] = []
            self._history_requested_dirs: set[str] = set()
            self._cache_rows: list[Mapping[str, Any]] = []
            self._documents: dict[str, str] = {}
            self._source_visible_count = 0
            self._history_visible_count = 0
            self._cache_visible_count = 0
            self._detail_dialog = None
            self._source_detail_next_pending = None
            self._source_detail_next_continuing = False
            self._source_detail_navigation_generation = 0
            self._skeleton_animations: list[Any] = []
            self._run_environment_by_dir: dict[str, dict[str, str]] = {}
            self._summary_launch_config_by_dir: dict[str, Mapping[str, Any]] = {}
            self._summary_generation_process = None
            self._summary_generation_run_dir: str | None = None
            self._summary_generation_error = False
            self._summary_generation_error_run_dir: str | None = None
            self._summary_unavailable_reason: str | None = None
            self._rejected_search_keys: dict[str, str] = {}
            self._summary_unavailable_run_dir: str | None = None
            self._last_report_choice: tuple[Any, Any] | None = None
            self._process = None
            self._pending_new_analysis_run_dir = None
            self._network_permissions_store = None
            self._network_consent_controller = None
            self._source_correction_dialog = None
            self._source_correction_pending = None
            self._source_correction_control_key = None
            self.network_permissions_button = None
            self._api_key_actions = {}
            self._service_check_state = {}
            self._analysis_stdout_decoder = codecs.getincrementaldecoder("utf-8")(
                errors="replace"
            )
            self._analysis_stderr_decoder = codecs.getincrementaldecoder("utf-8")(
                errors="replace"
            )
            self._auto_open_report_on_finish = True
            self._guided_window = None
            self._partial_report_run_dir: str | None = None
            self._partial_report_window = None
            self._guided_fetch_available = False
            self._parse_review_host = ParseReviewHost(QtCore)
            self._parse_review_available = False
            self._parse_review_pending = 0
            self._fetch_pending_count = 0
            self._fetch_pending_ref_ids: frozenset[str] = frozenset()
            self._parse_review_ref_ids: frozenset[str] = frozenset()
            self._source_rows: list[Mapping[str, Any]] = []
            self._claim_results: list[Mapping[str, Any]] = []
            self._claim_results_loaded_run: str | None = None
            self._claim_results_signature = None
            self._claim_results_request_signature = None
            self._claim_results_current_run: str | None = None
            self._pending_child_source_dir: str | None = None
            self._verify_fork_parent: tuple[str, str] | None = None
            self._source_sort_column: int | None = None
            self._source_sort_ascending = True
            self._history_checked_run_dirs: set[str] = set()
            self._cache_checked_keys: set[str] = set()
            self._history_checkbox_pressed_state = None
            self._cache_checkbox_pressed_state = None
            self._dark = bool(QtCore.QSettings("Callimachus", "Callimachus").value("dark_theme", False, type=bool))
            self._console_enabled = bool(QtCore.QSettings("Callimachus", "Callimachus").value("cli_console_enabled", False, type=bool))
            self._spinner_frame = 0
            self._stopping = False
            self._new_analysis_reset_pending = False
            self._stop_escalation_timer = None
            self._forced_stop_process = None
            self._stopped_session_identity = None
            self._cooldown_until: float | None = None
            self._cooldown_activity = ""
            self._provider_rate_limit_retry: str | None = None
            self._manuscript_refusal: str | None = None
            self._last_phase_progress: int | None = None
            self._language = language
            self._selected_language = language
            self._restart_language = None
            self._settings_rows: list[Mapping[str, Any]] = []
            self._settings_search_index: tuple[Mapping[str, Any], ...] = ()
            self._settings_search_targets: dict[str, Any] = {}
            self._settings_search_focus = None
            self._settings_search_reveal_pending = False
            self._settings_search_reveal_applying = False
            self._settings_search_last_scroll_value = 0
            self._settings_editors: dict[str, Any] = {}
            self._settings_initial: dict[str, str] = {}
            self._settings_dirty: dict[str, str] = {}
            self._settings_replacing: set[str] = set()
            self._secret_editors: dict[str, Any] = {}
            self._settings_loaded = False
            self._signing_key_feedback = ""
            self.signing_key_button = None
            self.signing_key_status = None
            self._llm_catalogs: dict[str, Mapping[str, Any]] = {}
            self._jury_readiness_request = None
            self._jury_startup_request = None
            self._settings_revision = 0
            self._llm_preflight_busy = False
            self._llm_preflight_status = "idle"
            self._llm_preflight_generation_snapshot: dict[str, int] = {}
            self._jury_action_summary_pending = None
            self._provider_check_state: dict[str, dict[str, Any]] = {}
            self._provider_check_generations: dict[str, int] = {}
            self._provider_check_requests: dict[
                str, tuple[int, tuple[tuple[str, str], ...], dict[str, str]]
            ] = {}
            self._provider_check_controls: dict[str, tuple[Any, Any]] = {}
            self._cli_setup_factory = cli_setup_factory
            self._provider_model_editors: dict[str, list[Any]] = {}
            self._page_index = 0
            self._atlas_history_total = 0
            self._atlas_cache_total = 0
            self._font_size = self._load_font_size()
            self.setWindowTitle(text["app_title"])
            self._available_version = None
            self._about_dialog = None
            self._update_available_button = None
            self.resize(1360, 900)
            self.setMinimumSize(480, 360)
            screen = QtWidgets.QApplication.primaryScreen()
            if screen is not None:
                available = screen.availableGeometry()
                self.setMinimumSize(min(480, available.width()), min(360, available.height()))
                self.resize(min(1360, available.width()), min(900, available.height()))
            from .guided_fetch import _callimachus_icon
            icon = _callimachus_icon(QtCore, QtGui)
            self.setWindowIcon(icon)
            application = QtWidgets.QApplication.instance()
            if application is not None:
                application.setWindowIcon(icon)
                application.setApplicationName(text["app_title"])
            self._library_store_ready = False
            self._library_prompt_allowed = (
                getattr(application, "_callimachus_startup_session", None) is None
            )
            self._initial_llm_preflight_pending = llm_preflight_loader is not None
            self._inspect_library_store()
            self._poll_timer = QtCore.QTimer(self)
            self._poll_timer.setInterval(max(100, poll_interval_ms))
            self._poll_timer.timeout.connect(
                self._request_snapshot if background_loading else self._refresh_snapshot
            )
            self._spinner_timer = QtCore.QTimer(self)
            self._spinner_timer.setInterval(250)
            self._spinner_timer.timeout.connect(self._advance_spinner)
            self._spinner_timer.start()
            self._console_controller = create_console_controller(
                parent=self,
                QtCore=QtCore,
                QtGui=QtGui,
                QtWidgets=QtWidgets,
                text=text,
                background_loading=background_loading,
                queue_load=self._queue_load,
                invalidate_load=self._invalidate_load,
                is_console_page=lambda: self._page_index == 4,
                process_state_changed=self._console_process_state_changed,
                user_data_root=user_data_root,
            )
            from .presentation.desktop_layout import filtered_source_page
            self._source_paging = create_source_paging_controller(
                parent=self,
                QtCore=QtCore,
                source_page_loader=source_page_loader,
                filtered_source_page=filtered_source_page,
                state_snapshot=self._source_paging_state,
                queue_load=self._queue_load,
                invalidate_load=self._invalidate_load,
                display_rows=self._display_source_paging_rows,
                loading_changed=self._source_paging_loading_changed,
                show_error=self._source_paging_show_error,
                release_child_bootstrap=self._source_paging_release_child,
                continue_detail_next=self._continue_source_detail_next,
                cancel_detail_next=self._cancel_source_detail_next,
            )
            self._build()
            from core.gui.shell.chrome import install as install_window_chrome
            install_window_chrome(self, QtCore, QtGui, QtWidgets, text)
            self._refresh_static_tabs()
            if self._library_store_ready:
                self._queue_initial_llm_preflight()

        def _build(self):
            return self._shell_chrome_controller._build()

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self._sync_update_notice_presentation()
            backdrop = getattr(self,"_atlas_jury_backdrop",None)
            if backdrop is not None:
                backdrop.setGeometry(self.centralWidget().rect())
            if hasattr(self, "_atlas_drop_caption"):
                self._atlas_drop_height_floor = max(160, min(280, self.height()-600))
                self.paper_drop.setStyleSheet(
                    "QLabel#paperDropArea { color: transparent; }"
                )
                for name in self._atlas_step_labels:
                    name.setVisible(self.width() >= 1180)
                if self._atlas_options_button.isChecked():
                    self._atlas_reflow_options()
                if hasattr(self, "_atlas_reflow_startup"):
                    QtCore.QTimer.singleShot(0, self, self._atlas_reflow_startup)

        def _offer_credential_recovery(self):
            return self._shell_chrome_controller._offer_credential_recovery()

        def event(self, event):
            result = super().event(event)
            if event.type() == QtCore.QEvent.Type.Show and not self._credential_recovery_offered and credential_recovery_state_loader is not None:
                self._credential_recovery_offered = True
                QtCore.QTimer.singleShot(0, self._offer_credential_recovery)
            if event.type() == QtCore.QEvent.Type.DevicePixelRatioChange and hasattr(self, "brand_logo"):
                # Qt 6 scales layouts in device-independent units. Re-render
                # the raster wordmark when moving between different-DPI screens.
                self._update_brand_logo()
                screen = self.screen()
                if screen is not None:
                    available = screen.availableGeometry()
                    self.setMinimumSize(min(480, available.width()), min(360, available.height()))
            return result

        def _update_brand_logo(self):
            return self._shell_chrome_controller._update_brand_logo()

        def _sync_brand_logo_inset(self):
            return self._shell_chrome_controller._sync_brand_logo_inset()

        def _header(self, parent):
            return self._shell_chrome_controller._header(parent)

        def _sync_update_notice_presentation(self):
            return self._shell_chrome_controller._sync_update_notice_presentation()

        def _install_macos_about_menu(self):
            return self._shell_chrome_controller._install_macos_about_menu()

        def _on_version_checked(self, available_version):
            return self._shell_chrome_controller._on_version_checked(available_version)

        def _reopen_about(self):
            return self._shell_chrome_controller._reopen_about()

        def _open_about(self, version, resources):
            return self._shell_chrome_controller._open_about(version, resources)

        def _analysis_tab(self):
            tab = QtWidgets.QWidget()
            outer = QtWidgets.QHBoxLayout(tab)
            outer.setContentsMargins(0, 0, 0, 0)
            splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal, tab)
            splitter.setObjectName("analysisSplitter")
            splitter.setChildrenCollapsible(False)
            left_widget = QtWidgets.QWidget(tab)
            left_widget.setObjectName("analysisControlsContent")
            left = QtWidgets.QVBoxLayout(left_widget)
            left.setContentsMargins(0, 0, 4, 0)
            left.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinimumSize)
            config = QtWidgets.QFrame(left_widget)
            config.setObjectName("card")
            form = QtWidgets.QVBoxLayout(config)
            self.paper_drop = QtWidgets.QLabel(text["drop_paper"], config)
            self.paper_drop.setObjectName("paperDropArea")
            self.paper_drop.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.paper_drop.setWordWrap(True)
            self.paper_drop.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
            self.paper_drop.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            self.paper_drop.setAccessibleName(text["drop_paper"])
            self.paper_drop.setAcceptDrops(True)
            self.paper_drop.installEventFilter(self)
            form.addWidget(self.paper_drop)
            form.addWidget(QtWidgets.QLabel(text["mode"], config))
            modes = QtWidgets.QGridLayout()
            self._analysis_modes_layout = modes
            self._analysis_modes_container = config
            # Start compact; the viewport decides whether two columns fit.
            self._analysis_mode_columns = 1
            self.mode_group = QtWidgets.QButtonGroup(self)
            self.mode_group.setExclusive(True)
            self.mode_buttons = {}
            for index, (key, value) in enumerate((("maximum", "mode_maximum"), ("maximum_fallback", "mode_maximum_fallback"), ("abstract", "mode_abstract"),
                                                  ("standard", "mode_standard"), ("standard_web", "mode_standard_web"))):
                button = QtWidgets.QPushButton(text[value], config)
                button.setCheckable(True)
                button.setProperty("mode", key)
                if key == "standard_web":
                    button.setToolTip(text["mode_standard_web_tip"])
                if key == "standard":
                    button.setChecked(True)
                self.mode_group.addButton(button)
                self.mode_buttons[key] = button
                modes.addWidget(button, index, 0)
            form.addLayout(modes)
            form.addWidget(QtWidgets.QLabel(text["jury2"], config))
            severity = QtWidgets.QHBoxLayout()
            self.jury_group = QtWidgets.QButtonGroup(self)
            self.jury_group.setExclusive(True)
            self.jury_buttons = []
            for level in ("low", "medium", "high"):
                button = QtWidgets.QPushButton(text[f"severity_{level}"], config)
                button.setCheckable(True)
                button.setProperty("jury2_level", level)
                button.setChecked(level == "medium")
                self.jury_group.addButton(button)
                self.jury_buttons.append(button)
                button.toggled.connect(self._refresh_llm_status)
                severity.addWidget(button)
            form.addLayout(severity)
            llm_choices_label = QtWidgets.QLabel(text["llm_choices"], config)
            llm_choices_label.setWordWrap(True)
            form.addWidget(llm_choices_label)
            self.llm_choice_dialog = QtWidgets.QDialog(self)
            self.llm_choice_dialog.setObjectName("juryModelPicker")
            self.llm_choice_dialog.resize(720, 640)
            picker_layout = QtWidgets.QVBoxLayout(self.llm_choice_dialog)
            self.llm_picker_status = QtWidgets.QLabel(self.llm_choice_dialog)
            self.llm_picker_status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.llm_picker_status.setWordWrap(True)
            picker_layout.addWidget(self.llm_picker_status)
            self.llm_discovery_status = None
            self.llm_preflight_button = None
            if llm_preflight_loader is not None:
                discovery_row = QtWidgets.QHBoxLayout()
                self.llm_discovery_status = QtWidgets.QLabel(
                    text["llm_discovery_idle"], self.llm_choice_dialog
                )
                self.llm_discovery_status.setObjectName("llmDiscoveryStatus")
                self.llm_discovery_status.setWordWrap(True)
                self.llm_discovery_status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                self.llm_preflight_button = QtWidgets.QPushButton(
                    text["llm_discovery_recheck"], self.llm_choice_dialog
                )
                self.llm_preflight_button.setObjectName("llmDiscoveryRecheck")
                self.llm_preflight_button.clicked.connect(self._start_llm_preflight)
                discovery_row.addWidget(self.llm_discovery_status, 1)
                discovery_row.addWidget(self.llm_preflight_button)
                picker_layout.addLayout(discovery_row)
                self.llm_discovery_details = QtWidgets.QPlainTextEdit(
                    self.llm_choice_dialog
                )
                self.llm_discovery_details.setObjectName("llmDiscoveryDetails")
                self.llm_discovery_details.setReadOnly(True)
                self.llm_discovery_details.setMaximumHeight(104)
                self.llm_discovery_details.setMinimumHeight(56)
                self.llm_discovery_details.setPlaceholderText(text["llm_discovery_idle"])
                picker_layout.addWidget(self.llm_discovery_details)
            else:
                self.llm_discovery_details = None
            self.llm_status = QtWidgets.QLabel(
                text["llm_unavailable"], self.llm_choice_dialog
            )
            self.llm_status.setObjectName("llmStatus")
            self.llm_status.setWordWrap(True)
            picker_layout.addWidget(self.llm_status)
            self.llm_choices = QtWidgets.QTreeWidget(self.llm_choice_dialog)
            self.llm_choices.setColumnCount(4)
            self.llm_choices.setAlternatingRowColors(True)
            self.llm_choices.setObjectName("llmChoices")
            self.llm_role_choices: dict[str, tuple[Any, Any]] = {}
            self._ai_summary_choices: dict[str, Any] = {}
            self._ai_summary_choice_group = QtWidgets.QButtonGroup(self.llm_choice_dialog)
            self._ai_summary_choice_group.setExclusive(True)
            self._llm_option_labels = {}
            self._llm_last_selected = {}
            self._llm_picker_role = "jury1"
            self._llm_checkbox_cells: dict[Any, Any] = {}
            self._normalizing_llm_roles = False
            self._llm_role_preferences_loaded = False
            self._llm_role_preferences: dict[str, set[str]] | None = None
            self._llm_role_preferences_invalid = False
            self._llm_overlay_marker_unwritable = False
            self._jury_first_jury1_session = False
            self._jury_initial_mirror_active = False
            self._jury_action_selection_transaction = None
            self._jury_action_selection_active = False
            summary_header = text.get("ai_summary_tab", "AI summary")
            self.llm_choices.setHeaderLabels((
                text["llm_model"], text["jury1_role"], text["jury2_role"],
                summary_header,
            ))
            self.llm_choices.setSelectionMode(
                QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
            )
            self.llm_choices.setEditTriggers(
                QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
            )
            header = self.llm_choices.header()
            header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
            for column in (1, 2, 3):
                header.setSectionResizeMode(
                    column, QtWidgets.QHeaderView.ResizeMode.ResizeToContents
                )
            self.llm_choices.setColumnHidden(3, True)
            self.llm_choices.setColumnWidth(
                3, max(52, header.fontMetrics().horizontalAdvance(summary_header) + 20),
            )
            picker_layout.addWidget(self.llm_choices, 1)
            picker_actions = QtWidgets.QHBoxLayout()
            self.llm_picker_check = QtWidgets.QPushButton(text["provider_check_button"], self.llm_choice_dialog)
            self.llm_picker_check.setObjectName("juryModelsCheck")
            self.llm_picker_check.setEnabled(provider_check_callback is not None or llm_preflight_loader is not None)
            self.llm_picker_check.clicked.connect(self._check_jury_models)
            self.llm_choices.currentItemChanged.connect(self._refresh_jury_picker_check)
            picker_actions.addWidget(self.llm_picker_check)
            picker_actions.addStretch()
            picker_close = QtWidgets.QPushButton(text["close"], self.llm_choice_dialog)
            picker_close.clicked.connect(self.llm_choice_dialog.accept)
            picker_actions.addWidget(picker_close)
            picker_layout.addLayout(picker_actions)
            role_buttons = QtWidgets.QHBoxLayout()
            self.jury_model_buttons = {}
            from .presentation.desktop_layout import make_jury_model_button
            for role in ("jury1", "jury2"):
                button = make_jury_model_button(QtCore, QtGui, QtWidgets, config)
                button.setObjectName(f"{role}ModelsButton")
                button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
                button.setMinimumSize(0, 54)
                button.clicked.connect(lambda _checked=False, role=role: self._show_jury_models(role))
                self.jury_model_buttons[role] = button
                button.installEventFilter(self)
                role_buttons.addWidget(button)
            form.addLayout(role_buttons)
            summary_row = QtWidgets.QHBoxLayout()
            self.ai_summary_enabled = QtWidgets.QCheckBox(
                text.get("ai_summary_enabled", "Sintesi AI"), config,
            )
            self.ai_summary_enabled.setObjectName("aiSummaryEnabled")
            self._ai_summary_selector = str(
                QtCore.QSettings("Callimachus", "Callimachus").value(
                    "ai_summary_selector", "",
                ) or ""
            )
            self.ai_summary_enabled.setToolTip(text.get("ai_summary_help", "Create an optional plain-language summary of the verified report."))
            self.ai_summary_enabled.setChecked(bool(QtCore.QSettings("Callimachus", "Callimachus").value("ai_summary_enabled", False, type=bool)))
            self.ai_summary_enabled.toggled.connect(self._save_ai_summary_preference)
            summary_row.addWidget(self.ai_summary_enabled)
            self.ai_summary_model = make_jury_model_button(QtCore, QtGui, QtWidgets, config)
            self.ai_summary_model.setText(text.get("ai_summary_choose_model", "Choose a model"))
            self.ai_summary_model.setObjectName("aiSummaryModel")
            self.ai_summary_model.setProperty("reserveJuryChevron", False)
            self.ai_summary_model.setMinimumWidth(0)
            self.ai_summary_model.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
            self.ai_summary_model.clicked.connect(self._show_ai_summary_chooser)
            summary_row.addWidget(self.ai_summary_model, 1)
            form.addLayout(summary_row)
            self._refresh_ai_summary_models()
            controls = QtWidgets.QVBoxLayout()
            self.start_button = QtWidgets.QPushButton(text["start"], config)
            self.start_button.setObjectName("runStartButton")
            self.start_button.setIconSize(QtCore.QSize(24, 24))
            self.start_button.clicked.connect(self._start_analysis)
            self.start_button.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Preferred,
            )
            controls.addWidget(self.start_button, 1)
            self.resume_latest_button = QtWidgets.QPushButton(text["resume_latest"], config)
            self.resume_latest_button.setObjectName("runResumeButton")
            self.resume_latest_button.clicked.connect(self._resume_latest_or_stop)
            self.resume_latest_button.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Preferred,
            )
            controls.addWidget(self.resume_latest_button, 1)
            self.new_analysis_button = QtWidgets.QPushButton(
                text["new_analysis"], config
            )
            self.new_analysis_button.setObjectName("newAnalysisButton")
            self.new_analysis_button.setAccessibleName(text["new_analysis"])
            self.new_analysis_button.setToolTip(text["new_analysis_tip"])
            self.new_analysis_button.setAccessibleDescription(
                text["new_analysis_tip"]
            )
            self.new_analysis_button.clicked.connect(self._new_analysis)
            self.new_analysis_button.setEnabled(False)
            controls.addWidget(self.new_analysis_button)
            form.addLayout(controls)
            self.skip_parse_review = QtWidgets.QCheckBox(
                text["skip_parse_review"], config
            )
            self.skip_parse_review.setObjectName("skipParseReview")
            self.skip_parse_review.setToolTip(text["skip_parse_review_tip"])
            form.addWidget(self.skip_parse_review)
            self.skip_manual_checks = QtWidgets.QCheckBox(text["skip_manual_checks"], config)
            self.skip_manual_checks.setToolTip(text["skip_manual_checks_tip"])
            form.addWidget(self.skip_manual_checks)
            self.open_guided_fetch_button = QtWidgets.QPushButton(text["open_guided_fetch"], config)
            self.open_guided_fetch_button.clicked.connect(
                lambda: self._open_guided_fetch(self._run_dir) if self._run_dir else None
            )
            self.open_guided_fetch_button.setVisible(False)
            form.addWidget(self.open_guided_fetch_button)
            self.open_parse_review_button = QtWidgets.QPushButton(
                text["open_parse_review"], config
            )
            self.open_parse_review_button.setObjectName("openParseReviewButton")
            self.open_parse_review_button.clicked.connect(
                lambda: self._open_parse_review(self._run_dir) if self._run_dir else None
            )
            self.open_parse_review_button.setVisible(False)
            form.addWidget(self.open_parse_review_button)
            self.open_run_report_button = QtWidgets.QPushButton(text["open_report"], config)
            self.open_run_report_button.setObjectName("openRunReport")
            self.open_run_report_button.clicked.connect(self._open_current_report)
            self.open_run_report_button.setVisible(False)
            report_actions = QtWidgets.QHBoxLayout()
            self.report_actions_layout = report_actions
            report_actions.addWidget(self.open_run_report_button, 3)
            self.export_run_report_button = QtWidgets.QPushButton(text["export_report"], config)
            self.export_run_report_button.setObjectName("exportReportButton")
            self.export_run_report_button.setToolTip(text["export_report_tip"])
            self.export_run_report_button.clicked.connect(self._export_current_report)
            self.export_run_report_button.setVisible(False)
            report_actions.addWidget(self.export_run_report_button, 1)
            form.addLayout(report_actions)
            self.ai_summary_notice = QtWidgets.QFrame(config)
            self.ai_summary_notice.setObjectName("aiSummaryNotice")
            summary_notice_layout = QtWidgets.QHBoxLayout(self.ai_summary_notice)
            summary_notice_layout.setContentsMargins(10, 8, 10, 8)
            summary_notice_layout.setSpacing(7)
            self.ai_summary_notice_icon = QtWidgets.QLabel(self.ai_summary_notice)
            self.ai_summary_notice_icon.setObjectName("aiSummaryNoticeIcon")
            self.ai_summary_notice_icon.setFixedSize(18, 18)
            summary_notice_layout.addWidget(self.ai_summary_notice_icon, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            self.ai_summary_status = QtWidgets.QLabel(self.ai_summary_notice)
            self.ai_summary_status.setObjectName("aiSummaryStatus")
            self.ai_summary_status.setWordWrap(True)
            self.ai_summary_status.hide()
            summary_notice_layout.addWidget(self.ai_summary_status, 1)
            self.ai_summary_notice.hide()
            form.addWidget(self.ai_summary_notice)
            self.ai_summary_retry_button = QtWidgets.QPushButton(
                text.get("ai_summary_retry", "Retry AI summary"), config,
            )
            self.ai_summary_retry_button.setObjectName("aiSummaryRetry")
            self.ai_summary_retry_button.clicked.connect(self._regenerate_ai_summary)
            self.ai_summary_retry_button.hide()
            form.addWidget(self.ai_summary_retry_button)
            self.phase_progress = QtWidgets.QProgressBar(config)
            self.phase_progress.setObjectName("phaseProgress")
            self.phase_progress.setRange(0, 100)
            self.phase_progress.setValue(0)
            self.phase_progress.setFormat(text["phase_progress"])
            self.phase_progress.setTextVisible(False)
            form.addWidget(self.phase_progress)
            class ElidedActivityLabel(QtWidgets.QLabel):
                def __init__(self, parent, prefix):
                    super().__init__(parent)
                    self._activity_prefix = prefix
                    self.setMinimumWidth(0)
                    self.setSizePolicy(
                        QtWidgets.QSizePolicy.Policy.Ignored,
                        QtWidgets.QSizePolicy.Policy.Preferred,
                    )
                    self.setAlignment(
                        QtCore.Qt.AlignmentFlag.AlignLeft
                        | QtCore.Qt.AlignmentFlag.AlignVCenter
                    )

                def setText(self, value):
                    super().setText(str(value))
                    self.setToolTip(str(value))
                    self.update()

                def paintEvent(self, event):
                    painter = QtGui.QPainter(self)
                    option = QtWidgets.QStyleOption()
                    option.initFrom(self)
                    self.style().drawPrimitive(
                        QtWidgets.QStyle.PrimitiveElement.PE_Widget,
                        option, painter, self,
                    )
                    content = self.text()
                    if self._activity_prefix and content.startswith(self._activity_prefix):
                        content = content[len(self._activity_prefix):].strip()
                    rect = self.contentsRect()
                    content = self.fontMetrics().elidedText(
                        content, QtCore.Qt.TextElideMode.ElideRight, rect.width()
                    )
                    painter.setFont(self.font())
                    painter.setPen(self.palette().color(self.foregroundRole()))
                    painter.drawText(rect, int(self.alignment()), content)

            activity_prefix = text["current_activity"].split("{activity}", 1)[0]
            self.current_activity = ElidedActivityLabel(config, activity_prefix)
            self.current_activity.setObjectName("currentActivity")
            self.current_activity.setAccessibleName(activity_prefix.strip(" :："))
            self.current_activity.setWordWrap(False)
            self.current_activity.setText(
                text["current_activity"].format(activity=text["activity_waiting"])
            )
            form.addWidget(self.current_activity)
            self.phase_progress_percent = QtWidgets.QLabel("0%")
            self.phase_progress_percent.setObjectName("phaseProgressPercent")
            self.phase_progress_percent.setAlignment(
                QtCore.Qt.AlignmentFlag.AlignRight
                | QtCore.Qt.AlignmentFlag.AlignVCenter
            )
            self.phase_progress_percent.setMinimumWidth(42)
            self.cooldown_status = QtWidgets.QLabel(config)
            self.cooldown_status.setObjectName("cooldownStatus")
            self.cooldown_status.setWordWrap(True)
            self.cooldown_status.hide()
            form.addWidget(self.cooldown_status)
            left.addWidget(config)
            self.phase_label = QtWidgets.QLabel(text["phase_waiting"], left_widget)
            self.phase_label.setObjectName("phaseLabel")
            self.phase_label.setWordWrap(True)
            left.addWidget(self.phase_label)
            left.addStretch()
            left_scroll = QtWidgets.QScrollArea(tab)
            left_scroll.setObjectName("analysisControls")
            left_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            left_scroll.setWidgetResizable(True)
            left_scroll.setHorizontalScrollBarPolicy(
                QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            left_scroll.setWidget(left_widget)
            self._analysis_controls_scroll = left_scroll
            self._analysis_checkbox_labels = (
                (
                    self.skip_parse_review,
                    self.skip_parse_review.text().replace("\r\n", " ").replace("\r", " ").replace("\n", " "),
                ),
                (
                    self.skip_manual_checks,
                    self.skip_manual_checks.text().replace("\r\n", " ").replace("\r", " ").replace("\n", " "),
                ),
            )
            self._analysis_checkbox_rewrap_pending = False
            left_scroll.viewport().installEventFilter(self)
            for checkbox, _full_text in self._analysis_checkbox_labels:
                checkbox.installEventFilter(self)
            for button in self.mode_buttons.values():
                button.installEventFilter(self)
            left_scroll.setMinimumWidth(361)
            splitter.addWidget(left_scroll)
            right_widget = QtWidgets.QWidget(splitter)
            right_outer = QtWidgets.QVBoxLayout(right_widget)
            right_outer.setContentsMargins(0, 0, 0, 0)
            self.analysis_results_pages = QtWidgets.QStackedWidget(right_widget)
            self.analysis_results_pages.setObjectName("analysisResultsPages")
            source_page = self._build_source_page()

            claim_page = self._build_claims_page()
            self.analysis_results_pages.addWidget(source_page)
            self.analysis_results_pages.addWidget(claim_page)
            self.analysis_results_pages.currentChanged.connect(
                self._analysis_results_tab_changed
            )
            self._claim_source_ref_id: str | None = None
            right_outer.addWidget(self.analysis_results_pages, 1)
            splitter.addWidget(right_widget)
            splitter.setStretchFactor(0, 2)
            splitter.setStretchFactor(1, 5)
            splitter.setSizes([350, 810])
            outer.addWidget(splitter)
            from .presentation.desktop_layout import install_analysis
            install_analysis(self, tab, right_widget, QtCore, QtWidgets, text)
            from .presentation.desktop_layout import install_source_filters
            install_source_filters(self, QtCore, QtWidgets, text, source_page_loader)
            from .jury_chooser import install_jury_chooser
            install_jury_chooser(self, QtCore, QtGui, QtWidgets, text)
            self.llm_choice_dialog.resize(1000, 840)
            self._refresh_llm_choices()
            self._refresh_ai_summary_models()  # provider icon needs the chooser
            self._refresh_llm_status()
            self._update_run_controls()
            return tab

        def _build_source_page(self):
            return self._sources_page_controller._build_source_page()

        def _build_claims_page(self):
            return self._sources_page_controller._build_claims_page()

        def _history_tab(self):
            return self._history_page_controller._history_tab()

        def _cache_tab(self):
            tab = QtWidgets.QWidget()
            layout = QtWidgets.QVBoxLayout(tab)
            layout.setContentsMargins(24, 18, 24, 18)
            heading = QtWidgets.QLabel(text["tab_cache"], tab)
            heading.setObjectName("pageTitle")
            layout.addWidget(heading)
            self.cache_summary = QtWidgets.QLabel("", tab)
            self.cache_summary.setObjectName("cacheSummary")
            self.cache_summary.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
            layout.addWidget(self.cache_summary)
            library_actions = QtWidgets.QHBoxLayout()
            import_button = QtWidgets.QPushButton(text["library_import"], tab)
            import_button.setObjectName("libraryImport")
            import_button.setEnabled(library_import_callback is not None)
            import_menu = QtWidgets.QMenu(import_button)
            import_menu.setObjectName("libraryImportMenu")
            import_menu.addAction(text["library_import_documents"], self._choose_library_documents)
            import_menu.addAction(text["library_import_folder"], self._choose_library_folder)
            import_menu.addAction(text["bibliography_import"], lambda: self._choose_bibliography("import"))
            import_button.setMenu(import_menu)
            self.library_import_button = import_button
            library_actions.addWidget(import_button)
            pending_button = QtWidgets.QPushButton(text["library_pending_review"], tab)
            pending_button.setObjectName("libraryPendingReview")
            pending_button.setEnabled(library_pending_loader is not None)
            pending_button.clicked.connect(self._review_library_pending)
            self.library_pending_button = pending_button
            library_actions.addWidget(pending_button)
            library_actions.addStretch()
            layout.addLayout(library_actions)
            archive_actions = QtWidgets.QHBoxLayout()
            self.library_archive_import_button = QtWidgets.QPushButton(text["library_archive_import"], tab)
            self.library_archive_import_button.setObjectName("libraryArchiveImport")
            self.library_archive_import_button.clicked.connect(lambda: self._choose_library_archive("import"))
            self.library_archive_export_button = QtWidgets.QPushButton(text["library_archive_export"], tab)
            self.library_archive_export_button.setObjectName("libraryArchiveExport")
            self.library_archive_export_button.clicked.connect(lambda: self._choose_library_archive("export"))
            for button in (self.library_archive_import_button, self.library_archive_export_button):
                button.setEnabled(library_transfer_callback is not None)
                archive_actions.addWidget(button)
            self.bibliography_export_button = QtWidgets.QPushButton(text["bibliography_export"], tab)
            self.bibliography_export_button.clicked.connect(lambda: self._choose_bibliography("export"))
            self.library_folder_button = QtWidgets.QPushButton(text["library_open_originals"], tab)
            self.library_folder_button.clicked.connect(self._open_library_folder)
            for button in (self.bibliography_export_button, self.library_folder_button):
                button.setEnabled(library_transfer_callback is not None)
                archive_actions.addWidget(button)
            archive_actions.addStretch()
            layout.addLayout(archive_actions)
            class LibraryProgress(QtWidgets.QLabel):
                def setText(self, value):
                    super().setText(value)
                    self.setVisible(bool(value))
            self.library_progress = LibraryProgress("", tab)
            self.library_progress.hide()
            self.library_progress.setObjectName("libraryProgress")
            self.library_progress.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.library_progress.setWordWrap(True)
            layout.addWidget(self.library_progress)
            self.library_progress_bar = QtWidgets.QProgressBar(tab)
            self.library_progress_bar.setObjectName("libraryImportProgressBar")
            self.library_progress_bar.setFormat(text["library_progress_count"])
            self.library_progress_bar.setAccessibleName(text["library_import"])
            self.library_progress_bar.hide()
            layout.addWidget(self.library_progress_bar)
            self.cache_search = QtWidgets.QLineEdit(tab)
            self.cache_search.setPlaceholderText(text["search_sources"])
            self.cache_search.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
            self.cache_search.textChanged.connect(self._reset_cache_page)
            filters = QtWidgets.QHBoxLayout()
            filters.addWidget(self.cache_search, 1)
            self.cache_filter = QtWidgets.QComboBox(tab)
            self.cache_filter.addItems(
                (text["all"], text["fulltext"], text["abstract"], text["no_text"])
            )
            self.cache_filter.currentTextChanged.connect(self._reset_cache_page)
            filters.addWidget(self.cache_filter)
            layout.addLayout(filters)
            self.cache_table = self._table(tab, ("", text["cache_paper"], text["text_availability"], text["cache_updated"]))
            self.cache_table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Fixed)
            self.cache_table.setColumnWidth(0, 32)
            self.cache_table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
            self.cache_table.itemChanged.connect(self._cache_item_changed)
            self.cache_table.itemSelectionChanged.connect(self._sync_cache_select_all)
            self.cache_table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
            self.cache_table.customContextMenuRequested.connect(self._library_document_menu)
            self.cache_table.cellPressed.connect(self._remember_cache_checkbox_state)
            self.cache_table.cellClicked.connect(self._toggle_cache_checkbox_cell)
            self.cache_stack = QtWidgets.QStackedWidget(tab)
            self.cache_stack.addWidget(self.cache_table)
            self.cache_stack.addWidget(self._skeleton_widget(tab, kind="library"))
            from .presentation.desktop_layout import empty_state
            self.cache_stack.addWidget(empty_state(tab, QtCore, QtWidgets, text["atlas_empty_library"]))
            layout.addWidget(self.cache_stack, 1)
            self.cache_more_button = QtWidgets.QPushButton(text["show_more"], tab)
            self.cache_more_button.setObjectName("loadMoreStrip")
            self.cache_more_button.clicked.connect(self._show_more_cache)
            self.cache_more_button.hide()
            layout.addWidget(self.cache_more_button)
            self.cache_table.verticalScrollBar().valueChanged.connect(
                lambda _value: self._load_more_near_bottom("cache")
            )
            actions = QtWidgets.QHBoxLayout()
            self.cache_select_all = QtWidgets.QCheckBox(text["select_all"], tab)
            self.cache_select_all.checkStateChanged.connect(self._set_all_cache_checked)
            delete = QtWidgets.QPushButton(text["delete_selected"], tab)
            delete.clicked.connect(self._delete_selected_cache)
            self.cache_delete_button = delete
            self.cache_delete_button.setEnabled(False)
            clear = QtWidgets.QPushButton(text["clear_cache"], tab)
            clear.clicked.connect(self._clear_cache)
            actions.addWidget(self.cache_select_all)
            actions.addWidget(delete)
            actions.addWidget(clear)
            actions.addStretch()
            layout.addLayout(actions)
            return tab

        def _confirm_library_action(self, message: str, *, icon_name="trash", title=None) -> bool:
            return self._library_operations_controller._confirm_library_action(message, icon_name=icon_name, title=title)

        def _show_library_transfer_notice(self, message: str, *, details=None):
            return self._settings_preferences_controller._show_library_transfer_notice(message, details=details)

        def _open_library_folder(self):
            return self._library_operations_controller._open_library_folder()

        def _library_document_menu(self, position):
            return self._library_operations_controller._library_document_menu(position)

        def _choose_bibliography(self, action):
            return self._library_operations_controller._choose_bibliography(action)

        def _choose_library_archive(self, action: str):
            return self._library_operations_controller._choose_library_archive(action)

        def _choose_library_documents(self):
            return self._library_operations_controller._choose_library_documents()

        def _choose_library_folder(self):
            return self._library_operations_controller._choose_library_folder()

        def _start_library_import(self, paths: Sequence[str]):
            return self._library_operations_controller._start_library_import(paths)

        def _review_library_pending(self):
            return self._library_pending_controller._review_library_pending()

        def _raise_existing_library_dialog(self):
            return self._library_pending_controller._raise_existing_library_dialog()

        def _clear_library_dialog(self, dialog):
            return self._library_pending_controller._clear_library_dialog(dialog)

        def _begin_library_task(self) -> bool:
            return self._library_pending_controller._begin_library_task()

        def _submit_library_task(self, kind: str, operation: Callable[[], Any]):
            return self._library_pending_controller._submit_library_task(kind, operation)

        def _library_error_message(self, error: Any) -> str:
            return self._library_pending_controller._library_error_message(error)

        def _set_library_busy(self, busy: bool):
            return self._library_pending_controller._set_library_busy(busy)

        def _library_progress_updated(self, kind: str, event: Mapping[str, Any]):
            return self._library_pending_controller._library_progress_updated(kind, event)

        def _library_completed(self, kind: str, result: Any, error: Any):
            return self._library_pending_controller._library_completed(kind, result, error)

        def _open_library_review_file(self, path: str):
            return self._library_pending_controller._open_library_review_file(path)

        def _review_library_identity(self, row: Mapping[str, Any], scheme: str, identifier: str):
            return self._library_pending_controller._review_library_identity(row, scheme, identifier)

        def _save_library_rows(self, rows: Sequence[Mapping[str, Any]]):
            return self._library_pending_controller._save_library_rows(rows)

        def _settings_tab(self):
            return self._settings_page_controller._settings_tab()

        def _info_tab(self):
            return self._docs_panel_controller._info_tab()

        def _commands_tab(self):
            return build_console_page(
                self,
                QtCore=QtCore,
                QtGui=QtGui,
                QtWidgets=QtWidgets,
                text=text,
                console_controller=self._console_controller,
                font_size=self._font_size,
                displayed_prefix=_commands_displayed_prefix(),
                is_dark=lambda: self._dark,
                library_store_ready=self._library_store_ready,
                run_commands=self._run_commands,
                skeleton_factory=self._skeleton_widget,
            )

        def _console_process_state_changed(self):
            return self._run_process_controller._console_process_state_changed()

        @staticmethod
        def _table(parent, labels):
            table = QtWidgets.QTableWidget(0, len(labels), parent)
            table.setHorizontalHeaderLabels(labels)
            table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
            table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setAlternatingRowColors(True)
            table.verticalHeader().setVisible(False)
            table.horizontalHeader().setStretchLastSection(True)
            return table

        def _skeleton_widget(self, parent, kind: str = "generic"):
            return self._background_completion_controller._skeleton_widget(parent, kind)

        @staticmethod
        def _page_batch_size(table):
            row_height = max(20, table.verticalHeader().defaultSectionSize())
            visible_rows = max(1, table.viewport().height() // row_height)
            return max(12, min(80, visible_rows * 2))

        def _reset_source_page(self, *_args):
            return self._sources_loading_controller._reset_source_page(*_args)

        def _reset_cache_page(self, *_args):
            return self._library_page_controller._reset_cache_page(*_args)

        def _refresh_cache_after_mutation(self):
            return self._library_page_controller._refresh_cache_after_mutation()

        def _reset_history_page(self):
            return self._history_page_controller._reset_history_page()

        def _refresh_history_after_mutation(self):
            return self._history_page_controller._refresh_history_after_mutation()

        def _show_more_sources(self):
            return self._sources_loading_controller._show_more_sources()

        def _source_paging_state(self) -> SourcePagingState:
            return self._sources_loading_controller._source_paging_state()

        def _display_source_paging_rows(
            self, rows, visible_count: int, *, append: bool = False,
            render: bool = True,
        ):
            return self._sources_loading_controller._display_source_paging_rows(rows, visible_count, append=append, render=render)

        def _source_paging_loading_changed(
            self, kind: str, loading: bool, *, first_page: bool = False,
        ):
            return self._sources_loading_controller._source_paging_loading_changed(kind, loading, first_page=first_page)

        def _source_paging_show_error(self, kind: str, reason: str):
            return self._sources_loading_controller._source_paging_show_error(kind, reason)

        def _source_paging_release_child(self, run_dir: str):
            return self._sources_loading_controller._source_paging_release_child(run_dir)

        def _source_query_active(self) -> bool:
            return self._sources_loading_controller._source_query_active()

        def _request_source_page(self):
            return self._sources_loading_controller._request_source_page()

        def _child_database_bootstrap_pending(self, run_dir: str | None) -> bool:
            return self._sources_loading_controller._child_database_bootstrap_pending(run_dir)

        def _child_source_page_waiting_for_overview(self, run_dir: str | None) -> bool:
            return self._sources_loading_controller._child_source_page_waiting_for_overview(run_dir)

        def _release_child_database_bootstrap(self, *, refresh: bool = True) -> bool:
            return self._sources_loading_controller._release_child_database_bootstrap(refresh=refresh)

        def _refresh_source_pages(self):
            return self._sources_loading_controller._refresh_source_pages()

        def _request_source_query(self):
            return self._sources_loading_controller._request_source_query()

        def _request_source_query_refresh(self):
            return self._sources_loading_controller._request_source_query_refresh()

        def _load_source_query(self, append=False):
            return self._sources_loading_controller._load_source_query(append)

        def _show_more_history(self):
            return self._history_page_controller._show_more_history()

        def _queue_history_details(self):
            return self._history_page_controller._queue_history_details()

        def _show_more_cache(self):
            return self._library_page_controller._show_more_cache()

        def _request_inventory_page(self, kind):
            return self._background_requests_controller._request_inventory_page(kind)

        def _load_more_near_bottom(self, kind: str):
            return self._background_requests_controller._load_more_near_bottom(kind)

        def _queue_load(self, kind: str, loader: Callable[[], Any]):
            return self._background_requests_controller._queue_load(kind, loader)

        def _stop_source_service_check_watchdog(
            self, kind: str, token: int | None = None,
        ):
            return self._settings_providers_controller._stop_source_service_check_watchdog(kind, token)

        def _invalidate_load(self, kind: str):
            return self._background_requests_controller._invalidate_load(kind)

        def _request_page_data(self, index: int):
            return self._background_requests_controller._request_page_data(index)

        def _release_page_data(self, index: int):
            return self._background_requests_controller._release_page_data(index)

        def _load_completed(self, kind: str, token: int, payload: Any, error: Any):
            return self._background_completion_controller._load_completed(kind, token, payload, error)

        def _show_load_error(self, kind: str, reason: str):
            return self._background_completion_controller._show_load_error(kind, reason)

        def _request_snapshot(self, *, force: bool = False):
            return self._background_requests_controller._request_snapshot(force=force)

        def _apply_theme(self, dark: bool | None = None):
            return self._shell_theme_controller._apply_theme(dark)

        def _schedule_analysis_checkbox_rewrap(self):
            if self._analysis_checkbox_rewrap_pending:
                return
            self._analysis_checkbox_rewrap_pending = True
            QtCore.QTimer.singleShot(0, self, self._update_analysis_checkbox_wrapping)

        def _update_analysis_checkbox_wrapping(self):
            self._analysis_checkbox_rewrap_pending = False
            scroll = getattr(self, "_analysis_controls_scroll", None)
            if scroll is None or scroll.widget() is None or scroll.viewport().width() <= 0:
                return
            viewport = scroll.viewport()
            content = scroll.widget()
            modes = self._analysis_modes_layout
            container = self._analysis_modes_container
            if modes.geometry().width() > 0:
                buttons = list(self.mode_buttons.values())
                column_widths = [
                    max(
                        button.sizeHint().width()
                        for index, button in enumerate(buttons)
                        if index % 2 == column
                    )
                    for column in (0, 1)
                ]
                spacing = modes.horizontalSpacing()
                if spacing < 0:
                    spacing = modes.spacing()
                margins = modes.contentsMargins()
                two_column_width = (
                    sum(column_widths) + spacing + margins.left() + margins.right()
                )
                container_x = container.mapTo(viewport, QtCore.QPoint(0, 0)).x()
                content_x = container.mapTo(content, QtCore.QPoint(0, 0)).x()
                container_trailing_space = max(
                    0, content.width() - content_x - container.width()
                )
                grid_padding = max(0, container.width() - modes.geometry().width())
                available_mode_width = (
                    viewport.width()
                    - container_x
                    - container_trailing_space
                    - grid_padding
                )
                columns = 1 if two_column_width > available_mode_width else 2
                if columns != self._analysis_mode_columns:
                    for index, button in enumerate(buttons):
                        modes.removeWidget(button)
                        modes.addWidget(button, index // columns, index % columns)
                    self._analysis_mode_columns = columns
            for checkbox, full_text in self._analysis_checkbox_labels:
                checkbox_x = checkbox.mapTo(viewport, QtCore.QPoint(0, 0)).x()
                content_x = checkbox.mapTo(content, QtCore.QPoint(0, 0)).x()
                trailing_space = max(
                    0, content.width() - content_x - checkbox.width()
                )
                style = checkbox.style()
                reserved_width = style.pixelMetric(
                    QtWidgets.QStyle.PixelMetric.PM_IndicatorWidth, None, checkbox
                ) + style.pixelMetric(
                    QtWidgets.QStyle.PixelMetric.PM_CheckBoxLabelSpacing, None, checkbox
                )
                text_width = max(
                    1,
                    viewport.width() - checkbox_x - trailing_space - reserved_width,
                )
                metrics = checkbox.fontMetrics()
                lines = []
                line = ""
                for word in full_text.split():
                    candidate = f"{line} {word}" if line else word
                    if line and metrics.horizontalAdvance(candidate) > text_width:
                        lines.append(line)
                        line = word
                    else:
                        line = candidate
                if line:
                    lines.append(line)
                wrapped_text = "\n".join(lines)
                if checkbox.text() != wrapped_text:
                    checkbox.setText(wrapped_text)

        def _style_combo_popup(self, combo):
            return self._shell_theme_controller._style_combo_popup(combo)

        def _refresh_navigation_icons(self):
            return self._shell_theme_controller._refresh_navigation_icons()

        def _load_font_size(self) -> int:
            return self._shell_theme_controller._load_font_size()

        def _change_font_size(self, delta: int):
            return self._shell_theme_controller._change_font_size(delta)

        def eventFilter(self, watched, event):  # noqa: N802
            if (
                event.type() == QtCore.QEvent.Type.Wheel
                and isinstance(watched, (QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox))
                and watched.property("wheelGuard")
            ):
                line_edit = watched.lineEdit()
                if not (watched.hasFocus() or (line_edit is not None and line_edit.hasFocus())):
                    # Unfocused editor: leave the wheel to the scroll area.
                    event.ignore()
                    return True
            if (
                watched is getattr(self, "_settings_footer", None)
                and event.type() in (
                    QtCore.QEvent.Type.Resize,
                    QtCore.QEvent.Type.FontChange,
                    QtCore.QEvent.Type.StyleChange,
                )
            ):
                self._update_settings_footer_labels()
            search_results = getattr(self, "settings_search_results", None)
            search = getattr(self, "settings_search", None)
            if (
                watched is search
                and event.type() == QtCore.QEvent.Type.FocusIn
                and search.text().strip()
                and search_results is not None
                and search_results.isHidden()
                and self.pages.currentWidget() is getattr(self, "_settings_page", None)
            ):
                self._refresh_settings_search_results(search.text())
            if (
                search_results is not None
                and not search_results.isHidden()
                and isinstance(watched, QtWidgets.QWidget)
                and watched.window() is self
            ):
                if (
                    event.type() == QtCore.QEvent.Type.KeyPress
                    and event.key() == QtCore.Qt.Key.Key_Escape
                    and self._is_settings_search_control(watched)
                ):
                    self._hide_settings_search_results()
                    return True
                if (
                    event.type() == QtCore.QEvent.Type.MouseButtonPress
                    and not self._is_settings_search_control(watched)
                ):
                    self._hide_settings_search_results()
            if (
                watched is getattr(self, "_settings_page", None)
                or watched is getattr(self, "settings_search", None)
                or watched is getattr(self, "settings_description", None)
            ) and event.type() in (
                QtCore.QEvent.Type.Resize,
                QtCore.QEvent.Type.Move,
                QtCore.QEvent.Type.FontChange,
                QtCore.QEvent.Type.StyleChange,
                QtCore.QEvent.Type.Show,
            ):
                self._schedule_settings_search_item_sizes()
            if (
                watched is getattr(self, "_settings_page", None)
                and event.type() == QtCore.QEvent.Type.Hide
            ):
                self._hide_settings_search_results()
            if search_results is not None and watched is search_results and event.type() in (
                QtCore.QEvent.Type.Resize,
                QtCore.QEvent.Type.FontChange,
                QtCore.QEvent.Type.StyleChange,
            ):
                self._schedule_settings_search_item_sizes()
            if event.type() in (
                QtCore.QEvent.Type.Resize,
                QtCore.QEvent.Type.FontChange,
                QtCore.QEvent.Type.StyleChange,
                QtCore.QEvent.Type.Show,
            ) and isinstance(watched, QtWidgets.QLabel):
                try:
                    if watched.objectName().startswith("settingCaption"):
                        self._schedule_settings_caption_alignment()
                except RuntimeError:
                    pass
            if (
                isinstance(watched, QtWidgets.QWidget)
                and event.type() in (
                    QtCore.QEvent.Type.Resize,
                    QtCore.QEvent.Type.Move,
                )
            ):
                try:
                    if getattr(watched, "_settings_caption_alignment_watched", False):
                        self._schedule_settings_caption_alignment()
                except RuntimeError:
                    pass
            settings_scroll = getattr(self, "settings_scroll", None)
            if (
                settings_scroll is not None
                and watched is getattr(self, "_settings_scroll_viewport", None)
                and event.type() == QtCore.QEvent.Type.Resize
            ):
                self._schedule_settings_caption_alignment()
            if event.type() == QtCore.QEvent.Type.Resize and watched in getattr(self, "jury_model_buttons", {}).values():
                self._refresh_jury_model_buttons()
            if event.type() == QtCore.QEvent.Type.Resize and watched in (getattr(self, "_jury_action_role_buttons", None) or {}).values():
                self._refresh_jury_action_role_buttons()
            if (
                event.type() == QtCore.QEvent.Type.Resize
                and watched is getattr(self, "_jury_action_summary_model_button", None)
            ):
                self._refresh_ai_summary_models()
            analysis_scroll = getattr(self, "_analysis_controls_scroll", None)
            if analysis_scroll is not None:
                if (
                    watched is analysis_scroll.viewport()
                    and event.type() == QtCore.QEvent.Type.Resize
                ) or (
                    any(
                        watched is widget
                        for widget in (
                            *(checkbox for checkbox, _text in self._analysis_checkbox_labels),
                            *self.mode_buttons.values(),
                        )
                    )
                    and event.type() in (
                        QtCore.QEvent.Type.FontChange,
                        QtCore.QEvent.Type.StyleChange,
                    )
                ):
                    self._schedule_analysis_checkbox_rewrap()
            checkbox = getattr(self, "_llm_checkbox_cells", {}).get(watched)
            if checkbox is not None and event.type() in (
                QtCore.QEvent.Type.MouseButtonPress,
                QtCore.QEvent.Type.MouseButtonRelease,
            ) and event.button() == QtCore.Qt.MouseButton.LeftButton:
                if event.type() == QtCore.QEvent.Type.MouseButtonRelease:
                    checkbox.click()
                return True
            if (
                isinstance(watched, QtWidgets.QLineEdit)
                and watched.property("secretConfigured")
                and watched.isReadOnly()
                and event.type() == QtCore.QEvent.Type.MouseButtonPress
            ):
                self._begin_secret_replacement(str(watched.property("secretName")), watched)
                return True
            if watched is self.paper_drop and event.type() == QtCore.QEvent.Type.MouseButtonRelease:
                if event.button() == QtCore.Qt.MouseButton.LeftButton:
                    self._browse_paper()
                    return True
            if watched is self.paper_drop and event.type() == QtCore.QEvent.Type.KeyPress:
                if event.key() in (
                    QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter, QtCore.Qt.Key.Key_Space
                ):
                    self._browse_paper()
                    return True
            if watched is self.paper_drop and event.type() == QtCore.QEvent.Type.DragEnter:
                from core.parse.extract import supported_extensions
                urls = event.mimeData().urls()
                if (len(urls) == 1 and urls[0].isLocalFile()
                        and Path(urls[0].toLocalFile()).suffix.casefold() in supported_extensions()):
                    event.acceptProposedAction()
                    return True
            if watched is self.paper_drop and event.type() == QtCore.QEvent.Type.Drop:
                from core.parse.extract import supported_extensions
                urls = event.mimeData().urls()
                if (len(urls) == 1 and urls[0].isLocalFile()
                        and Path(urls[0].toLocalFile()).suffix.casefold() in supported_extensions()):
                    if not self._ensure_library_store_ready():
                        event.ignore()
                        return True
                    self._set_paper(urls[0].toLocalFile())
                    event.acceptProposedAction()
                    return True
            return super().eventFilter(watched, event)

        def _browse_paper(self):
            if not self._ensure_library_store_ready():
                return
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self,
                text["select_paper"],
                filter=(
                    _document_file_filter(text["manuscripts"]) + ";;" +
                    f"{text['all_files']} (*)"
                ),
            )
            if path:
                self._set_paper(path)

        def _set_paper(self, path: str):
            self._paper_path = path
            self.paper_drop.setText(Path(path).name if path else text["drop_paper"])
            if hasattr(self, "new_analysis_button"):
                self._update_run_controls()
            from .presentation.manuscript_drop import announce_manuscript
            announce_manuscript(self, path, text)

        def _new_analysis(self):
            self._invalidate_load("latest_resume")
            if (
                self._library_busy
                or self._new_analysis_reset_pending
                or self._console_controller.is_running
                or self._guided_window is not None
                or self._parse_review_host.is_kept
            ):
                return
            if self._process is not None:
                if self._stopping:
                    return
                self._new_analysis_reset_pending = True
                if not self._request_process_stop():
                    self._new_analysis_reset_pending = False
                    self._update_run_controls()
                return
            self._clear_analysis()

        def _clear_analysis(self):
            """Clear only the Analysis view; run files and History remain durable."""
            if (
                self._process is not None
            ):
                return False
            self._cancel_source_detail_next()
            if self._detail_dialog is not None:
                self._detail_dialog[0].close()
            reset_overlay = getattr(self, "_atlas_reset_source_detail_overlay", None)
            if reset_overlay is not None:
                reset_overlay()
            jury_readiness_cancelled = self._jury_readiness_request is not None
            self._jury_readiness_request = None
            self._invalidate_load("jury_readiness")
            jury_startup_cancelled = self._jury_startup_request is not None
            self._jury_startup_request = None
            self._invalidate_load("jury_startup")

            self._run_dir = None
            self._pending_new_analysis_run_dir = None
            self._invalidate_load("claim_results")
            self._claim_results = []
            self._claim_results_loaded_run = None
            self._claim_results_signature = None
            self._claim_results_request_signature = None
            self._claim_results_current_run = None
            self._last_claim_snapshot_signature = None
            self.claim_tree.clear()
            self.claim_detail_view.clear()
            self.claim_results_note.setText(text["claim_no_run"])
            self.claim_source_button.hide()
            self._new_analysis_reset_pending = False
            self._pending_finish = None
            self._auto_open_report_on_finish = True
            self._stopping = False
            self._cancel_stop_escalation()
            self._forced_stop_process = None
            self._cooldown_until = None
            self._cooldown_activity = ""
            self.cooldown_status.hide()

            if self._background_loading:
                self._source_paging.cancel()
                for kind in (
                    "snapshot", "source_page", "source_refresh",
                    "source_query", "source_query_refresh",
                ):
                    self._invalidate_load(kind)
            self._snapshot_loading_run = None
            self._snapshot_loaded_run = None
            self._next_snapshot_at = 0.0
            self._source_rows = []
            self._source_paging.reset()
            self._source_visible_count = self._page_batch_size(self.source_table)
            self._source_sort_column = None
            self._source_sort_ascending = True
            self._pending_child_source_dir = None
            self.source_search.clear()
            self.source_filter.setCurrentIndex(0)
            self.source_phase_filter.setCurrentIndex(0)
            self.source_table.setRowCount(0)
            self.source_table.clearSelection()
            self.source_table.horizontalHeader().setSortIndicator(
                -1, QtCore.Qt.SortOrder.AscendingOrder
            )
            self.source_more_button.hide()
            self.source_stack.setCurrentWidget(self.source_table)

            self._set_paper("")
            self._display_run_done = False
            self._display_references_only = None
            self._guided_fetch_available = False
            self._parse_review_available = False
            self._parse_review_pending = 0
            self._fetch_pending_count = 0
            self._fetch_pending_ref_ids: frozenset[str] = frozenset()
            self._last_phase_progress = None
            self._snapshot_failure = None
            self._set_error_state(False)
            self.phase_label.setToolTip("")
            self.phase_label.setText(text["phase_waiting"])
            self.phase_progress.setRange(0, 100)
            self.phase_progress.setValue(0)
            self.phase_progress.setFormat(text["phase_progress"])
            if getattr(self, "phase_units_label", None) is not None:
                self.phase_units_label.hide()
            self.phase_progress_percent.setText("0%")
            self.current_activity.setText(
                text["current_activity"].format(activity=text["activity_waiting"])
            )
            if jury_readiness_cancelled:
                changed = text["jury_readiness_changed"]
                self.llm_status.setText(changed)
                self.phase_label.setText(changed)
                self.current_activity.setText(
                    text["current_activity"].format(activity=changed)
                )
            elif jury_startup_cancelled:
                changed = text["jury_startup_changed"]
                self.llm_status.setText(changed)
                self.phase_label.setText(changed)
                self.current_activity.setText(
                    text["current_activity"].format(activity=changed)
                )
            self._update_run_controls()
            self._update_history_actions()
            return True

        def _selected_mode(self) -> str:
            return self._run_process_controller._selected_mode()

        def _selected_jury_level(self) -> str:
            return self._jury_startup_controller._selected_jury_level()

        def _run_commands(self):
            if not self._ensure_library_store_ready(allow_recovered=False):
                return
            if self._library_busy:
                self._console_controller.set_commands_status(
                    text["library_working"], error=True
                )
                return
            if self._process is not None:
                self._console_controller.set_commands_status(
                    text["commands_status_busy_analysis"], error=True
                )
                return
            if self._guided_window is not None:
                self._console_controller.set_commands_status(
                    text["commands_status_busy_guided"], error=True
                )
                return
            if self._console_controller.is_running:
                self._console_controller.set_commands_status(
                    text["commands_status_busy_commands"], error=True
                )
                return

            arguments, error_key = _parse_commands_arguments(
                self.commands_input.text(),
                displayed_prefix=self._commands_displayed_prefix,
            )
            if error_key is not None:
                self._console_controller.set_commands_status(
                    text[error_key], error=True
                )
                return

            try:
                command = application_argv(*arguments, source_root=resource_root())
                working_directory = (
                    user_data_root() if is_frozen() else resource_root()
                )
            except (OSError, RuntimeError, ValueError) as exc:
                self._console_controller.set_commands_status(
                    text["commands_status_start_failed"].format(reason=str(exc)),
                    error=True,
                )
                return

            process_environment = QtCore.QProcessEnvironment.systemEnvironment()
            for name in self._settings_environment_names:
                process_environment.remove(name)
            process_environment.insert("PYTHONIOENCODING", "utf-8:replace")
            self._console_controller.start_command(
                command,
                working_directory=working_directory,
                process_environment=process_environment,
            )

        def _confirm_no_jury_run(self) -> bool:
            return self._jury_startup_controller._confirm_no_jury_run()

        def _confirm_one_jury_run(self, missing_role: str) -> str:
            return self._jury_startup_controller._confirm_one_jury_run(missing_role)

        def _confirm_summary_model_run(self, reason: str) -> str:
            return self._jury_startup_controller._confirm_summary_model_run(reason)

        def _prepare_confirmation_dialog(self, dialog):
            # QMessageBox.setWindowTitle() is ignored on macOS; the custom
            # dialog frame reads the inherited QWidget title property.
            maximum_width = max(280, self.width() - 48)
            dialog.setStyleSheet(self.styleSheet())
            dialog.setFont(self.font())
            message = dialog.findChild(QtWidgets.QLabel, "qt_msgbox_label")
            if message is not None:
                message.setWordWrap(True)
                message.setMinimumWidth(0)
                message.setMaximumWidth(max(120, maximum_width - 144))
                def wrap_after_show(d=dialog, max_width=maximum_width):
                    label = d.findChild(QtWidgets.QLabel, "qt_msgbox_label")
                    layout = d.layout()
                    if label is None or layout is None:
                        return
                    label.setWordWrap(True)
                    label.setMinimumWidth(0)

                    # QMessageBox can restore its natural width in showEvent.
                    # Measure its outer overhead and fit the wrapped text to
                    # the remaining layout width instead of clipping buttons.
                    layout_width = max(0, layout.sizeHint().width())
                    dialog_width = max(d.width(), d.sizeHint().width())
                    outer_width = max(0, dialog_width - layout_width)
                    available_layout_width = max(0, max_width - outer_width)
                    current_label_width = label.maximumWidth()
                    other_layout_width = max(0, layout_width - current_label_width)
                    available_label_width = max(
                        0, available_layout_width - other_layout_width
                    )
                    if available_label_width < current_label_width:
                        label.setMaximumWidth(available_label_width)
                        d.setMinimumSize(0, 0)
                        d.setMaximumSize(max_width, 16777215)
                        layout.invalidate()
                        layout.activate()
                        d.adjustSize()
                QtCore.QTimer.singleShot(0, dialog, wrap_after_show)
            button_box = dialog.findChild(QtWidgets.QDialogButtonBox)
            if button_box is not None:
                buttons = list(dialog.buttons())
                spacing = button_box.layout().spacing() if button_box.layout() else 0
                buttons_width = sum(button.sizeHint().width() for button in buttons)
                buttons_width += max(0, len(buttons) - 1) * max(0, spacing)
                if buttons_width > max(140, maximum_width - 40):
                    button_box.setOrientation(QtCore.Qt.Orientation.Vertical)
                    button_box.setMaximumWidth(max(160, maximum_width - 64))
                    for button in buttons:
                        button.setMaximumWidth(max(160, maximum_width - 64))
            dialog.setMinimumWidth(min(520, maximum_width))
            dialog.setMaximumWidth(maximum_width)

        def _inspect_library_store(self):
            return self._library_operations_controller._inspect_library_store()

        def _queue_initial_llm_preflight(self):
            return self._jury_startup_controller._queue_initial_llm_preflight()

        def _finish_library_startup(self):
            return self._library_operations_controller._finish_library_startup()

        def _show_chrome_access_startup_notice(self):
            """Warn once per launch (macOS only) if Chrome may not reach Callimachus."""
            from .shell.chrome_access_notice import show_chrome_access_startup_notice
            return show_chrome_access_startup_notice(
                self, QtCore, QtGui, QtWidgets, text, dark=self._dark,
            )

        def _finish_startup(self):
            self._finish_library_startup()
            self._show_chrome_access_startup_notice()
            if (
                not self.isVisible()
                or source_contact_loader is None
                or settings_saver is None
            ):
                return
            settings = QtCore.QSettings("Callimachus", "Callimachus")
            if settings.value("source_contact_suppressed", False, type=bool):
                return
            try:
                contact = source_contact_loader()
            except (OSError, ValueError, RuntimeError):
                QtWidgets.QMessageBox.warning(
                    self, text["tab_settings"], text["source_contact_load_failed"],
                )
                return
            if not contact.get("has_mail"):
                from core.gui.settings.services import ask_contact

                ask_contact(self, QtCore, QtWidgets, text, settings_saver)

        def _ensure_library_store_ready(self, *, allow_recovered: bool = True) -> bool:
            return self._library_operations_controller._ensure_library_store_ready(allow_recovered=allow_recovered)

        def _start_legacy_library_recovery(
            self, action: str, expected: Any, *, destination_parent: str | None,
        ) -> bool:
            return self._library_operations_controller._start_legacy_library_recovery(action, expected, destination_parent=destination_parent)

        def _start_analysis(self):
            return self._run_process_controller._start_analysis()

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
            return self._run_process_controller._start_process(command, environment=environment, auto_open_report=auto_open_report, readiness_selection=readiness_selection, skip_jury_startup=skip_jury_startup, skip_jury_readiness=skip_jury_readiness, preserve_run_environment=preserve_run_environment)

        def _queue_jury_startup(
            self,
            command: Sequence[str],
            *,
            environment: Mapping[str, str] | None,
            auto_open_report: bool,
            readiness_selection: tuple[Mapping[str, Sequence[str]], str] | None,
            summary_config: Mapping[str, Any] | None,
        ):
            return self._jury_startup_controller._queue_jury_startup(command, environment=environment, auto_open_report=auto_open_report, readiness_selection=readiness_selection, summary_config=summary_config)

        def _complete_jury_startup(self, payload, error):
            return self._jury_startup_controller._complete_jury_startup(payload, error)

        def _complete_jury_readiness(self, payload, error):
            return self._jury_startup_controller._complete_jury_readiness(payload, error)

        def _after_jury_readiness(
            self,
            command: Sequence[str],
            *,
            environment: Mapping[str, str] | None,
            auto_open_report: bool,
            preserve_run_environment: bool = False,
            summary_config: Mapping[str, Any] | None = None,
        ):
            return self._jury_startup_controller._after_jury_readiness(command, environment=environment, auto_open_report=auto_open_report, preserve_run_environment=preserve_run_environment, summary_config=summary_config)


        def _launch_process(
            self,
            command: Sequence[str],
            *,
            environment: Mapping[str, str] | None = None,
            auto_open_report: bool = True,
            preserve_run_environment: bool = False,
            summary_config: Mapping[str, Any] | None = None,
        ):
            return self._run_process_controller._launch_process(command, environment=environment, auto_open_report=auto_open_report, preserve_run_environment=preserve_run_environment, summary_config=summary_config)

        def _command_with_manual_policy(self, command: Sequence[str]) -> list[str]:
            return self._run_process_controller._command_with_manual_policy(command)

        def _on_process_error(self, error):
            return self._run_process_controller._on_process_error(error)

        def _cancel_stop_escalation(self):
            return self._run_resume_controller._cancel_stop_escalation()

        def _schedule_stop_escalation(self, process):
            return self._run_resume_controller._schedule_stop_escalation(process)

        def _escalate_stop(self, process, timer):
            return self._run_resume_controller._escalate_stop(process, timer)

        def _advance_spinner(self):
            return self._run_progress_controller._advance_spinner()

        def _get_network_permissions_store(self):
            from .network_permissions import PermissionStore
            if self._network_permissions_store is None:
                settings = QtCore.QSettings("Callimachus", "Callimachus")
                def save(value):
                    # QSettings reports its first error; use a fresh instance so
                    # a corrected storage failure can be retried successfully.
                    current_settings = QtCore.QSettings("Callimachus", "Callimachus")
                    current_settings.setValue("network_permissions", value)
                    current_settings.sync()
                    if current_settings.status() != QtCore.QSettings.Status.NoError:
                        raise OSError("network permissions could not be saved")
                self._network_permissions_store = PermissionStore(
                    lambda: settings.value("network_permissions", "[]"), save,
                )
            return self._network_permissions_store

        def _ask_network_permission(self, scope):
            from .network_permissions import ask_permission
            return ask_permission(self, QtWidgets, scope, language=language)

        def _network_permission_error(self, _message):
            QtWidgets.QMessageBox.warning(
                self, "Rete" if language.startswith("it") else "Network",
                "Impossibile salvare o applicare l’autorizzazione. Connessione non consentita."
                if language.startswith("it") else
                "The permission could not be saved or applied. The connection was denied.",
            )

        def _manage_network_permissions(self):
            from .network_permissions import manage_permissions
            try:
                manage_permissions(
                    self, QtWidgets, self._get_network_permissions_store(), language=language,
                )
            except Exception:
                QtWidgets.QMessageBox.warning(
                    self, "Rete" if language.startswith("it") else "Network",
                    "Impossibile salvare le autorizzazioni di rete." if language.startswith("it")
                    else "Network permissions could not be saved.",
                )

        def _read_output(self, *, stream: str | None = None, final: bool = False):
            if self._process is None:
                return
            if not all(callable(getattr(self._process, name, None)) for name in (
                "readAllStandardOutput", "readAllStandardError"
            )):
                return
            # Terminal output is diagnostic only: durable snapshots own phase/progress.
            stdout = (
                bytes(self._process.readAllStandardOutput())
                if stream in (None, "stdout") else b""
            )
            stderr = (
                bytes(self._process.readAllStandardError())
                if stream in (None, "stderr") else b""
            )
            stdout_decoder = self._analysis_stdout_decoder
            stderr_decoder = self._analysis_stderr_decoder
            stdout_text = stdout_decoder.decode(stdout, final=final) if stdout_decoder else ""
            stderr_text = stderr_decoder.decode(stderr, final=final) if stderr_decoder else ""
            controller = self._network_consent_controller
            if controller is not None:
                stderr_text = controller.feed(stderr_text)
                if final:
                    stderr_text += controller.flush()
                    self._network_consent_controller = None
            payload = (stdout_text + stderr_text).encode("utf-8")
            for line in payload.decode("utf-8", errors="replace").splitlines():
                seconds = _cooldown_seconds(line)
                if seconds is not None:
                    self._cooldown_until = time.monotonic() + seconds
                    self._cooldown_activity = _cooldown_activity(line, text)
                excluded_model = _rate_limit_excluded_model(line)
                if excluded_model is not None:
                    self.statusBar().showMessage(
                        text["provider_model_excluded"].format(model=excluded_model),
                        20000,
                    )
                _announce_credential_rejected(line, text, self.statusBar().showMessage)
                stop = _provider_rate_limit_stop(line)
                if stop is not None:
                    self._provider_rate_limit_retry = stop
                self._manuscript_refusal = (
                    _two_numbered_lists_stop(line, text)
                    or _pandoc_keys_stop(line, text)
                    or _web_search_key_stop(line, text) or self._manuscript_refusal
                )
                summary_reason = _ai_summary_unavailable_reason(line)
                if summary_reason is not None:
                    self._summary_unavailable_reason = summary_reason or text.get(
                        "ai_summary_post_run_cancelled_reason", "generation was cancelled",
                    )
                    self._summary_unavailable_run_dir = self._run_dir
            self._update_cooldown_status()
            _announce_rejected_search_keys(stderr_text, text, self.statusBar().showMessage, self._rejected_search_keys)
            activity = _safe_activity_text(payload)
            if activity:
                self.current_activity.setText(
                    text["current_activity"].format(activity=activity)
                )
            if final:
                self._analysis_stdout_decoder = None
                self._analysis_stderr_decoder = None
            if stdout_text:
                self._console_controller.append_output(stdout_text)
            if stderr_text:
                self._console_controller.append_output(stderr_text)

        def _update_cooldown_status(self):
            return self._run_progress_controller._update_cooldown_status()

        def _on_process_finished(self, exit_code: int, _exit_status):
            return self._run_process_controller._on_process_finished(exit_code, _exit_status)

        def _finish_process_after_snapshot(
            self, snapshot, exit_code: int, _exit_status, forced_stop: bool,
            auto_open_report: bool,
        ):
            return self._run_process_controller._finish_process_after_snapshot(snapshot, exit_code, _exit_status, forced_stop, auto_open_report)

        def _show_phase_activity(self):
            return self._run_progress_controller._show_phase_activity()

        def _set_error_state(self, enabled: bool, *, warning: bool = False):
            return self._run_progress_controller._set_error_state(enabled, warning=warning)

        def _refresh_snapshot(self):
            return self._run_progress_controller._refresh_snapshot()

        def _apply_snapshot(self, snapshot: Mapping[str, Any]):
            return self._run_progress_controller._apply_snapshot(snapshot)

        def _latest_resumable_row(self):
            return self._run_resume_controller._latest_resumable_row()

        def _latest_resume_state(self):
            return self._run_resume_controller._latest_resume_state()

        def _update_run_controls(self):
            return self._run_progress_controller._update_run_controls()

        def _parse_pause_banner_active(self) -> bool:
            return self._run_progress_controller._parse_pause_banner_active()

        def _fetch_pause_banner_active(self) -> bool:
            return self._run_progress_controller._fetch_pause_banner_active()

        def _current_run_exportable(self) -> bool:
            return self._report_open_controller._current_run_exportable()

        def _current_report_path(self) -> str | None:
            return self._report_open_controller._current_report_path()

        def _open_report_path(self, run_dir: str, canonical_path: str):
            return self._report_open_controller._open_report_path(run_dir, canonical_path)

        def _ai_summary_enabled(self, run_dir: str) -> bool | None:
            return self._report_open_controller._ai_summary_enabled(run_dir)

        def _summary_in_progress(self) -> bool:
            return self._report_open_controller._summary_in_progress()

        def _set_ai_summary_notice(self, message: str, kind: str, *, visible: bool = True):
            return self._ai_summary_notice_controller._set_ai_summary_notice(message, kind, visible=visible)

        def _refresh_ai_summary_notice_theme(self):
            return self._ai_summary_notice_controller._refresh_ai_summary_notice_theme()

        def _apply_semantic_notice_theme(self, frame, icon_label, label, kind: str, icon_key: str):
            return self._ai_summary_notice_controller._apply_semantic_notice_theme(frame, icon_label, label, kind, icon_key)



        def _refresh_ai_summary_controls(self, *, active: bool = False):
            return self._ai_summary_notice_controller._refresh_ai_summary_controls(active=active)

        def _regenerate_ai_summary(self):
            return self._ai_summary_generation_controller._regenerate_ai_summary()

        def _finish_ai_summary_generation(self, process, run_dir: str, succeeded: bool):
            return self._ai_summary_generation_controller._finish_ai_summary_generation(process, run_dir, succeeded)

        def _previous_report_path(self) -> str | None:
            return self._report_open_controller._previous_report_path()

        def _open_current_report(self):
            return self._report_open_controller._open_current_report()

        def _export_current_report(self):
            return self._report_export_controller._export_current_report()

        def _export_report_for_run(self, run_dir: str, *, historical: bool = False):
            return self._report_export_controller._export_report_for_run(run_dir, historical=historical)

        def _show_report_export_progress(self, *, title: str | None = None):
            return self._report_export_controller._show_report_export_progress(title=title)

        def _cancel_report_export(self):
            return self._report_export_controller._cancel_report_export()

        def _report_export_completed(self, path: Any, error: Any):
            return self._report_export_controller._report_export_completed(path, error)

        def _open_path(self, path: str):
            return self._report_open_controller._open_path(path)

        def _skip_pending_manual_tasks(self, run_dir: str | None) -> bool:
            return self._run_resume_controller._skip_pending_manual_tasks(run_dir)

        def _resume_environment(
            self, run_dir: str, environment: Mapping[str, str],
        ) -> dict[str, str]:
            return self._run_resume_controller._resume_environment(run_dir, environment)

        def _resume_after_manual_skip(self, run_dir: str | None):
            return self._run_resume_controller._resume_after_manual_skip(run_dir)

        def _balance_run_button_geometry(self):
            return self._run_progress_controller._balance_run_button_geometry()

        def _resume_latest_or_stop(self):
            return self._run_resume_controller._resume_latest_or_stop()

        def _request_process_stop(self) -> bool:
            return self._run_resume_controller._request_process_stop()

        def _resume_run_row(self, row: Mapping[str, Any]):
            return self._run_resume_controller._resume_run_row(row)

        def _set_llm_preflight_status(self, state: str, *, providers: int = 0, models: int = 0):
            return self._jury_startup_controller._set_llm_preflight_status(state, providers=providers, models=models)

        def _start_llm_preflight(self):
            return self._jury_startup_controller._start_llm_preflight()

        def _provider_catalog_error(self, catalog: Mapping[str, Any]) -> str:
            return self._jury_startup_controller._provider_catalog_error(catalog)

        def _llm_preflight_provider_summary(self, result: Mapping[str, Any]) -> str:
            return self._jury_startup_controller._llm_preflight_provider_summary(result)

        def _llm_provider_name(self, provider_id: str) -> str:
            return self._jury_startup_controller._llm_provider_name(provider_id)

        def _provider_status_text(self, provider_id: str) -> str:
            return self._jury_startup_controller._provider_status_text(provider_id)

        def _update_provider_check_controls(self, provider_id: str):
            return self._jury_checks_controller._update_provider_check_controls(provider_id)

        def _add_provider_check_control(self, form, parent, provider_id: str):
            return self._jury_checks_controller._add_provider_check_control(form, parent, provider_id)

        def _provider_check_updates(self, provider_id: str) -> dict[str, str]:
            return self._jury_checks_controller._provider_check_updates(provider_id)

        def _provider_check_inputs_snapshot(
            self, provider_id: str,
        ) -> tuple[tuple[str, str], ...]:
            return self._jury_checks_controller._provider_check_inputs_snapshot(provider_id)

        def _start_provider_check(self, provider_id: str):
            return self._jury_checks_controller._start_provider_check(provider_id)

        def _apply_llm_preflight(self, payload: Any, error: Any):
            return self._jury_startup_controller._apply_llm_preflight(payload, error)

        def _record_provider_catalog(
            self, provider_id: str, catalog: Mapping[str, Any], *, source: str,
        ):
            return self._jury_startup_controller._record_provider_catalog(provider_id, catalog, source=source)

        def _record_native_summary_failure(
            self, provider_id: str, result: Mapping[str, Any], message: str,
            *, action: str = "inspect",
        ):
            return self._ai_summary_generation_controller._record_native_summary_failure(provider_id, result, message, action=action)

        def _refresh_provider_model_editors(self, provider_id: str):
            return self._jury_checks_controller._refresh_provider_model_editors(provider_id)

        def _apply_provider_check(self, provider_id: str, payload: Any, error: Any):
            return self._jury_checks_controller._apply_provider_check(provider_id, payload, error)

        def _mark_provider_check_updates_saved(self, updates: Mapping[str, str]):
            return self._jury_checks_controller._mark_provider_check_updates_saved(updates)

        def _show_provider_check_warning(
            self,
            message: str,
            *,
            open_llm_role: str | None = None,
            open_llm_failure: tuple[str, str] | None = None,
        ):
            return self._jury_checks_controller._show_provider_check_warning(message, open_llm_role=open_llm_role, open_llm_failure=open_llm_failure)

        def _invalidate_provider_catalog_for_setting(self, name: str):
            return self._jury_checks_controller._invalidate_provider_catalog_for_setting(name)

        def _refresh_llm_choices(self):
            return self._jury_roles_controller._refresh_llm_choices()

        def _refresh_jury_model_buttons(self):
            return self._jury_picker_controller._refresh_jury_model_buttons()

        def _refresh_jury_action_role_buttons(self):
            return self._jury_picker_controller._refresh_jury_action_role_buttons()

        def _queue_local_cli_check(self, provider: str):
            return self._jury_checks_controller._queue_local_cli_check(provider)

        def _queue_selected_local_cli_checks(self):
            return self._jury_checks_controller._queue_selected_local_cli_checks()

        def _invalidate_local_cli_check(self, provider: str):
            return self._jury_checks_controller._invalidate_local_cli_check(provider)

        def _complete_local_cli_check(
            self, provider: str, token: int, payload: Any, error: Any,
        ):
            return self._jury_checks_controller._complete_local_cli_check(provider, token, payload, error)

        def _clear_missing_cli_models(self, provider: str) -> tuple[int, bool]:
            return self._jury_checks_controller._clear_missing_cli_models(provider)

        def _set_jury_picker_parent(self, parent):
            return self._jury_picker_controller._set_jury_picker_parent(parent)

        def _show_jury_models(
            self, role: str, *, modal_parent=None, summary_mode: bool = False,
        ):
            return self._jury_picker_controller._show_jury_models(role, modal_parent=modal_parent, summary_mode=summary_mode)

        def _finish_initial_jury1_session(self, *_args):
            return self._jury_picker_controller._finish_initial_jury1_session(*_args)

        def _mirror_initial_jury1_toggle(self, selector: str, checked: bool):
            return self._jury_picker_controller._mirror_initial_jury1_toggle(selector, checked)

        def _restore_jury_picker_parent(self, *_args):
            return self._jury_picker_controller._restore_jury_picker_parent(*_args)

        def _jury_picker_provider(self):
            return self._jury_picker_controller._jury_picker_provider()

        def _refresh_jury_picker_check(self, *_args):
            return self._jury_picker_controller._refresh_jury_picker_check(*_args)

        def _check_jury_models(self):
            return self._jury_picker_controller._check_jury_models()

        def _load_llm_role_preferences(self) -> dict[str, set[str]] | None:
            return self._jury_roles_controller._load_llm_role_preferences()

        def _save_llm_role_preferences(self) -> bool:
            return self._jury_roles_controller._save_llm_role_preferences()

        def _record_unsaved_llm_overlay(self, overlay_saved: bool) -> None:
            return self._jury_roles_controller._record_unsaved_llm_overlay(overlay_saved)

        def _unsaved_llm_overlay_selectors(self) -> set[str]:
            return self._jury_roles_controller._unsaved_llm_overlay_selectors()

        def _set_llm_role_selection(
            self, selected: Mapping[str, Sequence[str]], *, last_selected=None,
        ):
            return self._jury_roles_controller._set_llm_role_selection(selected, last_selected=last_selected)

        def _begin_jury_action_selection(self):
            return self._jury_picker_controller._begin_jury_action_selection()

        def _finish_jury_action_selection(
            self, *, confirmed: bool, preview: Mapping[str, Any] | None = None,
        ) -> bool:
            return self._jury_picker_controller._finish_jury_action_selection(confirmed=confirmed, preview=preview)

        def _restore_jury_action_selection(self, transaction):
            return self._jury_picker_controller._restore_jury_action_selection(transaction)

        def _llm_checkbox_cell(self, checkbox):
            return self._jury_roles_controller._llm_checkbox_cell(checkbox)

        def _normalize_single_active_model(self):
            return self._jury_roles_controller._normalize_single_active_model()

        def _on_llm_role_toggled(self, selector: str, checked: bool, role: str):
            return self._jury_roles_controller._on_llm_role_toggled(selector, checked, role)

        def _selected_llm_roles(self) -> dict[str, list[str]]:
            return self._jury_roles_controller._selected_llm_roles()

        def _save_ai_summary_preference(self, *_args):
            return self._ai_summary_notice_controller._save_ai_summary_preference(*_args)

        def _set_ai_summary_selector(self, selector: str):
            return self._ai_summary_notice_controller._set_ai_summary_selector(selector)

        def _summary_catalog_pending_for(self, selector: str) -> bool:
            return self._ai_summary_generation_controller._summary_catalog_pending_for(selector)

        def _verify_action_summary_selector_eligible(self, selector: str) -> bool:
            return self._ai_summary_generation_controller._verify_action_summary_selector_eligible(selector)

        def _summary_unavailable_notice(self, selector: str) -> str:
            return self._ai_summary_notice_controller._summary_unavailable_notice(selector)

        def _cancel_pending_jury_summary_acceptance(self, dialog=None):
            return self._ai_summary_generation_controller._cancel_pending_jury_summary_acceptance(dialog)

        def _resolve_pending_jury_action_summary(self):
            return self._ai_summary_generation_controller._resolve_pending_jury_action_summary()

        def _on_ai_summary_selection_toggled(self, selector: str, checked: bool):
            return self._ai_summary_notice_controller._on_ai_summary_selection_toggled(selector, checked)

        def _show_ai_summary_chooser(self):
            return self._ai_summary_notice_controller._show_ai_summary_chooser()

        def _configured_ai_summary_options(self):
            return self._ai_summary_generation_controller._configured_ai_summary_options()

        def _ai_summary_selection_state(
            self, selector: str, *, eligible_selectors=None,
        ) -> str:
            return self._ai_summary_notice_controller._ai_summary_selection_state(selector, eligible_selectors=eligible_selectors)

        def _ai_summary_selection_label(
            self, selector: str, *, eligible_options=None,
        ) -> str:
            return self._ai_summary_notice_controller._ai_summary_selection_label(selector, eligible_options=eligible_options)

        def _summary_model_catalog_is_loading(self) -> bool:
            return self._ai_summary_generation_controller._summary_model_catalog_is_loading()

        def _refresh_ai_summary_models(self):
            return self._ai_summary_generation_controller._refresh_ai_summary_models()

        def _selected_llm_preview(self, roles=None, level=None):
            return self._jury_roles_controller._selected_llm_preview(roles, level)

        def _persist_selected_llm_overlay(self, preview: Mapping[str, Any]) -> bool:
            return self._jury_roles_controller._persist_selected_llm_overlay(preview)

        def _refresh_llm_status(self, *_args, preview=None):
            return self._jury_startup_controller._refresh_llm_status(*_args, preview=preview)

        def set_run_dir(self, run_dir: str):
            """Attach an existing run for display or history-driven resume."""
            self._pending_new_analysis_run_dir = None
            run_changed = run_dir != self._run_dir
            if run_changed:
                self._guided_auto_opened_run = None
                self._invalidate_load("claim_results")
                self._claim_results = []
                self._claim_results_loaded_run = None
                self._claim_results_signature = None
                self._claim_results_request_signature = None
                self._claim_results_current_run = None
                self._last_claim_snapshot_signature = None
                self._render_claim_results()
            if (
                self._pending_child_source_dir
                and self._pending_child_source_dir != run_dir
            ):
                self._pending_child_source_dir = None
            self._cancel_source_detail_next()
            self._display_run_done = False
            self._display_references_only = None
            if self._detail_dialog is not None:
                self._detail_dialog[0].close()
            if self._background_loading:
                self._source_paging.cancel()
                self._invalidate_load("snapshot")
                self._snapshot_loading_run = None
                self._snapshot_loaded_run = None
                self._invalidate_load("source_page")
                self._invalidate_load("source_refresh")
                self._invalidate_load("source_query")
                self._invalidate_load("source_query_refresh")
                self._source_paging.release_page_data()
                self._next_snapshot_at = 0.0
                self._source_rows = []
                self.source_table.setRowCount(0)
                self.source_stack.setCurrentIndex(1)
                self._display_run_done = False
            self._run_dir = run_dir
            self._source_paging.run_changed(run_dir)
            self._guided_fetch_available = False
            self._parse_review_available = False
            self._parse_review_pending = 0
            self._fetch_pending_count = 0
            self._fetch_pending_ref_ids: frozenset[str] = frozenset()
            self._set_error_state(False)
            if self._snapshot_failure is not None or (run_changed and self._process is None):
                # What the window says of how a process ended belongs to its own run.
                self._snapshot_failure = None
                self.phase_label.setToolTip("")
                self.current_activity.setText(
                    text["current_activity"].format(activity=text["activity_waiting"])
                )
            if self._background_loading:
                self._request_snapshot(force=True)
                if self._source_page_mode:
                    if self._source_query_active():
                        self._request_source_query()
                    else:
                        self._request_source_page()
            else:
                self._refresh_snapshot()
            if run_changed and self.analysis_results_pages.currentIndex() == 1:
                self._request_claim_results()

        def _sort_sources(self, column: int):
            return self._sources_loading_controller._sort_sources(column)

        def _analysis_results_tab_changed(self, index: int):
            return self._sources_loading_controller._analysis_results_tab_changed(index)

        def _request_claim_results(self, *, force: bool = False):
            return self._sources_loading_controller._request_claim_results(force=force)

        def _apply_claim_results(self, payload, run_dir: str, signature):
            return self._sources_loading_controller._apply_claim_results(payload, run_dir, signature)

        def _claim_operational_label(self, pair):
            return self._sources_claims_controller._claim_operational_label(pair)

        def _claim_outcome_label(self, pair):
            return self._sources_claims_controller._claim_outcome_label(pair)

        def _render_claim_results(self, *_args):
            return self._sources_claims_controller._render_claim_results(*_args)

        def _show_claim_result_selection(self):
            return self._sources_claims_controller._show_claim_result_selection()

        def _set_claim_disclosure(self, kind: str, visible: bool):
            return self._sources_claims_controller._set_claim_disclosure(kind, visible)

        def _open_claim_source(self):
            return self._sources_claims_controller._open_claim_source()

        def _render_sources(self):
            return self._sources_table_controller._render_sources()

        def _source_outcome_cell(self, row):
            return self._sources_table_controller._source_outcome_cell(row)

        @staticmethod
        def _source_resolve_state(row):
            return source_resolve_state(row)

        def _render_source_summary(self, view, row):
            return self._sources_table_controller._render_source_summary(view, row)

        def _sync_source_detail_heading_alignment(self, header):
            return self._sources_table_controller._sync_source_detail_heading_alignment(header)

        def _connect_source_summary_links(self, view, row):
            return self._sources_table_controller._connect_source_summary_links(view, row)

        def _toggle_source_summary_verdict(self, view, row, url):
            return self._sources_details_controller._toggle_source_summary_verdict(view, row, url)

        def _source_detail_navigation_signature(self):
            return self._sources_details_controller._source_detail_navigation_signature()

        def _source_detail_has_more(self):
            return self._sources_details_controller._source_detail_has_more()

        def _source_detail_row_index(self, ref_id):
            return self._sources_details_controller._source_detail_row_index(ref_id)

        def _update_source_detail_navigation(self):
            return self._sources_details_controller._update_source_detail_navigation()

        def _cancel_source_detail_next(self):
            return self._sources_details_controller._cancel_source_detail_next()

        def _source_detail_back(self):
            return self._sources_details_controller._source_detail_back()

        def _show_next_source_detail(self):
            return self._sources_details_controller._show_next_source_detail()

        def _continue_source_detail_next(self):
            return self._sources_details_controller._continue_source_detail_next()

        def _split_selected_source(self):
            return self._sources_details_controller._split_selected_source()

        def _open_source_correction(self, run_dir, ref_id, *, origin_kind="source_inventory", origin_task_id=None):
            return self._sources_details_controller._open_source_correction(run_dir, ref_id, origin_kind=origin_kind, origin_task_id=origin_task_id)

        def _submit_source_correction(self, run_dir, target, request):
            return self._sources_details_controller._submit_source_correction(run_dir, target, request)

        def _send_source_correction(self, process):
            return self._sources_details_controller._send_source_correction(process)

        def _source_correction_acknowledged(self, result):
            return self._sources_details_controller._source_correction_acknowledged(result)

        def _show_source_details(self, row: int, _column: int):
            return self._sources_details_controller._show_source_details(row, _column)

        def _refresh_static_tabs(self):
            return self._shell_theme_controller._refresh_static_tabs()

        def _apply_history_rows(self, rows):
            return self._history_page_controller._apply_history_rows(rows)

        def _apply_cache_rows(self, cache_payload):
            return self._library_page_controller._apply_cache_rows(cache_payload)

        def _apply_settings_payload(self, settings_payload):
            return self._settings_preferences_controller._apply_settings_payload(settings_payload)

        def _request_page(self, index: int):
            return self._background_requests_controller._request_page(index)

        def _settings_category(self, row: Mapping[str, Any]) -> str:
            return self._settings_page_controller._settings_category(row)

        def _build_settings_search_index(self):
            return self._settings_search_controller._build_settings_search_index()

        def _settings_search_page_changed(self, index):
            return self._settings_search_controller._settings_search_page_changed(index)

        def _hide_settings_search_results(self):
            return self._settings_search_controller._hide_settings_search_results()

        def _show_settings_search_results(self):
            return self._settings_search_controller._show_settings_search_results()

        def _is_settings_search_control(self, widget):
            return self._settings_search_controller._is_settings_search_control(widget)

        def _refresh_settings_search_results(self, query=None):
            return self._settings_search_controller._refresh_settings_search_results(query)

        def _schedule_settings_search_item_sizes(self):
            return self._settings_search_controller._schedule_settings_search_item_sizes()

        def _resize_settings_search_items(self):
            return self._settings_search_controller._resize_settings_search_items()

        def _reflow_settings_header(self):
            return self._settings_search_controller._reflow_settings_header()

        def _activate_first_settings_search_result(self):
            return self._settings_search_controller._activate_first_settings_search_result()

        def _activate_settings_search_item(self, item, *_args):
            return self._settings_search_controller._activate_settings_search_item(item, *_args)

        def _focus_settings_search_target(self, category, name):
            return self._settings_search_controller._focus_settings_search_target(category, name)

        def _schedule_settings_search_reveal(self, *_args):
            return self._settings_search_controller._schedule_settings_search_reveal(*_args)

        def _settings_search_scroll_value_changed(self, value):
            return self._settings_search_controller._settings_search_scroll_value_changed(value)

        def _reveal_focused_settings_search_target(self):
            return self._settings_search_controller._reveal_focused_settings_search_target()

        def _reveal_settings_search_control(self, scroll, target):
            return self._settings_search_controller._reveal_settings_search_control(scroll, target)

        def _focus_jury_search_target(self, provider, name):
            return self._jury_picker_controller._focus_jury_search_target(provider, name)

        def _render_settings(self, settings):
            return self._settings_page_controller._render_settings(settings)

        def _select_settings_category(self, index: int):
            return self._settings_page_controller._select_settings_category(index)

        def _settings_categories_key(self, index: int) -> str:
            return self._settings_page_controller._settings_categories_key(index)

        def _render_settings_category(self, category: str):
            return self._settings_page_controller._render_settings_category(category)

        def _settings_caption_control(self, field):
            return self._settings_editors_controller._settings_caption_control(field)

        def _watch_settings_caption_geometry(self, widget):
            return self._settings_editors_controller._watch_settings_caption_geometry(widget)

        def _align_settings_caption(self, label, field):
            return self._settings_editors_controller._align_settings_caption(label, field)

        def _schedule_settings_caption_alignment(self):
            return self._settings_editors_controller._schedule_settings_caption_alignment()

        def _align_settings_caption_columns(self):
            return self._settings_editors_controller._align_settings_caption_columns()


        def _add_signing_key_settings(self):
            return self._settings_providers_controller._add_signing_key_settings()

        def _add_personalization_settings(self):
            return self._settings_preferences_controller._add_personalization_settings()

        def _add_search_settings(self):
            return self._settings_preferences_controller._add_search_settings()

        def _add_settings_transfer_controls(self):
            return self._settings_preferences_controller._add_settings_transfer_controls()

        def _transfer_settings(self, action):
            return self._settings_preferences_controller._transfer_settings(action)

        def _queue_settings_operation(self, action, payload):
            return self._settings_preferences_controller._queue_settings_operation(action, payload)

        def _apply_transferred_preferences(self, values, *, reset):
            return self._settings_preferences_controller._apply_transferred_preferences(values, reset=reset)

        def _set_console_enabled(self, enabled):
            return self._settings_preferences_controller._set_console_enabled(enabled)

        def _update_settings_footer_labels(self):
            return self._settings_page_controller._update_settings_footer_labels()


        @staticmethod
        def _clear_layout(layout):
            while layout.count():
                item = layout.takeAt(0)
                if item.widget() is not None:
                    item.widget().hide()
                    item.widget().deleteLater()
                elif item.layout() is not None:
                    DesktopWindow._clear_layout(item.layout())
                    item.layout().deleteLater()
            layout.deleteLater()

        def _add_setting_row(self, form, name: str, label_text: str, help_text: str, field, note):
            return self._settings_editors_controller._add_setting_row(form, name, label_text, help_text, field, note)

        def _add_setting_editor(self, form, parent, row: Mapping[str, Any]):
            return self._settings_editors_controller._add_setting_editor(form, parent, row)

        def _context_pair(self, form) -> dict:
            return self._settings_editors_controller._context_pair(form)

        def _context_limit_value(self) -> str:
            return self._settings_editors_controller._context_limit_value()

        def _context_profile_value(self) -> str:
            return self._settings_editors_controller._context_profile_value()

        def _build_context_profile_editor(self, field, form):
            return self._settings_editors_controller._build_context_profile_editor(field, form)

        def _build_context_limit_editor(self, field, layout, form):
            return self._settings_editors_controller._build_context_limit_editor(field, layout, form)

        def _update_context_limit_tokens(self, editor) -> None:
            return self._settings_editors_controller._update_context_limit_tokens(editor)

        def _register_context_limit_row(self, form, name, editor, row_widget) -> None:
            return self._settings_editors_controller._register_context_limit_row(form, name, editor, row_widget)

        def _sync_context_limit_row(self, form) -> None:
            return self._settings_editors_controller._sync_context_limit_row(form)

        def _context_profile_changed(self, form, combo) -> None:
            return self._settings_editors_controller._context_profile_changed(form, combo)

        def _attach_api_key_action(self, name, editor, provider):
            return self._settings_providers_controller._attach_api_key_action(name, editor, provider)

        def _fail_source_service_check(self, name: str, message: str):
            return self._settings_providers_controller._fail_source_service_check(name, message)

        def _expire_source_service_check(self, name: str, kind: str, token: int):
            return self._settings_providers_controller._expire_source_service_check(name, kind, token)

        def _start_source_service_check(self, name: str):
            return self._settings_providers_controller._start_source_service_check(name)

        def _refresh_api_key_actions(self):
            return self._settings_providers_controller._refresh_api_key_actions()

        def _setting_status(self, row: Mapping[str, Any]) -> str:
            return self._settings_editors_controller._setting_status(row)

        def _begin_secret_replacement(self, name, editor):
            return self._settings_providers_controller._begin_secret_replacement(name, editor)

        def _stage_secret(self, name: str, value: str):
            return self._settings_providers_controller._stage_secret(name, value)

        def _restore_empty_secret(self, name, editor):
            return self._settings_providers_controller._restore_empty_secret(name, editor)

        def _signing_key_action_state(self) -> str:
            return self._settings_providers_controller._signing_key_action_state()

        def _refresh_signing_key_controls(self):
            return self._settings_providers_controller._refresh_signing_key_controls()

        def _generate_signing_key(self):
            return self._settings_providers_controller._generate_signing_key()

        def _stage_setting(self, name: str, value: str):
            return self._settings_preferences_controller._stage_setting(name, value)

        def _save_settings(self) -> bool:
            return self._settings_preferences_controller._save_settings()

        def _discard_settings(self):
            return self._settings_preferences_controller._discard_settings()

        def _confirm_settings_changes(self, *, exiting=False) -> str:
            return self._settings_preferences_controller._confirm_settings_changes(exiting=exiting)

        def _confirm_unsaved_changes(self, parent, question, save_label) -> str:
            return self._settings_preferences_controller._confirm_unsaved_changes(
                parent, question, save_label,
            )

        def _language_selector(self, parent):
            return self._settings_preferences_controller._language_selector(parent)

        def _change_language(self, language):
            return self._settings_preferences_controller._change_language(language)

        def _render_documentation(self, documents):
            return self._docs_panel_controller._render_documentation(documents)

        def _show_privacy_policy(self):
            return self._docs_panel_controller._show_privacy_policy()

        def _select_privacy_document(self):
            return self._docs_panel_controller._select_privacy_document()

        def _report_ai_content(self):
            return self._docs_panel_controller._report_ai_content()

        def _navigate_documentation(self, item, _previous=None):
            return self._docs_panel_controller._navigate_documentation(item, _previous)

        def _display_documentation(self, path, anchor=""):
            return self._docs_panel_controller._display_documentation(path, anchor)

        def _format_documentation_document(self):
            return self._docs_panel_controller._format_documentation_document()

        def _open_doc_link(self, url):
            return self._docs_panel_controller._open_doc_link(url)

        def _render_cache(self):
            return self._library_page_controller._render_cache()

        def _refresh_collection_presentation(self):
            return self._shell_theme_controller._refresh_collection_presentation()

        def _selected_row(self, table):
            return self._history_page_controller._selected_row(table)

        def _checked_history_rows(self) -> list[Mapping[str, Any]]:
            return self._history_page_controller._checked_history_rows()

        def _single_history_action_row(self):
            return self._history_page_controller._single_history_action_row()

        def _history_item_changed(self, item):
            return self._history_page_controller._history_item_changed(item)

        def _remember_history_checkbox_state(self, table_row: int, column: int):
            return self._history_page_controller._remember_history_checkbox_state(table_row, column)

        def _toggle_history_checkbox_cell(self, table_row: int, column: int):
            return self._history_page_controller._toggle_history_checkbox_cell(table_row, column)

        def _set_all_history_checked(self, state):
            return self._history_page_controller._set_all_history_checked(state)

        def _sync_history_select_all(self):
            return self._history_page_controller._sync_history_select_all()

        @staticmethod
        def _cache_row_key(row: Mapping[str, Any]) -> str:
            return cache_row_key(row)

        def _checked_cache_rows(self) -> list[Mapping[str, Any]]:
            return self._library_page_controller._checked_cache_rows()

        def _cache_delete_targets(self) -> list[Mapping[str, Any]]:
            return self._library_page_controller._cache_delete_targets()

        def _cache_item_changed(self, item):
            return self._library_page_controller._cache_item_changed(item)

        def _remember_cache_checkbox_state(self, table_row: int, column: int):
            return self._library_page_controller._remember_cache_checkbox_state(table_row, column)

        def _toggle_cache_checkbox_cell(self, table_row: int, column: int):
            return self._library_page_controller._toggle_cache_checkbox_cell(table_row, column)

        def _set_all_cache_checked(self, state):
            return self._library_page_controller._set_all_cache_checked(state)

        def _sync_cache_select_all(self):
            return self._library_page_controller._sync_cache_select_all()

        @staticmethod
        def _history_row_is_selectable(row: Mapping[str, Any]) -> bool:
            return history_row_is_selectable(row)

        @staticmethod
        def _history_row_is_resumable(row: Mapping[str, Any]) -> bool:
            return history_row_is_resumable(row)

        @staticmethod
        def _history_row_has_parse_review(row: Mapping[str, Any]) -> bool:
            return bool(
                row.get("available", True) is True
                and row.get("phase") == "parse"
                and row.get("run_status") == "paused"
            )

        def _history_row_is_deletable(self, row: Mapping[str, Any]) -> bool:
            return self._history_page_controller._history_row_is_deletable(row)

        @staticmethod
        def _history_row_is_verify_forkable(row: Mapping[str, Any]) -> bool:
            return history_row_is_verify_forkable(row)

        @staticmethod
        def _history_row_is_exportable(row: Mapping[str, Any]) -> bool:
            return history_row_is_exportable(row)

        def _update_history_actions(self):
            return self._history_page_controller._update_history_actions()

        def _open_history_row(self, table_row: int, _column: int):
            return self._history_actions_controller._open_history_row(table_row, _column)

        def _open_selected_history_report(self):
            return self._history_actions_controller._open_selected_history_report()

        def _view_selected_history_sources(self):
            return self._history_actions_controller._view_selected_history_sources()

        def _open_selected_stored_report(self):
            return self._history_actions_controller._open_selected_stored_report()

        def _open_selected_report_folder(self):
            return self._history_actions_controller._open_selected_report_folder()

        def _export_selected_history_report(self):
            return self._history_actions_controller._export_selected_history_report()

        def _open_history_report(self, row: Mapping[str, Any], *, fallback_to_run: bool):
            return self._history_actions_controller._open_history_report(row, fallback_to_run=fallback_to_run)

        def _resume_selected_history(self):
            return self._history_actions_controller._resume_selected_history()

        def _open_selected_history_parse_review(self):
            if self._guided_window is not None:
                return
            row = self._single_history_action_row()
            if not isinstance(row, Mapping) or not self._history_row_has_parse_review(row):
                return
            run_dir = row.get("run_dir")
            if not isinstance(run_dir, str) or not run_dir:
                return
            if (
                self._parse_review_host.is_kept
                and not self._parse_review_host.is_for(run_dir)
            ):
                return
            self.set_run_dir(run_dir)
            self.navigation.setCurrentRow(0)
            self._open_parse_review(run_dir)

        def _regenerate_report(self):
            return self._history_actions_controller._regenerate_report()

        def _select_verify_fork_roles(
            self, options: Sequence[Mapping[str, Any]]
        ) -> tuple[dict[str, list[str]], dict[str, Any]] | None:
            return self._history_fork_controller._select_verify_fork_roles(options)

        def _fork_selected_history_verify(self):
            return self._history_fork_controller._fork_selected_history_verify()

        def _leave_uncreated_verify_fork(self):
            return self._history_fork_controller._leave_uncreated_verify_fork()

        def _delete_selected_cache(self):
            return self._library_operations_controller._delete_selected_cache()

        def _delete_selected_history(self):
            return self._history_actions_controller._delete_selected_history()

        def _delete_selected_history_run(self):
            return self._history_actions_controller._delete_selected_history_run()

        def _delete_history_rows(self, rows: list[Mapping[str, Any]]):
            return self._history_actions_controller._delete_history_rows(rows)

        def _clear_cache(self):
            return self._library_operations_controller._clear_cache()

        def _open_parse_review(self, run_dir: str):
            if (
                self._process is not None
                or self._console_controller.is_running
                or self._guided_window is not None
            ):
                return
            host = self._parse_review_host
            if host.is_kept:
                if not host.is_for(run_dir):
                    return
                if getattr(host.review, "_atlas_embedded", False):
                    self.navigation.setCurrentRow(0)
                if host.review.isHidden():
                    self._embed_parse_review(host.review)
                    host.review.show()
                host.bring_to_front()
                self._update_run_controls()
                self._update_history_actions()
                return
            controller_factory = parse_review_controller_factory
            if controller_factory is None:
                from core.app.parse_review import ParseReviewController
                controller_factory = ParseReviewController
            try:
                controller = controller_factory(run_dir)
                if controller.pending_count() == 0:
                    self._continue_parse_review(run_dir)
                    return
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError) as exc:
                QtWidgets.QMessageBox.warning(self, text["open_parse_review"], str(exc))
                return

            def complete():
                if controller.pending_count() != 0:
                    raise ValueError(text["parse_review_pending_warning"])
                self._continue_parse_review(run_dir)

            def review_dismissed():
                if self._load_closed:
                    return
                review = host.review
                if review is not None and not review.isVisible():
                    self._restore_analysis_workspace(review)
                self._update_run_controls()
                self._update_history_actions()

            factory = parse_review_window_factory
            if factory is None:
                from .reviews.parse import create_parse_review_window as factory
            review_options = {}
            if source_correction_target_loader is not None and source_correction_command_builder is not None:
                review_options["on_split_source"] = lambda ref_id, origin, task_id: self._open_source_correction(
                    run_dir, ref_id, origin_kind=origin, origin_task_id=task_id,
                )
                review_options["list_split_sources"] = controller.list_sources
            review = factory(
                run_dir,
                load_tasks=controller.load_tasks,
                answer_task=controller.submit_decision,
                skip_remaining=lambda: controller.skip_remaining_reviews(),
                on_complete=complete,
                on_dismiss=review_dismissed,
                review_text=text,
                **review_options,
            )
            host.keep(review, run_dir)
            self._embed_parse_review(review)
            if hasattr(review, "set_dark_theme"):
                review.set_dark_theme(self._dark)
            review.setAttribute(
                QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, False
            )
            review.show()
            self.phase_label.setText(text["parse_review_waiting"])
            self._update_run_controls()
            self._update_history_actions()


        def _continue_parse_review(self, run_dir: str):
            if not self._ensure_library_store_ready(allow_recovered=False):
                return
            command, _ignored, environment = _command_spec(
                resume_command_builder(run_dir)
            )
            if not command:
                raise ValueError(text["resume_latest_no_history"])
            environment = self._resume_environment(run_dir, environment)
            if self._parse_review_host.is_for(run_dir):
                self._restore_analysis_workspace(self._parse_review_host.review)
                self._parse_review_host.retire()
            self._start_process(command, environment=environment)
            self._update_run_controls()
            self._update_history_actions()

        def _finish_guided_fetch_partial_report(
            self, exit_code: int, exit_status, forced_stop: bool,
        ):
            return self._guided_partial_report_controller._finish_guided_fetch_partial_report(exit_code, exit_status, forced_stop)

        def _show_partial_report_error(self, reason: str):
            return self._guided_partial_report_controller._show_partial_report_error(reason)

        def _finish_partial_report_window(
            self, *, close: bool, run_dir: str | None = None,
        ):
            return self._guided_partial_report_controller._finish_partial_report_window(close=close, run_dir=run_dir)

        def _request_guided_fetch_partial_report(self, run_dir: str):
            return self._guided_partial_report_controller._request_guided_fetch_partial_report(run_dir)

        def _start_guided_fetch_partial_report(self, run_dir: str):
            return self._guided_partial_report_controller._start_guided_fetch_partial_report(run_dir)

        def _selected_fetch_pending_ref(self) -> str | None:
            return self._sources_page_controller._selected_fetch_pending_ref()

        def _open_guided_fetch(self, run_dir: str, ref_id: str | None = None):
            return self._guided_open_controller._open_guided_fetch(run_dir, ref_id)

        def _move_phase_rail(self, destination, parent=None):
            return self._run_progress_controller._move_phase_rail(destination, parent)

        def _restore_analysis_workspace(self, review):
            if not getattr(review, "_atlas_embedded", False):
                return
            self._move_phase_rail(
                self._atlas_heading_row, self._atlas_analysis_workspace
            )
            review.hide()
            self._atlas_analysis_workspace.show()

        def _embed_parse_review(self, review):
            # Injected dialog factories keep their own presentation contract.
            if not hasattr(review, "task_tabs") or not hasattr(review, "detail_layout"):
                return
            self.navigation.setCurrentRow(0)
            if not getattr(review, "_atlas_embedded", False):
                from .reviews.parse_embed import embed_parse_review_frame
                embed_parse_review_frame(
                    self, review, text, QtCore, QtWidgets,
                    Path(getattr(self, "_paper_path", "") or self._run_dir or "").name,
                )
            review._font_size = self._font_size
            self._move_phase_rail(review._atlas_heading_row)
            review._header_flow.rehome()
            self._atlas_analysis_workspace.hide()

        def _embed_guided_fetch(self, guided_window):
            return self._guided_open_controller._embed_guided_fetch(guided_window)

        def closeEvent(self, event):
            if self._report_export_cancel_event is not None:
                self._report_export_close_pending = True
                self._cancel_report_export()
                event.ignore()
                return
            if self._loading_kinds.intersection({"settings_transfer", "settings_inspect"}):
                self.statusBar().showMessage(text["settings_transfer_working"])
                event.ignore()
                return
            if self._library_busy:
                event.ignore()
                return
            guided_window = self._guided_window
            source_stage_busy = getattr(guided_window, "_source_stage_busy", None)
            if guided_window is not None and (
                getattr(guided_window, "_proceed_preparing", False)
                or getattr(guided_window, "_proceed_thread", None) is not None
                or (callable(source_stage_busy) and source_stage_busy())
            ):
                self.statusBar().showMessage(text["guided_fetch_waiting"], 5000)
                event.ignore()
                return
            if self._console_controller.is_running:
                QtWidgets.QMessageBox.warning(
                    self,
                    text["app_title"],
                    text["commands_running_close"],
                )
                event.ignore()
                return
            if self._process is not None:
                QtWidgets.QMessageBox.warning(
                    self,
                    text["app_title"],
                    text["analysis_running_close"],
                )
                event.ignore()
                return
            if self._settings_dirty:
                decision = self._confirm_settings_changes(exiting=True)
                if decision == "cancel":
                    event.ignore()
                    return
                if decision == "save" and not self._save_settings():
                    event.ignore()
                    return
                if decision == "discard":
                    self._discard_settings()
            if guided_window is not None:
                event.ignore()
                if getattr(guided_window, "_ocr_thread", None) is not None:
                    guided_window.close()
                    return
                if not getattr(self, "_close_after_guided", False):
                    self._close_after_guided = True
                    guided_window.destroyed.connect(lambda *_args: QtCore.QTimer.singleShot(0, self, self.close))
                    guided_window.close()
                return
            if self._restart_language is not None:
                QtCore.QSettings("Callimachus", "Callimachus").sync()
                command = application_argv("app", "--language", self._restart_language)
                try:
                    started = QtCore.QProcess.startDetached(command[0], command[1:], str(resource_root()))
                    started = started[0] if isinstance(started, tuple) else started
                except (OSError, RuntimeError):
                    started = False
                self._restart_language = None
                if not started:
                    QtWidgets.QMessageBox.warning(self, text["tab_settings"], text["language_restart_failed"])
                    event.ignore()
                    return
            for controller in tuple(
                getattr(self, "_cli_setup_controllers", {}).values()
            ):
                try:
                    controller.shutdown()
                except Exception:
                    pass
            self._hide_settings_search_results()
            self._source_paging.cancel()
            self._load_closed = True
            if self._load_pool is not None:
                for kind in tuple(self._load_futures):
                    self._invalidate_load(kind)
                self._load_pool.shutdown(wait=False, cancel_futures=True)
            if self._library_pool is not None:
                self._library_pool.shutdown(wait=False, cancel_futures=True)
            self._console_controller.cleanup_capture()
            self._atlas_window_chrome.uninstall()
            super().closeEvent(event)

    return DesktopWindow()


def run_desktop(**kwargs: Any) -> int:
    """Start the optional desktop shell in the process owning QApplication."""
    from core.app.browser_capture.retention import start_background_cleanup

    QtCore, _, QtWidgets = _load_qt()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    kwargs.setdefault("background_loading", True)
    window = create_desktop_window(**kwargs)
    window._library_prompt_allowed = False
    window.show()
    start_background_cleanup()
    startup = getattr(app, "_callimachus_startup_session", None)
    if startup is not None:
        startup.window_ready(window, after_handoff=window._finish_startup)
        return 0
    def finish_without_splash():
        window.repaint()
        app.processEvents()
        if window.isVisible():
            window._finish_startup()

    QtCore.QTimer.singleShot(0, finish_without_splash)
    return app.exec()


def _load_settings_environment_preferences() -> list[str]:
    """Remember explicit GUI replacement without changing CLI precedence."""
    try:
        from PySide6.QtCore import QSettings
        values = QSettings("Callimachus", "Callimachus").value("settings_environment_names", [])
    except ModuleNotFoundError:
        return []
    if not isinstance(values, list) or len(values) > 1024:
        return []
    from core.app.settings.config import _dotenv_values
    current_names = _dotenv_values(settings_template_file(source_root=resource_root()))
    return [name for name in values if isinstance(name, str) and name in current_names]


def _load_qt():
    from PySide6 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def _wordmark(QtCore, QtGui, width: int, height: int, ratio: float, *, dark: bool = False):
    name = "logo-dark.png" if dark else "logo.png"
    path = Path(__file__).resolve().parent / "assets" / name
    source = QtGui.QPixmap(str(path))
    if source.isNull():
        return source
    # Trim the transparent padding in the official 2400x576 raster asset.
    source = source.copy(QtCore.QRect(145, 109, 2196, 360))
    pixmap = source.scaled(
        max(1, round(width * ratio)), max(1, round(height * ratio)),
        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
        QtCore.Qt.TransformationMode.SmoothTransformation,
    )
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def _spinner_icon(QtCore, QtGui, frame: int, *, color: str = "#ffffff"):
    from .presentation.icons import _svg_engine
    asset = Path(__file__).parent / "assets" / "atlante" / "loading.svg"
    svg = asset.read_text(encoding="utf-8").replace("currentColor", color)
    svg = svg.replace("rotate(0 12 12)", f"rotate({frame % 12 * 30} 12 12)")
    return QtGui.QIcon(_svg_engine(QtCore, QtGui, svg))
