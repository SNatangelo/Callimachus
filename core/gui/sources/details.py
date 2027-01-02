"""Sources source detail dialog, navigation and corrections for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Mapping
from functools import lru_cache

from core.gui.analysis.commands import _command_spec
from core.gui.sources.summary_html import _registered_doi_url, _source_summary_title


@lru_cache(maxsize=None)
def _sourcesdetailscontroller_class(QtCore, QtWidgets):
    class SourcesDetailsController:
        def __init__(self, window, *, QtGui, source_correction_command_builder, source_correction_receipt_loader, source_correction_target_loader, source_detail_loader, text):
            self.window = window
            self.QtGui = QtGui
            self.source_correction_command_builder = source_correction_command_builder
            self.source_correction_receipt_loader = source_correction_receipt_loader
            self.source_correction_target_loader = source_correction_target_loader
            self.source_detail_loader = source_detail_loader
            self.text = text

        def _toggle_source_summary_verdict(self, view, row, url):
            window = self.window
            QtGui = self.QtGui
            if url.scheme().casefold() in {"http", "https"}:
                target = _registered_doi_url(url.toString())
                if target is not None:
                    QtGui.QDesktopServices.openUrl(QtCore.QUrl(target))
                return
            if (
                url.scheme().casefold() != "callimachus"
                or url.userInfo()
                or url.port(-1) != -1
                or url.query()
                or url.fragment()
            ):
                return
            host = url.host().casefold()
            if host == "source-text":
                if url.path() == "/view":
                    from core.gui.sources.extracted_text_dialog import show_extracted_text_dialog
                    show_extracted_text_dialog(
                        window, QtCore, QtGui, QtWidgets, row, self.text,
                    )
                return
            if host == "source-details":
                if url.path() != "/technical":
                    return
                row["_summary_technical_details_expanded"] = not bool(
                    row.get("_summary_technical_details_expanded")
                )
                scroll_position = view.verticalScrollBar().value()
                window._render_source_summary(view, row)
                view.verticalScrollBar().setValue(scroll_position)
                view.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
                return
            if host != "source-verdict":
                return
            match = re.fullmatch(r"/(0|[1-9][0-9]*)", url.path())
            if match is None:
                return
            details = row.get("details")
            details = details if isinstance(details, Mapping) else {}
            pairs = details.get("verification_pairs")
            if not isinstance(pairs, list):
                return
            index = int(match.group(1))
            if index >= len(pairs) or not isinstance(pairs[index], Mapping):
                return
            pair = pairs[index]
            parsed = details.get("parsed")
            parsed = parsed if isinstance(parsed, Mapping) else {}
            bound_ref_id = str(row.get("ref_id") or parsed.get("ref_id") or "")
            pair_ref_id = str(pair.get("ref_id") or bound_ref_id)
            if not bound_ref_id or pair_ref_id != bound_ref_id:
                return
            pair_key = (
                str(pair.get("claim_id") or ""),
                pair_ref_id,
                str(pair.get("scope") or ""),
            )
            expanded = row.get("_summary_expanded_verification_pairs")
            expanded = set(expanded) if isinstance(expanded, set) else set()
            if pair_key in expanded:
                expanded.remove(pair_key)
            else:
                expanded.add(pair_key)
            row["_summary_expanded_verification_pairs"] = expanded
            scroll_position = view.verticalScrollBar().value()
            window._render_source_summary(view, row)
            view.verticalScrollBar().setValue(scroll_position)
            view.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)

        def _source_detail_navigation_signature(self):
            window = self.window
            return (
                window._run_dir,
                window.source_search.text(),
                window.source_filter.currentText(),
                window.source_phase_filter.currentData(),
                tuple(sorted(getattr(window, "_atlas_filter_keys", ()))),
                window._source_sort_column,
                window._source_sort_ascending,
            )

        def _source_detail_has_more(self):
            window = self.window
            if window._source_page_mode:
                if window._source_query_active():
                    return window._source_paging.query_has_more
                return window._source_paging.next_offset < window._source_paging.page_total
            return len(window._source_rows) > window._source_visible_count

        def _source_detail_row_index(self, ref_id):
            window = self.window
            for index in range(window.source_table.rowCount()):
                item = window.source_table.item(index, 0)
                payload = item.data(QtCore.Qt.ItemDataRole.UserRole) if item else None
                if isinstance(payload, Mapping) and str(payload.get("ref_id") or "") == str(ref_id):
                    return index
            return -1

        def _update_source_detail_navigation(self):
            window = self.window
            button = getattr(window, "_atlas_source_detail_next_button", None)
            if button is None:
                return
            detail = window._detail_dialog
            compact_open = bool(
                getattr(window, "_atlas_source_detail_compact", False)
                and getattr(window, "_atlas_source_detail_overlay_open", False)
            )
            if detail is None:
                button.hide()
                button.setEnabled(False)
                return
            row_index = window._source_detail_row_index(
                detail[2].get("ref_id") or ""
            )
            loaded_next = row_index >= 0 and row_index + 1 < window.source_table.rowCount()
            more = window._source_detail_has_more()
            loading = bool(
                "source_page" in window._loading_kinds
                or "source_query" in window._loading_kinds
            )
            can_advance = loaded_next or more
            button.setEnabled(can_advance and (loaded_next or not loading))
            button.setVisible(compact_open and (can_advance or loading))

        def _cancel_source_detail_next(self):
            window = self.window
            window._source_detail_navigation_generation += 1
            window._source_detail_next_pending = None
            window._update_source_detail_navigation()

        def _source_detail_back(self):
            window = self.window
            window._cancel_source_detail_next()
            hide_overlay = getattr(window, "_atlas_hide_source_detail_overlay", None)
            if hide_overlay is not None:
                hide_overlay()

        def _show_next_source_detail(self):
            window = self.window
            detail = window._detail_dialog
            if detail is None or not getattr(window, "_atlas_source_detail_compact", False):
                return
            ref_id = str(detail[2].get("ref_id") or "")
            row_index = window._source_detail_row_index(ref_id)
            if row_index < 0:
                window._update_source_detail_navigation()
                return
            if row_index + 1 < window.source_table.rowCount():
                next_row = row_index + 1
                window._source_detail_next_pending = None
                window.source_table.setCurrentCell(next_row, 0)
                window.source_table.selectRow(next_row)
                window._source_detail_next_continuing = True
                try:
                    window._show_source_details(next_row, 0)
                finally:
                    window._source_detail_next_continuing = False
                return
            if not window._source_detail_has_more():
                window._update_source_detail_navigation()
                return
            if "source_page" in window._loading_kinds or "source_query" in window._loading_kinds:
                window._update_source_detail_navigation()
                return
            window._source_detail_navigation_generation += 1
            window._source_detail_next_pending = {
                "generation": window._source_detail_navigation_generation,
                "run_dir": window._run_dir,
                "anchor_ref_id": ref_id,
                "signature": window._source_detail_navigation_signature(),
            }
            window._update_source_detail_navigation()
            window._show_more_sources()
            if not window._source_page_mode:
                window._continue_source_detail_next()

        def _continue_source_detail_next(self):
            window = self.window
            pending = window._source_detail_next_pending
            if pending is None:
                window._update_source_detail_navigation()
                return
            if (
                pending["generation"] != window._source_detail_navigation_generation
                or pending["run_dir"] != window._run_dir
                or pending["signature"] != window._source_detail_navigation_signature()
                or window._detail_dialog is None
                or str(window._detail_dialog[2].get("ref_id") or "")
                != pending["anchor_ref_id"]
            ):
                window._cancel_source_detail_next()
                return
            row_index = window._source_detail_row_index(pending["anchor_ref_id"])
            if row_index < 0:
                window._cancel_source_detail_next()
                return
            if row_index + 1 < window.source_table.rowCount():
                next_row = row_index + 1
                window._source_detail_next_pending = None
                window.source_table.setCurrentCell(next_row, 0)
                window.source_table.selectRow(next_row)
                window._source_detail_next_continuing = True
                try:
                    window._show_source_details(next_row, 0)
                finally:
                    window._source_detail_next_continuing = False
                return
            if not window._source_detail_has_more():
                window._cancel_source_detail_next()
                return
            if "source_page" in window._loading_kinds or "source_query" in window._loading_kinds:
                window._update_source_detail_navigation()
                return
            window._update_source_detail_navigation()
            window._show_more_sources()
            if not window._source_page_mode:
                window._continue_source_detail_next()

        def _split_selected_source(self):
            window = self.window
            text = self.text
            row = window.source_table.currentRow()
            item = window.source_table.item(row, 0) if row >= 0 else None
            payload = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None
            ref_id = payload.get("ref_id") if isinstance(payload, Mapping) else None
            if not window._run_dir or not ref_id:
                QtWidgets.QMessageBox.information(window, text["split_source"], text["split_source_select"])
                return
            window._open_source_correction(window._run_dir, str(ref_id))

        def _open_source_correction(self, run_dir, ref_id, *, origin_kind="source_inventory", origin_task_id=None):
            window = self.window
            source_correction_target_loader = self.source_correction_target_loader
            text = self.text
            if window._source_correction_dialog is not None:
                window._source_correction_dialog.raise_()
                window._source_correction_dialog.activateWindow()
                return
            try:
                target = dict(source_correction_target_loader(run_dir, ref_id))
                if not isinstance(target.get("run_id"), str) or not isinstance(target.get("run_status"), str):
                    raise ValueError("source correction run is unavailable")
                from ..reviews.source_correction import create_source_correction_dialog
                dialog = create_source_correction_dialog(
                    QtCore, QtWidgets, target, language=window._language,
                    origin_kind=origin_kind, origin_task_id=origin_task_id, parent=window,
                )
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError) as exc:
                QtWidgets.QMessageBox.warning(window, text["split_source"], str(exc))
                return
            window._source_correction_dialog = dialog
            dialog.submitted.connect(lambda request: window._submit_source_correction(run_dir, target, request))
            dialog.finished.connect(lambda _result: setattr(window, "_source_correction_dialog", None))
            dialog.finished.connect(dialog.deleteLater)
            dialog.show()

        def _submit_source_correction(self, run_dir, target, request):
            window = self.window
            source_correction_command_builder = self.source_correction_command_builder
            source_correction_receipt_loader = self.source_correction_receipt_loader
            source_correction_target_loader = self.source_correction_target_loader
            text = self.text
            pending = window._source_correction_pending
            if pending is None:
                pending = {"run_dir": run_dir, "run_id": target["run_id"],
                           "request": dict(request), "child_dir": None, "key": None,
                           "completed": target["run_status"] == "completed", "sent": False}
                window._source_correction_pending = pending
            elif pending["request"] != request or pending["run_dir"] != run_dir:
                window._source_correction_dialog.delivery_failed("Another source correction is awaiting acknowledgement.")
                return
            if window._process is not None:
                if window._run_dir != run_dir or not window._source_correction_control_key:
                    window._source_correction_dialog.delivery_failed("Another analysis is running.")
                    return
                pending["key"] = window._source_correction_control_key
                window._send_source_correction(window._process)
                return
            if window._console_controller.is_running or window._new_analysis_reset_pending:
                window._source_correction_dialog.delivery_failed("Another operation is running.")
                return
            try:
                resume_dir = pending.get("child_dir")
                child_exists = bool(resume_dir and os.path.isfile(os.path.join(resume_dir, "run.sqlite")))
                receipt_dir = resume_dir if child_exists else run_dir
                if pending["sent"] and source_correction_receipt_loader is not None:
                    receipt = source_correction_receipt_loader(receipt_dir, pending["run_id"], request)
                    if receipt is not None:
                        window._source_correction_acknowledged(receipt)
                        return
                if child_exists:
                    result = source_correction_command_builder(resume_dir, False)
                else:
                    try:
                        current = source_correction_target_loader(run_dir, request["target_ref_id"])
                    except ValueError:
                        if pending["sent"]:
                            raise
                        window._source_correction_pending = None
                        window._source_correction_dialog.acknowledge({
                            "request_id": request["request_id"], "status": "stale",
                            "error": text["split_source_changed"],
                        })
                        return
                    if current.get("run_id") != pending["run_id"] or current.get("base_sha256") != request["base_sha256"]:
                        if pending["sent"]:
                            raise ValueError(text["split_source_changed"])
                        window._source_correction_pending = None
                        window._source_correction_dialog.acknowledge({
                            "request_id": request["request_id"], "status": "stale",
                            "error": text["split_source_changed"],
                        })
                        return
                    pending["completed"] = current.get("run_status") == "completed"
                    result = source_correction_command_builder(run_dir, pending["completed"])
                command, target_dir, environment = _command_spec(result)
                if not command:
                    raise ValueError("source correction command is unavailable")
                if not child_exists and target_dir and target_dir != run_dir:
                    pending["child_dir"] = target_dir
                window._start_process(command, environment=window._resume_environment(run_dir, environment),
                                    auto_open_report=False)
            except (OSError, RuntimeError, ValueError, sqlite3.DatabaseError) as exc:
                window._source_correction_dialog.delivery_failed(str(exc))

        def _send_source_correction(self, process):
            window = self.window
            pending = window._source_correction_pending
            if pending is None or process is not window._process:
                return
            try:
                from core.app.source_corrections.control import encode_request_frames
                pending["key"] = window._source_correction_control_key
                pending["sent"] = True
                for frame in encode_request_frames(pending["key"], pending["run_id"], pending["request"]):
                    data = (frame + "\n").encode("utf-8")
                    if process.write(data) != len(data):
                        raise OSError("desktop control pipe is unavailable")
            except (OSError, RuntimeError, ValueError) as exc:
                if window._source_correction_dialog is not None:
                    window._source_correction_dialog.delivery_failed(str(exc))

        def _source_correction_acknowledged(self, result):
            window = self.window
            pending = window._source_correction_pending
            dialog = window._source_correction_dialog
            if pending is None or dialog is None or result.get("request_id") != pending["request"]["request_id"]:
                return
            accepted = result.get("status") in {"pending", "applied"}
            child_dir = pending.get("child_dir")
            window._source_correction_pending = None
            dialog.acknowledge(result)
            if accepted:
                if child_dir:
                    window.set_run_dir(child_dir)
                    window.navigation.setCurrentRow(0)
                elif window._run_dir == pending["run_dir"]:
                    window._invalidate_load("claim_results")
                    window._claim_results = []
                    window._claim_results_loaded_run = None
                    window._claim_results_signature = None
                    window._claim_results_request_signature = None
                    window._claim_results_current_run = None
                    window._render_claim_results()
                    if window.analysis_results_pages.currentIndex() == 1:
                        window._request_claim_results(force=True)
                if window._parse_review_host.is_for(pending["run_dir"]):
                    window._parse_review_host.reload()
                window._next_snapshot_at = 0.0

        def _show_source_details(self, row: int, _column: int):
            window = self.window
            QtGui = self.QtGui
            source_correction_command_builder = self.source_correction_command_builder
            source_correction_target_loader = self.source_correction_target_loader
            source_detail_loader = self.source_detail_loader
            text = self.text
            item = window.source_table.item(row, 0)
            payload = (
                item.data(QtCore.Qt.ItemDataRole.UserRole)
                if item is not None
                else None
            )
            if not isinstance(payload, Mapping):
                return
            if not window._source_detail_next_continuing:
                window._cancel_source_detail_next()
            if window._background_loading and source_detail_loader is not None and window._run_dir:
                if window._detail_dialog is not None:
                    if window._detail_dialog[2].get("ref_id") == payload.get("ref_id"):
                        show_overlay = getattr(
                            window, "_atlas_show_source_detail_overlay", None
                        )
                        if show_overlay is not None:
                            show_overlay()
                        window._update_source_detail_navigation()
                        return
                    window._detail_dialog[0].close()
                dialog = QtWidgets.QDialog(window._atlas_detail_host)
                dialog.setWindowFlags(QtCore.Qt.WindowType.Widget)
                dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, True)
                dialog.setWindowTitle(str(payload.get("title") or text["details"]))
                dialog.resize(760, 540)
                layout = QtWidgets.QVBoxLayout(dialog)
                compact = bool(getattr(window, "_atlas_source_detail_compact", False))
                layout.setContentsMargins(
                    *((0, 0, 0, 0) if compact else (20, 16, 20, 24))
                )
                layout.setSpacing(0 if compact else 16)
                heading = QtWidgets.QWidget(dialog)
                heading.setObjectName("sourceDetailSummaryHeader")
                heading_layout = QtWidgets.QHBoxLayout(heading)
                heading_layout.setContentsMargins(0, 0, 0, 0)
                heading_layout.setSpacing(18)
                heading_title = QtWidgets.QLabel(
                    _source_summary_title(payload, text), heading,
                )
                heading_title.setObjectName("sourceDetailHeadingTitle")
                heading_title.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                heading_title.setWordWrap(True)
                heading_title.setMinimumWidth(0)
                heading_title.setSizePolicy(
                    QtWidgets.QSizePolicy.Policy.Ignored,
                    QtWidgets.QSizePolicy.Policy.Preferred,
                )
                heading_title.setAlignment(
                    QtCore.Qt.AlignmentFlag.AlignLeft
                    | QtCore.Qt.AlignmentFlag.AlignTop
                )
                heading_layout.addWidget(heading_title, 1)
                # Keeps the actions right-aligned when the compact overlay
                # hides the title (spacers take no layout spacing).
                heading_layout.addStretch(0)
                actions = QtWidgets.QHBoxLayout()
                actions.setContentsMargins(0, 0, 0, 0)
                actions.setSpacing(6)
                heading_layout.addLayout(actions)
                from ..presentation.icons import icon
                split = None
                if source_correction_target_loader is not None and source_correction_command_builder is not None:
                    # The only entry point for splitting a source: a light
                    # button on the title row, separated from the close X.
                    split = QtWidgets.QPushButton(text["split_source_short"], heading)
                    split.setObjectName("splitSourceDetailButton")
                    split.setAccessibleName(text["split_source"])
                    split.setToolTip(text["split_source_tooltip"])
                    split.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
                    split.setFixedHeight(30)
                    split.setProperty("atlasIcon", "split")
                    split.setProperty("atlasIconSize", 18)
                    split.setIconSize(QtCore.QSize(18, 18))
                    split.setIcon(icon(
                        QtCore, QtGui, "split",
                        "#afbfdb" if window._dark else "#455374", 18,
                    ))
                    split.clicked.connect(lambda: window._open_source_correction(window._run_dir, str(payload.get("ref_id") or "")))
                    actions.addWidget(split, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                    separator = QtWidgets.QFrame(heading)
                    separator.setObjectName("sourceDetailActionSeparator")
                    separator.setFixedSize(1, 30)
                    separator.setVisible(not compact)
                    actions.addWidget(separator, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                close = QtWidgets.QToolButton(heading)
                close.setObjectName("sourceDetailClose")
                close.setFixedSize(30, 30)
                close.setIconSize(QtCore.QSize(20, 20))
                close.setVisible(not compact)
                close.setAccessibleName(text["guided_fetch_close_source_detail"])
                close.setToolTip(close.accessibleName())
                close.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
                close.setProperty("atlasIcon", "close")
                close.setProperty("atlasIconSize", 20)
                close.setIcon(icon(
                    QtCore, QtGui, "close",
                    "#e6edf6" if window._dark else "#11183c", 20,
                ))
                close.clicked.connect(dialog.accept)
                actions.addWidget(close, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                window._sync_source_detail_heading_alignment(heading)
                heading_title.setVisible(not compact)
                # Compact: Split joins the navigation row (sync_detail_header).
                heading.setVisible(not compact)
                layout.addWidget(heading)
                stack = QtWidgets.QStackedWidget(dialog)
                from ..sources.summary_view import SourceSummaryBrowser
                view = SourceSummaryBrowser(dialog)
                view.setObjectName("sourceDetailText")
                view.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
                view.setViewportMargins(
                    *((24, 18, 24, 18) if getattr(
                        window, "_atlas_source_detail_compact", False
                    ) else (0, 0, 0, 0))
                )
                view.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
                view.setOpenExternalLinks(False)
                skeleton = window._skeleton_widget(dialog, kind="source_detail")
                stack.addWidget(view)
                stack.addWidget(skeleton)
                stack.setCurrentIndex(1)
                layout.addWidget(stack)
                view_row = dict(payload)
                window._connect_source_summary_links(view, view_row)
                detail_record = (dialog, view, view_row, stack)
                window._detail_dialog = detail_record
                animations = list(skeleton._atlas_loading_animations)

                def closed(_result=None, *, destroying=False):
                    if window._detail_dialog is not detail_record:
                        return
                    # A hidden WA_DeleteOnClose QDialog can be destroyed without
                    # finished(). Retire its record before callbacks consult it.
                    window._detail_dialog = None
                    window._skeleton_animations = [
                        animation for animation in window._skeleton_animations
                        if all(animation is not owned for owned in animations)
                    ]
                    if window._load_closed:
                        return
                    window._invalidate_load("detail")
                    if not window._source_detail_next_continuing:
                        window._cancel_source_detail_next()
                    if not destroying:
                        for animation in animations:
                            animation.stop()
                        view.clear()
                    window._atlas_detail_stack.setCurrentIndex(0)
                    reset_overlay = getattr(
                        window, "_atlas_reset_source_detail_overlay", None
                    )
                    if reset_overlay is not None and not window._source_detail_next_continuing:
                        reset_overlay()

                dialog.finished.connect(closed)
                dialog.destroyed.connect(lambda *_args: closed(destroying=True))
                window._atlas_detail_stack.addWidget(dialog)
                window._atlas_detail_stack.setCurrentWidget(dialog)
                dialog.show()
                show_overlay = getattr(
                    window, "_atlas_show_source_detail_overlay", None
                )
                if show_overlay is not None:
                    show_overlay()
                window._update_source_detail_navigation()
                ref_id = str(payload.get("ref_id") or "")

                def reload_source_detail():
                    # A load in flight belongs to another source or to an earlier
                    # state: drop it, or its result would land in this panel.
                    if "detail" in window._loading_kinds:
                        window._invalidate_load("detail")
                    run_dir = window._run_dir
                    window._queue_load(
                        "detail", lambda: source_detail_loader(run_dir, ref_id)
                    )

                dialog.reload_source_detail = reload_source_detail
                reload_source_detail()
                return
            dialog = QtWidgets.QDialog(window)
            dialog.setWindowTitle(str(payload.get("title") or text["details"]))
            # Compact modal: sized for its content, not for a full page.
            dialog.resize(620, 420)
            layout = QtWidgets.QVBoxLayout(dialog)
            layout.setContentsMargins(12, 8, 12, 12)
            layout.setSpacing(8)
            from ..sources.summary_view import SourceSummaryBrowser
            view = SourceSummaryBrowser(dialog)
            view.setObjectName("sourceDetailText")
            view.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            view.setViewportMargins(8, 4, 8, 4)
            view.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            view.setOpenExternalLinks(False)
            view_row = dict(payload)
            window._connect_source_summary_links(view, view_row)
            window._render_source_summary(view, view_row)
            layout.addWidget(view)
            if source_correction_target_loader is not None and source_correction_command_builder is not None:
                split = QtWidgets.QPushButton(text["split_source"], dialog)
                split.clicked.connect(lambda: window._open_source_correction(window._run_dir, str(payload.get("ref_id") or "")))
                layout.addWidget(split, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
            close = QtWidgets.QPushButton("OK", dialog)
            close.clicked.connect(dialog.accept)
            layout.addWidget(close, 0, QtCore.Qt.AlignmentFlag.AlignRight)
            dialog.exec()
            dialog.deleteLater()

    return SourcesDetailsController


def build_sources_details_controller(window, QtCore, QtWidgets, **dependencies):
    return _sourcesdetailscontroller_class(QtCore, QtWidgets)(window, **dependencies)
