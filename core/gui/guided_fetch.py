# core/gui/guided_fetch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PySide6 implementation of the optional guided Fetch desktop window.

Qt is imported only inside the public factories so importing this module stays
safe on server and CI installations where the optional extra is absent.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping

from core.app.guided_fetch import build_source_inventory
from .widgets.elided import build_elided_widgets
from .sources.row_delegate import build_source_row_delegate
from .guided.answer_withdrawal import build_answer_withdrawal_controller
from .guided.files import (
    _preflight_source_file,
    _read_preview,
    _read_parsed_text,
)
from .guided.capture_queue import build_capture_queue_controller
from .guided.detail_panel import build_detail_panel_controller
from .guided.overview_report import build_overview_report_controller
from .guided.source_table_filters import build_source_table_filters_controller
from .guided.preflight_mutation import build_preflight_mutation_controller
from .guided.footer_proceed import build_footer_proceed_controller
from .guided.open_source_upload_drop import build_open_source_upload_drop_controller
from .guided.compact_drawer import build_compact_drawer_controller
from .guided.action_layout import build_action_layout_controller
from .guided.theme_fonts import build_theme_fonts_controller
from .guided.extension_status_install import build_extension_status_controller
from .guided.inventory_refresh import build_inventory_refresh_controller
from .guided.modals import build_modals_controller
from .guided.ocr import build_ocr_controller
from .guided.parsed_text import build_parsed_text_controller
from .guided.preview import build_preview_controller
from .guided.workers import build_guided_workers
from .guided.event_filter import build_event_filter_controller
from .guided.labels import _OCR_DEFAULT
from .guided.layout_overview import build_overview_activate_button
from .guided.source_mutation_worker import build_source_mutation_worker
from .guided.window import build_guided_fetch_window_class
from .guided.theme import (
    _theme_stylesheet,
    _status_badge_surfaces,
)


_EXTENSION_ACK_TIMEOUT_MS = 20_000


# The workers receive these module-level shims (a stable identity for the worker
# factory cache); each resolves the reader through this module at call time, so
# patching ``guided_fetch._read_preview`` & co. still affects the workers.
def _read_preview_at_call(path):
    return _read_preview(path)


def _read_parsed_text_at_call(path):
    return _read_parsed_text(path)


def _preflight_source_file_at_call(path, tier, run_dir=None):
    return _preflight_source_file(path, tier, run_dir)


def create_guided_fetch_window(
    run_dir: str,
    *,
    submit_source: Callable[[str, dict[str, Any]], Any],
    proceed: Callable[[], Any],
    prepare_proceed: Callable[..., Any] | None = None,
    discard_source: Callable[[str], Any] | None = None,
    withdraw_answer: Callable[..., Any] | None = None,
    run_ocr: Callable[[list[dict[str, Any]], Callable[[dict[str, Any]], None]], list[dict[str, Any]]] | None = None,
    on_ocr_event: Callable[[dict[str, Any]], None] | None = None,
    ocr_text: Mapping[str, str] | None = None,
    submit_identity_review: Callable[[str, str, str, str], Any] | None = None,
    identity_review_allowed: bool = True,
    inventory_loader: Callable[[str], dict[str, Any]] = build_source_inventory,
    refresh_library_sources: Callable[[], list[str]] | None = None,
    partial_report: Callable[[], None] | None = None,
):
    """Create (but do not show) the window; writes use injected callbacks.

    ``submit_source``, ``discard_source`` and ``withdraw_answer`` must be Qt-free callbacks. Guided
    Fetch invokes them on one serialized background worker because staging and
    integrity transitions can copy and hash large files.
    """
    qt = _load_qt()
    QtCore, QtGui, QtWidgets = qt
    from shiboken6 import isValid as _qt_object_alive
    from core.app.browser_capture import (
        BrowserCaptureService,
        ack_identity_decision,
        ack_task_capture,
        extension_status,
        install_extension,
        open_task_source,
        pending_identity_decisions,
        pending_task_captures,
        queue_identity_review,
        queue_task_capture,
    )
    from core.app.browser_capture.install import (
        native_host_access_issue,
        open_browser_url,
    )
    from core.app.commands.tasks import request_guided_fulltext
    labels = {**_OCR_DEFAULT, **(ocr_text or {})}
    # Computed once per window (None off macOS or when the location is fine).
    native_access_issue = native_host_access_issue()

    (
        OcrWorker,
        PreviewWorker,
        ParsedTextWorker,
        PreflightWorker,
        ProceedWorker,
        BrowserInstallWorker,
    ) = build_guided_workers(
        QtCore, _read_preview_at_call, _read_parsed_text_at_call, _preflight_source_file_at_call
    )

    ModalsController = build_modals_controller(QtCore, QtGui, QtWidgets)
    ParsedTextController = build_parsed_text_controller(QtCore, QtGui, QtWidgets, ParsedTextWorker)
    PreviewController = build_preview_controller(QtCore, PreviewWorker)
    OcrController = build_ocr_controller(QtCore, OcrWorker)
    CaptureQueueController = build_capture_queue_controller(QtGui, QtWidgets, pending_identity_decisions, pending_task_captures, ack_task_capture, ack_identity_decision)
    InventoryRefreshController = build_inventory_refresh_controller()
    ExtensionStatusController = build_extension_status_controller(QtCore, QtGui, BrowserInstallWorker, install_extension, extension_status, open_browser_url, native_access_issue, _EXTENSION_ACK_TIMEOUT_MS)

    ElidedLabel = build_elided_widgets(QtCore, QtWidgets)[0]
    _, pdf_icon, badge_tone_role, badge_dark_role = build_source_row_delegate(QtCore, QtGui, QtWidgets)
    OverviewActivateButton = build_overview_activate_button(QtCore, QtWidgets)
    SourceMutationWorker = build_source_mutation_worker(QtCore, run_dir)

    DetailPanelController = build_detail_panel_controller(QtCore, QtGui, QtWidgets, ElidedLabel)
    OverviewReportController = build_overview_report_controller(QtCore, QtGui, QtWidgets, ElidedLabel, OverviewActivateButton, badge_tone_role)
    SourceTableFiltersController = build_source_table_filters_controller(QtCore, QtGui, QtWidgets, badge_tone_role, badge_dark_role, pdf_icon)
    PreflightMutationController = build_preflight_mutation_controller(QtCore, run_dir, PreflightWorker, SourceMutationWorker, ack_task_capture, pending_task_captures, request_guided_fulltext)
    FooterProceedController = build_footer_proceed_controller(QtCore, QtWidgets, ProceedWorker)
    OpenSourceUploadDropController = build_open_source_upload_drop_controller(QtCore, QtGui, QtWidgets, ack_task_capture, pending_task_captures, queue_identity_review, queue_task_capture, extension_status, open_task_source, request_guided_fulltext)
    CompactDrawerController = build_compact_drawer_controller(QtCore, QtWidgets)
    ActionLayoutController = build_action_layout_controller(QtCore, QtGui, QtWidgets)
    ThemeFontsController = build_theme_fonts_controller(QtCore, QtGui, QtWidgets, badge_tone_role, badge_dark_role, pdf_icon, _callimachus_wordmark)
    EventFilterController = build_event_filter_controller(QtCore, _qt_object_alive)

    AnswerWithdrawalController = build_answer_withdrawal_controller()

    GuidedFetchWindow = build_guided_fetch_window_class(
        QtCore, QtGui, QtWidgets,
        labels=labels, run_dir=run_dir, submit_source=submit_source, proceed=proceed,
        prepare_proceed=prepare_proceed, discard_source=discard_source, withdraw_answer=withdraw_answer, run_ocr=run_ocr,
        on_ocr_event=on_ocr_event, submit_identity_review=submit_identity_review,
        identity_review_allowed=identity_review_allowed, inventory_loader=inventory_loader,
        refresh_library_sources=refresh_library_sources, partial_report=partial_report,
        BrowserCaptureService=BrowserCaptureService, native_access_issue=native_access_issue,
        extension_ack_timeout_ms=_EXTENSION_ACK_TIMEOUT_MS, callimachus_icon=_callimachus_icon,
        callimachus_wordmark=_callimachus_wordmark,
        EventFilterController=EventFilterController,
        ModalsController=ModalsController, ParsedTextController=ParsedTextController, PreviewController=PreviewController, OcrController=OcrController, CaptureQueueController=CaptureQueueController, InventoryRefreshController=InventoryRefreshController,
        ExtensionStatusController=ExtensionStatusController, DetailPanelController=DetailPanelController, OverviewReportController=OverviewReportController, SourceTableFiltersController=SourceTableFiltersController, PreflightMutationController=PreflightMutationController,
        FooterProceedController=FooterProceedController, OpenSourceUploadDropController=OpenSourceUploadDropController, CompactDrawerController=CompactDrawerController, ActionLayoutController=ActionLayoutController, ThemeFontsController=ThemeFontsController,
        AnswerWithdrawalController=AnswerWithdrawalController,
    )
    return GuidedFetchWindow()


def run_guided_fetch_window(
    run_dir: str,
    *,
    submit_source: Callable[[str, dict[str, Any]], Any],
    proceed: Callable[[], Any],
    prepare_proceed: Callable[..., Any] | None = None,
    discard_source: Callable[[str], Any] | None = None,
    withdraw_answer: Callable[..., Any] | None = None,
    submit_identity_review: Callable[[str, str, str, str], Any] | None = None,
    identity_review_allowed: bool = True,
    refresh_library_sources: Callable[[], list[str]] | None = None,
) -> int:
    """Run the window with the caller-provided write actions."""
    _, _, QtWidgets = _load_qt()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = create_guided_fetch_window(
        run_dir,
        submit_source=submit_source,
        proceed=proceed,
        prepare_proceed=prepare_proceed,
        discard_source=discard_source,
        withdraw_answer=withdraw_answer,
        submit_identity_review=submit_identity_review,
        identity_review_allowed=identity_review_allowed,
        refresh_library_sources=refresh_library_sources,
    )
    window.show()
    return app.exec()


def _load_qt():
    from PySide6 import QtCore, QtGui, QtWidgets
    return QtCore, QtGui, QtWidgets


def _callimachus_icon(QtCore, QtGui):
    """Load the shared application icon without duplicating splash logic."""
    from .startup_splash import _callimachus_icon as load_icon

    return load_icon(QtCore, QtGui)


def _callimachus_wordmark(QtCore, QtGui, width: int, height: int, device_pixel_ratio: float = 1.0, *, dark: bool = False):
    """Render the official transparent wordmark in the compact header."""
    name = "logo-dark.png" if dark else "logo.png"
    path = Path(__file__).resolve().parent / "assets" / name
    source = QtGui.QPixmap(str(path))
    if source.isNull():
        return source
    source = source.copy(QtCore.QRect(145, 109, 2196, 360))
    pixmap = source.scaled(
        max(1, round(width * device_pixel_ratio)),
        max(1, round(height * device_pixel_ratio)),
        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
        QtCore.Qt.TransformationMode.SmoothTransformation,
    )
    pixmap.setDevicePixelRatio(device_pixel_ratio)
    return pixmap
