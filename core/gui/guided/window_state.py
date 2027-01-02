# core/gui/guided/window_state.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Initial Guided Fetch window state (attributes, timers, view model)."""
from __future__ import annotations

import uuid
from typing import Any, Callable, Mapping

from ..guided_fetch_viewmodel import GuidedFetchViewModel


def init_window_state(window, QtCore, *, run_dir, browser_capture_service_cls, inventory_loader,
                      refresh_library_sources, submit_source, proceed, prepare_proceed, discard_source,
                      withdraw_answer, run_ocr, on_ocr_event, submit_identity_review, identity_review_allowed,
                      partial_report, extension_ack_timeout_ms, labels):
    window._compact_drawer_mode = False
    window._compact_drawer_open = False
    window._compact_drawer_animation = None
    window._compact_drawer_focus_policies = []
    window._last_wide_splitter_sizes: list[int] | None = None
    window._embedded_split_initialized = False
    window._run_dir = run_dir
    window._browser_capture_service = browser_capture_service_cls()
    window._guided_session_id = str(uuid.uuid4())
    window._browser_capture_ids_by_ref: dict[str, str] = {}
    # How the current supplied file arrived ("browser" or "upload"); unknown
    # for sources restored from a draft, which then show no origin.
    window._source_origin_by_ref: dict[str, str] = {}
    window._browser_capture_completion_pending = False
    window._capture_ids_in_progress: set[str] = set()
    window._identity_decisions_in_progress: set[str] = set()
    window._inventory_loader = inventory_loader
    window._refresh_library_sources = refresh_library_sources
    window._library_refresh_closing = False
    window._library_inventory_refresh_pending = False
    window._next_library_refresh_at = 0.0
    inventory = inventory_loader(run_dir)
    window._model = GuidedFetchViewModel(inventory, labels=labels)
    window._submit_source = submit_source
    window._proceed = proceed
    window._prepare_proceed = prepare_proceed
    window._proceed_preparing = False
    window._proceed_thread = None
    window._proceed_worker = None
    window._proceed_outcome = None
    window._browser_install_thread = None
    window._browser_install_worker = None
    window._browser_install_outcome = None
    window._browser_install_after: list[
        Callable[[Mapping[str, Any] | None], None]
    ] = []
    window._browser_install_show_result = True
    window._browser_install_close_when_finished = False
    window._extension_status_tone = "amber"
    window._extension_status_action_mode = "install"
    window._extension_status_title_key = "guided_fetch_connection_unlinked"
    window._extension_status_detail_key = "guided_fetch_connection_unlinked_detail"
    window._extension_status_failure_key: str | None = None
    window._extension_status_waiting = False
    window._extension_status_setup_pending = False
    window._extension_status_attempt_id = 0
    window._extension_status_spinner_phase = 0
    window._extension_status_error_text: str | None = None
    window._extension_status_last_theme = None
    window._extension_status_spinner_timer = QtCore.QTimer(window)
    window._extension_status_spinner_timer.setInterval(90)
    window._extension_status_spinner_timer.timeout.connect(
        window._advance_extension_status_spinner
    )
    window._extension_status_wait_timer = QtCore.QTimer(window)
    window._extension_status_wait_timer.setSingleShot(True)
    window._extension_status_wait_timer.setInterval(extension_ack_timeout_ms)
    window._extension_status_wait_timer.timeout.connect(
        window._extension_status_ack_timeout
    )
    window._discard_source = discard_source
    window._withdraw_answer = withdraw_answer
    window._run_ocr = run_ocr
    window._on_ocr_event = on_ocr_event
    window._submit_identity_review = submit_identity_review
    window._identity_review_allowed = identity_review_allowed
    window._partial_report_callback = partial_report
    window._uses_overview = partial_report is not None
    window._overview_suspect_refs: set[str] = set()
    window._overview_warning_refs: set[str] = set()
    window._overview_filtering = False
    window._source_selection_refresh = False
    window._current_ref_id: str | None = None
    window._source_drop_generation = 0
    window._preflight_thread = None
    window._preflight_worker = None
    window._preflight_active_request = None
    window._preflight_pending: dict[str, dict[str, Any]] = {}
    window._next_preflight_request_id = 0
    window._preflight_close_when_finished = False
    window._source_mutation_queue: list[dict[str, Any]] = []
    window._source_mutation_active_request: dict[str, Any] | None = None
    window._source_mutation_thread = None
    window._source_mutation_worker = None
    window._source_mutation_close_when_finished = False
    window._pending_proceed_after_library_refresh = False
    window._pending_proceed_resume_scheduled = False
    window._next_source_mutation_id = 0
    window._browser_capture_poll_timer = QtCore.QTimer(window)
    window._browser_capture_poll_timer.setInterval(1250)
    window._browser_capture_poll_timer.timeout.connect(window._drain_browser_capture_queue)
    window._queued_sources: dict[str, tuple[str, str | None]] = {}
    window._staged_source_tiers: dict[str, str] = {}
    window._staged_source_records: dict[str, dict[str, Any]] = {}
    window._inventory_staged_source_refs: set[str] = set()
    window._staged_ocr_refs: set[str] = set()
    window._ocr_row_status: dict[str, dict[str, Any]] = {}
    window._ocr_thread = None
    window._ocr_worker = None
    window._ocr_active_jobs: list[dict[str, Any]] = []
    window._pending_auto_ocr_jobs: list[dict[str, Any]] = []
    window._preview_thread = None
    window._preview_worker = None
    window._preview_inflight_request = None
    window._preview_pending_request = None
    window._preview_request = None
    window._preview_loaded_key = None
    window._preview_request_id = 0
    window._preview_close_when_finished = False
    window._selected_preview_path: str | None = None
    window._parsed_text_thread = None
    window._parsed_text_worker = None
    window._parsed_text_active_request = None
    window._parsed_text_pending_request = None
    window._parsed_text_request = None
    window._parsed_text_request_id = 0
    window._parsed_text_close_when_finished = False
    window._parsed_text_dialog = None
    window._parsed_text_editor = None
    window._parsed_text_dialog_key = None
    window._dark_theme = False
    window._font_size_px = 13
    window._source_pulse_phase = 0
    window._source_pulse_timer = QtCore.QTimer(window)
    window._source_pulse_timer.setInterval(120)
    window._source_pulse_timer.timeout.connect(window._advance_source_row_pulse)
    return inventory
