"""Guided Fetch open and embed flow for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from core.gui.analysis.commands import _command_spec
from core.gui.guided.header_layout import build_header_layout_controller


@lru_cache(maxsize=None)
def _guidedopencontroller_class(QtCore, QtWidgets):
    class GuidedOpenController:
        def __init__(self, window, *, guided_controller_factory, guided_window_factory, report_callback, resume_command_builder, text):
            self.window = window
            self.guided_controller_factory = guided_controller_factory
            self.guided_window_factory = guided_window_factory
            self.report_callback = report_callback
            self.resume_command_builder = resume_command_builder
            self.text = text

        def _open_guided_fetch(self, run_dir: str, ref_id: str | None = None):
            window = self.window
            guided_controller_factory = self.guided_controller_factory
            guided_window_factory = self.guided_window_factory
            report_callback = self.report_callback
            resume_command_builder = self.resume_command_builder
            text = self.text
            if window._console_controller.is_running:
                window._console_controller.set_commands_status(
                    text["commands_status_busy_commands"], error=True
                )
                return
            if window._guided_window is not None:
                if getattr(window._guided_window, "_atlas_embedded", False):
                    window.navigation.setCurrentRow(0)
                window._guided_window.raise_()
                window._guided_window.activateWindow()
                if ref_id is not None and hasattr(window._guided_window, "select_source"):
                    window._guided_window.select_source(ref_id)
                return
            factory = guided_window_factory
            controller = guided_controller_factory(run_dir) if guided_controller_factory else None
            if factory is None:
                from ..guided_fetch import create_guided_fetch_window as factory
            if controller is None:
                from core.app.guided_fetch import GuidedFetchController
                controller = GuidedFetchController(run_dir)

            def prepare_proceed(*, skip_remaining_confirmed: bool = False):
                controller.proceed(
                    skip_remaining_confirmed=skip_remaining_confirmed
                )

            def proceed():
                command, _ignored_run_dir, environment = _command_spec(
                    resume_command_builder(run_dir)
                )
                if command:
                    window._start_process(
                        command,
                        environment=window._resume_environment(run_dir, environment),
                    )

            def on_ocr_event(event):
                ref_id = event.get("ref_id") if isinstance(event, dict) else None
                status = event.get("status") if isinstance(event, dict) else None
                if not isinstance(ref_id, str) or status not in {"queued", "running", "done", "failed"}:
                    return
                reason = str(event.get("reason") or "").strip()
                suffix = f": {reason}" if reason else ""
                window._console_controller.append_output(f"OCR [{ref_id}] {status}{suffix}\n")

            guided_window_kwargs = {
                "submit_source": controller.stage_source,
                "proceed": proceed,
                "prepare_proceed": prepare_proceed,
                "discard_source": controller.discard_source,
                "withdraw_answer": getattr(controller, "withdraw_answer", None),
                "refresh_library_sources": getattr(controller, "refresh_library_sources", None),
                "run_ocr": getattr(controller, "run_ocr", None),
                "on_ocr_event": on_ocr_event,
                "ocr_text": text,
                "submit_identity_review": controller.submit_identity_decision,
                "identity_review_allowed": controller.identity_review_allowed,
            }
            if report_callback is not None:
                guided_window_kwargs["partial_report"] = (
                    lambda: window._request_guided_fetch_partial_report(run_dir)
                )
            guided_window = factory(run_dir, **guided_window_kwargs)
            window._guided_window = guided_window
            if isinstance(guided_window, QtWidgets.QMainWindow):
                window._embed_guided_fetch(guided_window)
            guided_window.setAttribute(
                QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, True
            )
            def guided_closed(*_args):
                import shiboken6

                # Destroyed as a child of the desktop window: its widgets and
                # layouts are already gone, so there is nothing to hand back.
                if not shiboken6.isValid(window):
                    return
                if not window._load_closed and getattr(guided_window, "_atlas_embedded", False):
                    window._move_phase_rail(
                        window._atlas_heading_row, window._atlas_analysis_workspace
                    )
                    window._atlas_analysis_workspace.show()
                if window._guided_window is guided_window:
                    window._guided_window = None
                if window._load_closed:
                    return
                window._update_run_controls()
                window._update_history_actions()
            guided_window.destroyed.connect(guided_closed)
            guided_window.show()
            if ref_id is not None and hasattr(guided_window, "select_source"):
                guided_window.select_source(ref_id)
            window.phase_label.setText(text["guided_fetch_waiting"])
            window._update_run_controls()
            window._update_history_actions()

        def _embed_guided_fetch(self, guided_window):
            """Keep assisted retrieval in the shared analysis frame."""
            window = self.window
            text = self.text
            window.navigation.setCurrentRow(0)
            page = window.pages.widget(0)
            guided_window.setParent(page)
            guided_window.setWindowFlags(QtCore.Qt.WindowType.Widget)
            guided_window._atlas_embedded = True
            guided_window.setMinimumSize(0, 0)
            brand = guided_window.findChild(QtWidgets.QFrame, "brandHeader")
            if brand is not None:
                brand.hide()
            layout = guided_window.centralWidget().layout()
            layout.setContentsMargins(30, 26, 30, 0)
            heading = QtWidgets.QWidget(guided_window)
            heading_layout = QtWidgets.QHBoxLayout(heading)
            heading_layout.setContentsMargins(0, 0, 0, 0)
            title = QtWidgets.QLabel(text["atlas_guided_title"], heading)
            title.setObjectName("pageTitle")
            heading_layout.addWidget(title, 1)
            window._move_phase_rail(heading_layout)
            # Compact Open LLM at the top right of the title row.
            llm_button = QtWidgets.QPushButton(text["atlas_open_llm"], heading)
            llm_button.setObjectName("guidedOpenLlm")
            llm_button.setMaximumWidth(132)
            llm_button.setToolTip(text["atlas_open_llm"])
            llm_button.clicked.connect(
                lambda _checked=False: window._show_jury_models(
                    getattr(window, "_llm_picker_role", "jury1")
                )
            )
            heading_layout.addWidget(
                llm_button, 0, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
            )
            # Same command and label as the analysis footer's stop. While
            # Guided fetch is open no pipeline process runs and the desktop
            # ignores it, so it closes this page through its normal close
            # path; the run stays resumable.
            guided_window.stop_button.setText(text["stop"])
            # Red with the stop glyph, as the analysis screens' stop.
            from PySide6 import QtGui
            from core.gui.presentation.icons import icon as atlas_icon
            guided_window.stop_button.setIcon(atlas_icon(
                QtCore, QtGui, "stop", "#ff9e99" if window._dark else "#d53030", 20,
            ))
            guided_window.stop_button.setIconSize(QtCore.QSize(20, 20))
            guided_window.stop_button.clicked.connect(
                lambda _checked=False: guided_window.close()
            )
            guided_window.stop_button.show()
            layout.insertWidget(0, heading)
            manuscript = QtWidgets.QLabel(
                Path(getattr(window, "_paper_path", "") or window._run_dir or "").name, guided_window
            )
            manuscript.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            manuscript.setObjectName("pageSubtitle")
            layout.insertWidget(1, manuscript)
            guided_window._header_layout = build_header_layout_controller(
                QtCore, QtWidgets
            )(layout, heading, title, window._atlas_steps, llm_button, manuscript)
            page.layout().addWidget(guided_window, 1)
            window._atlas_analysis_workspace.hide()
            guided_window._font_size_px = window._font_size
            guided_window._set_dark_theme(window._dark)

    return GuidedOpenController


def build_guided_open_controller(window, QtCore, QtWidgets, **dependencies):
    return _guidedopencontroller_class(QtCore, QtWidgets)(window, **dependencies)
