# core/gui/guided/window.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch main window class, assembled from the injected section controllers."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping

from .layout_actions_footer import (
    build_action_panel,
    build_capture_status_panel,
    build_footer_and_finish,
)
from .layout_detail import (
    build_detail_panel_shell,
    build_detail_tabs,
    build_identity_review_panel,
)
from .layout_header_source import (
    assemble_source_table_and_splitter,
    build_brand_header,
    build_source_list_panel,
)
from .layout_overview import build_overview_page
from .window_state import init_window_state


def build_guided_fetch_window_class(
    QtCore, QtGui, QtWidgets, *,
    labels, run_dir, submit_source, proceed, prepare_proceed, discard_source, withdraw_answer, run_ocr,
    on_ocr_event, submit_identity_review, identity_review_allowed, inventory_loader,
    refresh_library_sources, partial_report, BrowserCaptureService, native_access_issue,
    extension_ack_timeout_ms, callimachus_icon, callimachus_wordmark,
    EventFilterController,
    ModalsController, ParsedTextController, PreviewController, OcrController, CaptureQueueController, InventoryRefreshController, ExtensionStatusController, DetailPanelController, OverviewReportController, SourceTableFiltersController, PreflightMutationController, FooterProceedController, OpenSourceUploadDropController, CompactDrawerController, ActionLayoutController, ThemeFontsController,
    AnswerWithdrawalController,
):
    class GuidedFetchWindow(QtWidgets.QMainWindow):

        def _connect_gui_signal(self, signal, callback):
            # Dynamic PySide window classes can dispatch even queued Python
            # slots in the emitter's thread. Use Qt's explicit QObject context.
            def dispatch(*args):
                QtCore.QTimer.singleShot(0, self, lambda: callback(*args))

            # Post at emission time so results precede the thread's finished
            # notification even if PySide would queue the forwarding callable.
            signal.connect(dispatch, QtCore.Qt.ConnectionType.DirectConnection)

        @staticmethod
        def _join_worker_thread(thread):
            if thread is not None:
                # finished precedes native thread-local cleanup. Keep the old
                # thread alive until that cleanup completes, then retire it.
                thread.wait()
                thread.deleteLater()

        def __init__(self):
            super().__init__()
            self._modals_controller = ModalsController(self, labels)
            self._parsed_text_controller = ParsedTextController(self, labels)
            self._preview_controller = PreviewController(self, labels)
            self._ocr_controller = OcrController(self, labels)
            self._capture_queue_controller = CaptureQueueController(self, labels)
            self._inventory_refresh_controller = InventoryRefreshController(self, labels)
            self._extension_status_controller = ExtensionStatusController(self, labels)
            self._detail_panel_controller = DetailPanelController(self, labels)
            self._overview_report_controller = OverviewReportController(self, labels)
            self._source_table_filters_controller = SourceTableFiltersController(self, labels)
            self._preflight_mutation_controller = PreflightMutationController(self, labels)
            self._footer_proceed_controller = FooterProceedController(self, labels)
            self._open_source_upload_drop_controller = OpenSourceUploadDropController(self, labels)
            self._compact_drawer_controller = CompactDrawerController(self, labels)
            self._action_layout_controller = ActionLayoutController(self, labels)
            self._theme_fonts_controller = ThemeFontsController(self, labels)
            self._event_filter_controller = EventFilterController(self, labels)
            self._answer_withdrawal_controller = AnswerWithdrawalController(self, labels)
            inventory = init_window_state(
                self, QtCore, run_dir=run_dir, browser_capture_service_cls=BrowserCaptureService,
                inventory_loader=inventory_loader, refresh_library_sources=refresh_library_sources,
                submit_source=submit_source, proceed=proceed, prepare_proceed=prepare_proceed,
                discard_source=discard_source, withdraw_answer=withdraw_answer,
                run_ocr=run_ocr, on_ocr_event=on_ocr_event,
                submit_identity_review=submit_identity_review,
                identity_review_allowed=identity_review_allowed, partial_report=partial_report,
                extension_ack_timeout_ms=extension_ack_timeout_ms, labels=labels,
            )
            self._hydrate_staged_sources(inventory)
            self.setWindowTitle(labels.get("guided_fetch_window_title", "Callimachus: Guided fetch"))
            icon = callimachus_icon(QtCore, QtGui)
            self.setWindowIcon(icon)
            application = QtWidgets.QApplication.instance()
            if application is not None:
                application.setWindowIcon(icon)
            self.resize(1530, 900)
            self.setMinimumSize(1120, 700)
            self._build()
            self._refresh_browser_extension_status()
            self._refresh_guided_session_lease()
            self._browser_capture_poll_timer.start()

        def _build(self):
            central, layout = build_brand_header(self, QtCore, QtGui, QtWidgets, callimachus_wordmark, labels)
            source_layout = build_source_list_panel(self, QtCore, QtGui, QtWidgets, labels, central)
            detail_panel_layout = build_detail_panel_shell(self, QtCore, QtWidgets, labels)
            build_overview_page(self, QtCore, QtWidgets, labels)
            detail_layout = build_detail_tabs(self, QtCore, QtGui, QtWidgets, labels)
            assemble_source_table_and_splitter(
                self, QtCore, QtWidgets, labels, central, layout, source_layout
            )
            build_identity_review_panel(self, QtCore, QtWidgets, labels, detail_layout)
            build_capture_status_panel(self, QtWidgets, labels)
            build_action_panel(
                self, QtCore, QtWidgets, labels, native_access_issue, detail_layout
            )
            build_footer_and_finish(
                self, QtCore, QtWidgets, labels, central, layout, detail_panel_layout
            )

        def resizeEvent(self, event):  # noqa: N802 - Qt API name
            super().resizeEvent(event)
            self._update_action_layouts()
            self._update_tab_remainder_divider()
            if getattr(self, "_atlas_embedded", False):
                QtCore.QTimer.singleShot(0, self, self._update_action_layouts)

        def keyPressEvent(self, event):  # noqa: N802 - Qt API name
            if (
                self._compact_drawer_mode
                and self._compact_drawer_open
                and event.key() == QtCore.Qt.Key.Key_Escape
            ):
                self._close_compact_details()
                event.accept()
                return
            if (
                event.key() == QtCore.Qt.Key.Key_Escape
                and self.close_detail_button.isVisible()
            ):
                self._close_source_detail()
                event.accept()
                return
            super().keyPressEvent(event)

        def _update_action_layouts(self):
            return self._action_layout_controller.update_action_layouts()

        def _update_open_source_widths(self, controls_width: int) -> bool:
            return self._action_layout_controller.update_open_source_widths(controls_width)

        def _update_identity_action_layout(self):
            return self._action_layout_controller.update_identity_action_layout()

        def _set_compact_drawer_mode(self, compact: bool):
            return self._compact_drawer_controller.set_compact_drawer_mode(compact)

        def _set_compact_background_focusable(self, focusable: bool):
            return self._compact_drawer_controller.set_compact_background_focusable(focusable)

        def _open_compact_details_from_item(self, item):
            return self._compact_drawer_controller.open_compact_details_from_item(item)

        def _close_compact_details(self):
            return self._compact_drawer_controller.close_compact_details()

        def _close_source_detail(self):
            return self._compact_drawer_controller.close_source_detail()

        def _stop_compact_drawer_animation(self):
            return self._compact_drawer_controller.stop_compact_drawer_animation()

        def _animate_compact_drawer(self, *, opening: bool, start_rect=None, duration=200):
            return self._compact_drawer_controller.animate_compact_drawer(opening=opening, start_rect=start_rect, duration=duration)

        def _compact_drawer_animation_finished(self, animation, opening: bool):
            return self._compact_drawer_controller.compact_drawer_animation_finished(animation, opening)

        def _sync_compact_drawer_geometry(self):
            return self._compact_drawer_controller.sync_compact_drawer_geometry()

        def _set_staged_preview_height(self, staged: bool):
            return self._action_layout_controller.set_staged_preview_height(staged)

        def _apply_detail_tab_height(self):
            return self._action_layout_controller.apply_detail_tab_height()

        def _metadata_tab_required_height(self) -> int:
            return self._action_layout_controller.metadata_tab_required_height()

        def _preview_required_tab_height(self) -> int:
            return self._action_layout_controller.preview_required_tab_height()

        def _detail_panel(self, name: str):
            return self._detail_panel_controller.detail_panel(name)

        def _show_raw_json(self, name: str):
            return self._detail_panel_controller.show_raw_json(name)

        def _show_instructions(self):
            return self._detail_panel_controller.show_instructions()

        def _show_text_dialog(self, title: str, text: str):
            return self._detail_panel_controller.show_text_dialog(title, text)

        def _open_parsed_text_viewer(self):
            return self._parsed_text_controller.open_parsed_text_viewer()

        def _start_parsed_text_worker(self, request):
            return self._parsed_text_controller.start_parsed_text_worker(request)

        def _parsed_text_worker_loaded(self, request, text):
            return self._parsed_text_controller.parsed_text_worker_loaded(request, text)

        def _parsed_text_thread_finished(self):
            return self._parsed_text_controller.parsed_text_thread_finished()

        def _parsed_text_dialog_finished(self, request, dialog):
            return self._parsed_text_controller.parsed_text_dialog_finished(request, dialog)

        def _clear_parsed_text_viewer(self):
            return self._parsed_text_controller.clear_parsed_text_viewer()

        @staticmethod
        def _is_pdf_path(path: str | None) -> bool:
            return isinstance(path, str) and Path(path).suffix.lower() == ".pdf"

        def _preflight_busy(self) -> bool:
            return self._preflight_mutation_controller.preflight_busy()
        def _queue_preflight(self, kind: str, path: str, tier: str, **context):
            return self._preflight_mutation_controller.queue_preflight(kind, path, tier, **context)

        def _start_preflight_worker(self, request):
            return self._preflight_mutation_controller.start_preflight_worker(request)
        def _preflight_worker_result(self, request, result):
            return self._preflight_mutation_controller.preflight_worker_result(request, result)

        def _stage_local_source_after_preflight(self, request, status):
            return self._preflight_mutation_controller.stage_local_source_after_preflight(request, status)

        def _pending_fetch_task_binding(self, ref_id: str) -> tuple[str, int]:
            return self._preflight_mutation_controller.pending_fetch_task_binding(ref_id)

        def _preflight_worker_stopped(self):
            return self._preflight_mutation_controller.preflight_worker_stopped()
        def _source_stage_busy(self) -> bool:
            return self._preflight_mutation_controller.source_stage_busy()

        def _background_library_refresh_only(self) -> bool:
            return self._inventory_refresh_controller.background_library_refresh_only()

        def _schedule_pending_proceed_resume(self):
            return self._footer_proceed_controller.schedule_pending_proceed_resume()

        def _resume_pending_proceed(self):
            return self._footer_proceed_controller.resume_pending_proceed()

        def _source_mutation_for_ref(self, ref_id: str | None):
            return self._preflight_mutation_controller.source_mutation_for_ref(ref_id)

        def _queue_source_stage(
            self,
            ref_id: str,
            payload: dict[str, Any],
            *,
            display_name: str,
            audit_path: str | None,
            preflight: str,
            capture_id: str | None = None,
            expected_capture_sha256: str | None = None,
            expected_task_id: str | None = None,
            expected_task_generation: int | None = None,
        ) -> bool:
            return self._preflight_mutation_controller.queue_source_stage(ref_id, payload, display_name=display_name, audit_path=audit_path, preflight=preflight, capture_id=capture_id, expected_capture_sha256=expected_capture_sha256, expected_task_id=expected_task_id, expected_task_generation=expected_task_generation)

        def _queue_source_discard(self, ref_id: str, *, source_path: str | None):
            return self._preflight_mutation_controller.queue_source_discard(ref_id, source_path=source_path)

        def _start_next_source_mutation(self):
            return self._preflight_mutation_controller.start_next_source_mutation()

        @QtCore.Slot(object)
        def _source_mutation_worker_finished(self, outcome):
            return self._preflight_mutation_controller.source_mutation_worker_finished(outcome)

        def _retire_browser_captures(self, ref_id, reason, *, keep_capture_id=None):
            return self._preflight_mutation_controller.retire_browser_captures(ref_id, reason, keep_capture_id=keep_capture_id)

        def _finish_source_discard(self, request):
            return self._preflight_mutation_controller.finish_source_discard(request)

        @QtCore.Slot()
        def _source_mutation_thread_finished(self):
            return self._preflight_mutation_controller.source_mutation_thread_finished()

        def _refresh_source_mutation_ui(self):
            return self._preflight_mutation_controller.refresh_source_mutation_ui()

        def _change_font_size(self, delta: int):
            return self._theme_fonts_controller.change_font_size(delta)

        @staticmethod
        def _overview_text(key: str, fallback: str, **values) -> str:
            value = str(labels.get(key, fallback))
            try:
                return value.format(**values)
            except (KeyError, ValueError):
                return value

        def _refresh_overview_summary(self, data=None):
            return self._overview_report_controller.refresh_overview_summary(data)

        def _partial_report_busy(self) -> bool:
            return self._overview_report_controller.partial_report_busy()

        def _update_partial_report_button(self):
            return self._overview_report_controller.update_partial_report_button()

        def _generate_partial_report(self):
            return self._overview_report_controller.generate_partial_report()

        def _update_overview_navigation(self):
            return self._overview_report_controller.update_overview_navigation()

        def _open_compact_overview(self):
            return self._compact_drawer_controller.open_compact_overview()

        def _show_overview_page(self):
            return self._compact_drawer_controller.show_overview_page()

        def _focus_overview_entry(self):
            return self._overview_report_controller.focus_overview_entry()

        def _show_source_detail_page(self):
            return self._compact_drawer_controller.show_source_detail_page()

        def _apply_overview_filter(self, key: str | None):
            return self._overview_report_controller.apply_overview_filter(key)

        def _set_dark_theme(self, dark: bool):
            return self._theme_fonts_controller.set_dark_theme(dark)

        def _tab_scroll_icon(self, direction: str):
            return self._theme_fonts_controller.tab_scroll_icon(direction)

        def _set_action_icons(self):
            return self._theme_fonts_controller.set_action_icons()

        def _update_tab_remainder_divider(self):
            return self._theme_fonts_controller.update_tab_remainder_divider()

        def _apply_status_colors(self):
            return self._theme_fonts_controller.apply_status_colors()

        def _set_source_hover_row(self, row: int):
            return self._source_table_filters_controller.set_source_hover_row(row)

        def eventFilter(self, watched, event):  # noqa: N802 - Qt API name
            handled = self._event_filter_controller.filter_event(watched, event)
            if handled is not None:
                return handled
            return super().eventFilter(watched, event)

        def _render_rows(self, select_ref_id: str | None = None):
            return self._source_table_filters_controller.render_rows(select_ref_id)

        def _update_source_session_summary(self):
            return self._source_table_filters_controller.update_source_session_summary()

        def _pending_source_pdf_refs(self) -> set[str]:
            return self._source_table_filters_controller.pending_source_pdf_refs()

        def _sync_source_row_pulse_timer(self):
            return self._source_table_filters_controller.sync_source_row_pulse_timer()

        def _advance_source_row_pulse(self):
            return self._source_table_filters_controller.advance_source_row_pulse()

        def _restore_source_row_backgrounds(self):
            return self._source_table_filters_controller.restore_source_row_backgrounds()

        def _update_source_filter_header_layout(self):
            return self._source_table_filters_controller.update_source_filter_header_layout()

        def _readable_staged_tiers(self) -> dict[str, str]:
            return self._source_table_filters_controller.readable_staged_tiers()

        def _update_guided_filter_counts(self, rows=None):
            return self._source_table_filters_controller.update_guided_filter_counts(rows)

        def _source_filter_toggled(self, key: str, checked: bool):
            return self._source_table_filters_controller.source_filter_toggled(key, checked)

        def _clear_source_filter_selection(self, _checked=False):
            return self._source_table_filters_controller.clear_source_filter_selection(_checked)

        def _source_matches_filter_key(self, row, key: str) -> bool:
            return self._source_table_filters_controller.source_matches_filter_key(row, key)

        def _source_matches_filter(self, row) -> bool:
            return self._source_table_filters_controller.source_matches_filter(row)

        def _has_available_fulltext(self, ref_id: str) -> bool:
            return self._source_table_filters_controller.has_available_fulltext(ref_id)

        def _next_visible_unresolved_row(self) -> int | None:
            return self._source_table_filters_controller.next_visible_unresolved_row()

        def _source_needs_attention(self, ref_id: str) -> bool:
            return self._source_table_filters_controller.source_needs_attention(ref_id)

        def _table_row_for_ref(self, ref_id: str) -> int | None:
            return self._source_table_filters_controller.table_row_for_ref(ref_id)

        def _select_overview_source(self, ref_id: str):
            return self._overview_report_controller.select_overview_source(ref_id)

        def select_source(self, ref_id: str):
            return self._source_table_filters_controller.select_source(ref_id)

        def _start_overview_attention(self):
            return self._overview_report_controller.start_overview_attention()

        def _update_next_unresolved_button(self):
            return self._source_table_filters_controller.update_next_unresolved_button()

        def _next_unresolved(self):
            return self._source_table_filters_controller.next_unresolved()

        def _filter_sources(self):
            return self._source_table_filters_controller.filter_sources()

        def _table_selection_changed(self):
            return self._source_table_filters_controller.table_selection_changed()

        def _selected(self, preserve_tab: bool = False):
            return self._detail_panel_controller.selected(preserve_tab)

        def _detail_tab_changed(self, _index: int):
            return self._detail_panel_controller.detail_tab_changed(_index)

        def _clear_preview(self):
            return self._preview_controller.clear_preview()

        def _request_preview(self):
            return self._preview_controller.request_preview()

        def _start_preview_loading(self, view):
            return self._preview_controller.start_preview_loading(view)

        def _start_preview_worker(self, request):
            return self._preview_controller.start_preview_worker(request)

        def _preview_worker_loaded(self, request, text: str):
            return self._preview_controller.preview_worker_loaded(request, text)

        def _preview_worker_finished(self):
            return self._preview_controller.preview_worker_finished()

        def _set_identity_selection_style(self, ref_id: str | None):
            return self._capture_queue_controller.set_identity_selection_style(ref_id)

        def _show_identity_review(self, ref_id: str):
            return self._capture_queue_controller.show_identity_review(ref_id)

        def _pending_identity_reviews(self):
            return self._capture_queue_controller.pending_identity_reviews()

        def _update_proceed_button(self):
            return self._footer_proceed_controller.update_proceed_button()

        def _ocr_jobs(self) -> list[dict[str, Any]]:
            return self._ocr_controller.ocr_jobs()

        def _update_ocr_button(self):
            return self._ocr_controller.update_ocr_button()

        def _start_ocr(self, jobs: list[dict[str, Any]] | None = None):
            return self._ocr_controller.start_ocr(jobs)

        def _queue_auto_ocr(self, jobs: list[dict[str, Any]]):
            return self._ocr_controller.queue_auto_ocr(jobs)

        def _start_pending_auto_ocr(self):
            return self._ocr_controller.start_pending_auto_ocr()

        def _ocr_progress(self, event: dict[str, Any]):
            return self._ocr_controller.ocr_progress(event)

        def _ocr_finished(self, results: Any):
            return self._ocr_controller.ocr_finished(results)

        def _ocr_failed(self, reason: str):
            return self._ocr_controller.ocr_failed(reason)

        def _ocr_thread_finished(self):
            return self._ocr_controller.ocr_thread_finished()

        def _identity_operation_busy(self) -> bool:
            return self._capture_queue_controller.identity_operation_busy()

        def _refresh_inventory_preserving_navigation(self, inventory):
            return self._inventory_refresh_controller.refresh_inventory_preserving_navigation(inventory)

        def _hydrate_staged_sources(self, inventory):
            return self._inventory_refresh_controller.hydrate_staged_sources(inventory)

        def _rerender_rows_preserving_navigation(self):
            return self._inventory_refresh_controller.rerender_rows_preserving_navigation()

        @QtCore.Slot(object)
        def _invoke_proceed(self, *, skip_remaining_confirmed: bool = False):
            return self._footer_proceed_controller.invoke_proceed(skip_remaining_confirmed=skip_remaining_confirmed)

        @QtCore.Slot()
        def _proceed_thread_finished(self):
            return self._footer_proceed_controller.proceed_thread_finished()

        @QtCore.Slot(object)
        def _proceed_worker_finished(self, outcome):
            return self._footer_proceed_controller.proceed_worker_finished(outcome)

        def _finish_proceed(self):
            return self._footer_proceed_controller.finish_proceed()

        def _retry_browser_capture_completion(self):
            return self._open_source_upload_drop_controller.retry_browser_capture_completion()

        def _position_browser_modal(self, dialog):
            return self._modals_controller.position_browser_modal(dialog)

        def _system_browser_url(self, ref_id: str):
            return self._open_source_upload_drop_controller.system_browser_url(ref_id)

        def _open_system_browser(self):
            return self._open_source_upload_drop_controller.open_system_browser()

        def _has_existing_source(self, ref_id: str) -> bool:
            return self._open_source_upload_drop_controller.has_existing_source(ref_id)

        def _confirm_source_replacement(self, ref_id: str) -> bool:
            return self._open_source_upload_drop_controller.confirm_source_replacement(ref_id)

        def _source_drop_path(self, mime_data):
            return self._open_source_upload_drop_controller.source_drop_path(mime_data)

        def _set_source_drop_active(self, active):
            return self._open_source_upload_drop_controller.set_source_drop_active(active)

        def _upload_source_file(self, _checked=False, *, source_path=None, expected_ref_id=None):
            return self._open_source_upload_drop_controller.upload_source_file(_checked, source_path=source_path, expected_ref_id=expected_ref_id)

        def _open_capture_request(self):
            return self._open_source_upload_drop_controller.open_capture_request()

        def _open_queued_browser_request(self, request, *, status):
            return self._open_source_upload_drop_controller.open_queued_browser_request(request, status=status)

        def _open_queued_browser_source(self, request, fallback_status, install_result):
            return self._open_source_upload_drop_controller.open_queued_browser_source(request, fallback_status, install_result)

        def _install_browser_extension(
            self, _checked=False, *, show_instructions=True, repair_only=False, after_install=None,
        ):
            return self._extension_status_controller.install_browser_extension(_checked, show_instructions=show_instructions, repair_only=repair_only, after_install=after_install)

        @QtCore.Slot(object)
        def _browser_extension_install_worker_finished(self, outcome):
            return self._extension_status_controller.browser_extension_install_worker_finished(outcome)

        def _browser_extension_install_message(self, result, status):
            return self._extension_status_controller.browser_extension_install_message(result, status)

        @QtCore.Slot()
        def _browser_extension_install_thread_finished(self):
            return self._extension_status_controller.browser_extension_install_thread_finished()

        def _is_current_guided_fetch_link(self, status):
            return self._open_source_upload_drop_controller.is_current_guided_fetch_link(status)

        def _set_extension_status_state(self, tone, title_key, detail_key, status):
            return self._extension_status_controller.set_extension_status_state(tone, title_key, detail_key, status)

        def _apply_extension_status_appearance(self):
            return self._extension_status_controller.apply_extension_status_appearance()

        def _advance_extension_status_spinner(self):
            return self._extension_status_controller.advance_extension_status_spinner()

        def _refresh_browser_extension_status(self):
            return self._extension_status_controller.refresh_browser_extension_status()

        def _set_extension_status_failure(self, detail_key, error=None):
            return self._extension_status_controller.set_extension_status_failure(detail_key, error)

        def _extension_status_ack_timeout(self):
            return self._extension_status_controller.extension_status_ack_timeout()

        def _begin_extension_status_ack_wait(self):
            return self._extension_status_controller.begin_extension_status_ack_wait()

        def _extension_status_action(self):
            return self._extension_status_controller.extension_status_action()

        def _manual_extension_setup_finished(self, result):
            return self._extension_status_controller.manual_extension_setup_finished(result)

        def _start_guided_fetch_reconnect(self):
            return self._extension_status_controller.start_guided_fetch_reconnect()

        def _finish_guided_fetch_repair(self, attempt_id, result):
            return self._extension_status_controller.finish_guided_fetch_repair(attempt_id, result)

        def _open_guided_fetch_extension_panel(self, attempt_id):
            return self._extension_status_controller.open_guided_fetch_extension_panel(attempt_id)

        def _refresh_guided_session_lease(self):
            return self._extension_status_controller.refresh_guided_session_lease()

        def _drain_browser_capture_queue(self):
            return self._capture_queue_controller.drain_browser_capture_queue()

        def _queue_library_refresh(self):
            return self._inventory_refresh_controller.queue_library_refresh()

        def _live_task_matches_capture(self, capture, *, expected_status="pending"):
            return self._capture_queue_controller.live_task_matches_capture(capture, expected_status=expected_status)

        def _review_browser_capture(self, capture):
            return self._capture_queue_controller.review_browser_capture(capture)

        def _reject_browser_capture(self, capture_id, reason):
            return self._capture_queue_controller.reject_browser_capture(capture_id, reason)

        def _identity_decision_is_live(self, decision):
            return self._capture_queue_controller.identity_decision_is_live(decision)

        def _apply_browser_identity_decision(self, decision):
            return self._capture_queue_controller.apply_browser_identity_decision(decision)

        def _mark_queued(
            self, ref_id: str, source_name: str, *, audit_path: str | None = None,
            source_tier: str | None = None, ocr_pending: bool = False,
            preserve_navigation: bool = False,
        ):
            return self._capture_queue_controller.mark_queued(ref_id, source_name, audit_path=audit_path, source_tier=source_tier, ocr_pending=ocr_pending, preserve_navigation=preserve_navigation)

        def _discard_queued_source(self):
            return self._capture_queue_controller.discard_queued_source()

        def _show_queued_status(self, ref_id: str):
            self._capture_queue_controller.show_queued_status(ref_id)
            self._answer_withdrawal_controller.update_button(ref_id)

        def _application_modal_question(self, title: str, text: str) -> bool:
            return self._modals_controller.application_modal_question(title, text)

        def _confirm_chrome_launch(self, *, replacing_source: bool) -> bool:
            return self._modals_controller.confirm_chrome_launch(replacing_source=replacing_source)

        def _chrome_toolbar_illustration(self, parent):
            return self._modals_controller.chrome_toolbar_illustration(parent)

        def _application_modal_information(self, title: str, text: str):
            return self._modals_controller.application_modal_information(title, text)

        def _application_modal_warning(self, title: str, text: str):
            return self._modals_controller.application_modal_warning(title, text)

        def _application_modal_critical(self, title: str, text: str):
            return self._modals_controller.application_modal_critical(title, text)

        def _prepare_browser_modal(self, box):
            return self._modals_controller.prepare_browser_modal(box)

        def _proceed_clicked(self):
            return self._footer_proceed_controller.proceed_clicked()
        def closeEvent(self, event):  # noqa: N802 - Qt API name
            self._source_drop_generation += 1
            self._pending_proceed_after_library_refresh = False
            self._pending_proceed_resume_scheduled = False
            if self._browser_capture_completion_pending:
                self.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_closing_capture",
                        "Finishing the captured source handoff before closing Guided fetch.",
                    ),
                    10_000,
                )
                event.ignore()
                return
            if self._browser_install_thread is not None:
                self._browser_install_close_when_finished = True
                self._browser_install_after.clear()
                self.statusBar().showMessage(
                    labels["guided_fetch_extension_installing"], 10_000,
                )
                event.ignore()
                return
            if self._proceed_thread is not None:
                self.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_closing_proceed",
                        "Closing after Fetch preparation finishes.",
                    ),
                    10_000,
                )
                event.ignore()
                return
            if self._source_stage_busy():
                self._source_mutation_close_when_finished = True
                self.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_closing_saves",
                        "Closing after confirmed source saves and discards finish.",
                    ),
                    10_000,
                )
                event.ignore()
                return
            if self._ocr_thread is not None:
                self.statusBar().showMessage(labels["ocr_close_busy"], 10_000)
                event.ignore()
                return
            if self._preflight_thread is not None:
                self._preflight_close_when_finished = True
                self._preflight_pending.clear()
                self.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_closing_pdf_check",
                        "Closing after the current PDF check finishes.",
                    ),
                    10_000,
                )
                event.ignore()
                return
            if self._preview_thread is not None:
                if self._preview_thread.isRunning():
                    self._clear_preview()
                    self._preview_close_when_finished = True
                    event.ignore()
                    return
                self._preview_thread.wait()
                self._preview_thread = None
                self._preview_worker = None
                self._preview_inflight_request = None
            if self._parsed_text_thread is not None:
                if self._parsed_text_thread.isRunning():
                    self._clear_parsed_text_viewer()
                    self._parsed_text_close_when_finished = True
                    event.ignore()
                    return
                self._parsed_text_thread.wait()
                self._parsed_text_thread = None
                self._parsed_text_worker = None
                self._parsed_text_active_request = None
            self._clear_parsed_text_viewer()
            self._browser_capture_poll_timer.stop()
            self._extension_status_spinner_timer.stop()
            self._extension_status_wait_timer.stop()
            self._source_pulse_timer.stop()
            super().closeEvent(event)
            if event.isAccepted():
                self._library_refresh_closing = True
                try:
                    self._browser_capture_service.store.clear_active_guided_session(
                        self._guided_session_id
                    )
                except OSError:
                    pass

    return GuidedFetchWindow
