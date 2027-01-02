# core/gui/guided/detail_panel.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch source detail panel (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache
import json

from .detail_panel_texts import _tier_label
from .fields import _doi_href, _field_value_html
from .identity_warning_confirm import guidance as identity_warning_guidance
from .identity_warning_confirm import rejected_warnings


@lru_cache(maxsize=None)
def build_detail_panel_controller(QtCore, QtGui, QtWidgets, ElidedLabel):
    class DetailPanelController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def detail_panel(self, name: str):
            window = self._window
            labels = self._labels
            panel = QtWidgets.QWidget(window.tabs)
            layout = QtWidgets.QVBoxLayout(panel)
            layout.setContentsMargins(8, 7, 8, 7)
            layout.setSpacing(6)
            if name == "Preview":
                layout.setContentsMargins(6, 5, 6, 5)
                layout.setSpacing(4)
            headline = QtWidgets.QLabel(panel)
            headline.setObjectName("detailHeadline")
            headline.setWordWrap(True)
            message = None
            if name == "Resolved":
                message = QtWidgets.QLabel(panel)
                message.setObjectName("detailMessage")
                message.setWordWrap(True)
                message.setTextInteractionFlags(
                    QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
                )
            instructions_button = QtWidgets.QPushButton(panel)
            instructions_button.setObjectName("instructionsButton")
            instructions_button.setText(labels["guided_fetch_instructions"])
            instructions_button.setIcon(window.style().standardIcon(
                QtWidgets.QStyle.StandardPixmap.SP_MessageBoxQuestion
            ))
            instructions_button.setToolTip(labels["guided_fetch_instructions_tooltip"])
            instructions_button.setAccessibleName(labels["guided_fetch_instructions"])
            raw_button = QtWidgets.QPushButton(
                labels["guided_fetch_show_original_json"], panel
            )
            raw_button.setObjectName("rawJsonButton")
            headline_controls = QtWidgets.QHBoxLayout()
            headline_controls.addWidget(instructions_button)
            headline_controls.addStretch()
            headline_controls.addWidget(raw_button)
            class _FieldList(QtWidgets.QWidget):
                """Full-width list of muted labels above selectable values."""

                def __init__(self, parent, object_name, *, link_doi=False):
                    super().__init__(parent)
                    self.setObjectName(object_name)
                    self._link_doi = link_doi
                    self._rows = []
                    self._cells = []
                    self._link_color = None
                    self._box = QtWidgets.QVBoxLayout(self)
                    self._box.setContentsMargins(0, 0, 0, 0)
                    self._box.setSpacing(8)

                def set_rows(self, rows):
                    new_rows = [(str(label), str(value)) for label, value in rows]
                    if new_rows == self._rows and len(self._cells) == len(new_rows):
                        # Unchanged data keeps its widgets: rebuilding them
                        # flickers and resets the enclosing scroll position.
                        return
                    for cell, _name, _value in self._cells:
                        self._box.removeWidget(cell)
                        cell.setParent(None)
                        cell.deleteLater()
                    self._cells = []
                    self._rows = new_rows
                    for label, value in self._rows:
                        cell = QtWidgets.QWidget(self)
                        cell.setObjectName("detailFieldRow")
                        cell_layout = QtWidgets.QVBoxLayout(cell)
                        cell_layout.setContentsMargins(0, 0, 0, 0)
                        cell_layout.setSpacing(1)
                        name_label = QtWidgets.QLabel(label, cell)
                        name_label.setObjectName("detailFieldLabel")
                        name_label.setWordWrap(True)
                        value_label = QtWidgets.QLabel(cell)
                        value_label.setObjectName("detailFieldValue")
                        value_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
                        value_label.setWordWrap(True)
                        value_label.setTextInteractionFlags(
                            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
                            | QtCore.Qt.TextInteractionFlag.LinksAccessibleByMouse
                        )
                        value_label.setOpenExternalLinks(False)
                        value_label.linkActivated.connect(_open_doi_link)
                        value_label.setText(self._value_html(label, value))
                        cell_layout.addWidget(name_label)
                        cell_layout.addWidget(value_label)
                        self._box.addWidget(cell)
                        self._cells.append((cell, name_label, value_label))
                    self.apply_link_color(self._link_color)
                    self.updateGeometry()

                def _value_html(self, label, value):
                    href = (
                        _doi_href(value)
                        if self._link_doi and label == "DOI" else None
                    )
                    return _field_value_html(value, href, self._link_color)

                def apply_link_color(self, color):
                    self._link_color = color
                    if color is None:
                        return
                    for (label, value), (_cell, _name, value_label) in zip(
                        self._rows, self._cells
                    ):
                        value_label.setText(self._value_html(label, value))
                        palette = value_label.palette()
                        palette.setColor(
                            QtGui.QPalette.ColorRole.Link, QtGui.QColor(color)
                        )
                        value_label.setPalette(palette)

                def field_count(self) -> int:
                    return len(self._rows)

                def field_rows(self):
                    return list(self._rows)

                def label_widget(self, index):
                    return self._cells[index][1]

                def value_label(self, index):
                    return self._cells[index][2]

            def _open_doi_link(href: str):
                if href.startswith("https://doi.org/10."):
                    QtGui.QDesktopServices.openUrl(QtCore.QUrl(href))

            fields = _FieldList(panel, "detailFields", link_doi=(name == "Parsed"))
            if name == "Preview":
                # Keep these recorded metadata rows and raw payload available,
                # while giving the actual source text the full preview surface.
                fields.setVisible(False)
            evidence_group = None
            evidence_fields = None
            if name == "Resolved":
                evidence_group = QtWidgets.QGroupBox(
                    labels["guided_fetch_evidence_details"], panel
                )
                evidence_group.setObjectName("findingEvidenceGroup")
                evidence_group.setCheckable(True)
                evidence_group.setChecked(False)
                evidence_layout = QtWidgets.QVBoxLayout(evidence_group)
                evidence_layout.setContentsMargins(8, 4, 8, 6)
                evidence_layout.setSpacing(2)
                evidence_fields = _FieldList(evidence_group, "findingEvidenceFields")
                evidence_fields.setVisible(False)
                evidence_group.toggled.connect(evidence_fields.setVisible)
                evidence_layout.addWidget(evidence_fields)
            raw_button.clicked.connect(
                lambda checked=False, panel_name=name: window._show_raw_json(panel_name)
            )
            instructions_button.clicked.connect(window._show_instructions)
            layout.addWidget(headline)
            if message is not None:
                layout.addWidget(message)
            if evidence_group is not None:
                layout.addWidget(evidence_group)
            layout.addWidget(fields, 1)
            if name == "Preview":
                preview_title = ElidedLabel(panel)
                preview_title.setObjectName("previewSourceTitle")
                preview_title.setWordWrap(False)
                preview_title.setSizePolicy(
                    QtWidgets.QSizePolicy.Policy.Ignored,
                    QtWidgets.QSizePolicy.Policy.Fixed,
                )
                preview_title.setMinimumWidth(0)
                preview_tier_button = QtWidgets.QPushButton(panel)
                preview_tier_button.setObjectName("previewTierButton")
                preview_tier_button.setMinimumWidth(0)
                preview_tier_button.clicked.connect(window._open_parsed_text_viewer)
                stack = QtWidgets.QStackedWidget(panel)
                stack.setObjectName("previewStack")
                loader = QtWidgets.QWidget(stack)
                loader.setObjectName("previewLoadingSkeleton")
                loader_layout = QtWidgets.QVBoxLayout(loader)
                loader_layout.setContentsMargins(18, 18, 18, 18)
                loader_layout.setSpacing(13)
                from ..presentation.loading import make_loading_bar
                animations = []
                for index in range(6):
                    bar, animation = make_loading_bar(
                        QtCore, QtGui, QtWidgets, loader,
                        lambda: window._dark_theme,
                        duration=900 + index * 80,
                    )
                    bar.setObjectName("previewSkeletonBar")
                    bar.setFixedHeight(20 if index % 3 == 0 else 14)
                    bar.setMaximumWidth(560 if index % 3 == 0 else 350 + index * 18)
                    animations.append(animation)
                    loader_layout.addWidget(bar)
                loader_layout.addStretch()
                preview = QtWidgets.QPlainTextEdit(panel)
                preview.setObjectName("previewText")
                preview.setReadOnly(True)
                preview.setHorizontalScrollBarPolicy(
                    QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
                )
                preview.setLineWrapMode(
                    QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth
                )
                preview.setWordWrapMode(
                    QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
                )
                stack.addWidget(loader)
                stack.addWidget(preview)
                stack.setCurrentWidget(preview)
                stack.setMinimumHeight(100)
                preview.setMinimumHeight(100)
                preview_heading_row = QtWidgets.QHBoxLayout()
                preview_heading_row.setSpacing(7)
                preview_icon = QtWidgets.QLabel(panel)
                preview_icon.setObjectName("previewDocumentIcon")
                preview_icon.setFixedSize(20, 20)
                preview_heading_row.addWidget(preview_icon)
                preview_heading_row.addWidget(preview_title, 1)
                preview_heading_row.addWidget(preview_tier_button)
                layout.addLayout(preview_heading_row)
                layout.addWidget(stack, 1)
            else:
                preview_title = None
                preview_tier_button = None
                preview = None
                stack = None
                loader = None
                animations = []
            layout.addLayout(headline_controls)
            return panel, {
                "headline": headline,
                "message": message,
                "headline_controls": headline_controls,
                "fields": fields,
                "evidence_group": evidence_group,
                "evidence_fields": evidence_fields,
                "raw": "",
                "button": raw_button,
                "preview": preview,
                "preview_heading": preview_tier_button,
                "preview_tier_button": preview_tier_button,
                "preview_title": preview_title,
                "preview_stack": stack,
                "preview_loader": loader,
                "preview_animations": animations,
            }

        def show_raw_json(self, name: str):
            window = self._window
            labels = self._labels
            window._show_text_dialog(
                labels["guided_fetch_original_audit_json"],
                window._detail_views[name]["raw"],
            )

        def show_instructions(self):
            window = self._window
            labels = self._labels
            task = window.selection_guidance.text()
            window._show_text_dialog(
                labels["guided_fetch_instructions"],
                f"{task}\n\n" + labels.get(
                    "guided_fetch_instructions_text",
                    "Provide only the exact cited work. Full text is an authentic document "
                    "containing the work; Abstract is an authentic abstract or bibliographic "
                    "record when full text is unavailable. Use Open in browser, then confirm the "
                    "exact source in the Callimachus browser extension. Guided fetch asks you to "
                    "review the captured file before it is staged. {install} Pending identity "
                    "decisions must be completed in the extension before Continue / skip "
                    "remaining. That button can record unresolved retrievals as waived; "
                    "Callimachus never fills in missing source text.",
                ).format(install=labels["guided_fetch_extension_install_instructions"]),
            )

        def show_text_dialog(self, title: str, text: str):
            window = self._window
            dialog = QtWidgets.QDialog(window)
            dialog.setWindowTitle(title)
            dialog.setMinimumSize(520, 320)
            dialog.resize(720, 520)
            layout = QtWidgets.QVBoxLayout(dialog)
            viewer = QtWidgets.QPlainTextEdit(dialog)
            viewer.setReadOnly(True)
            viewer.setPlainText(text)
            layout.addWidget(viewer)
            close_button = QtWidgets.QPushButton(
                self._labels.get("guided_fetch_parsed_text_close", "Close"), dialog
            )
            close_button.clicked.connect(dialog.accept)
            layout.addWidget(close_button, 0, QtCore.Qt.AlignmentFlag.AlignRight)
            dialog.exec()
            dialog.deleteLater()

        def selected(self, preserve_tab: bool = False):
            window = self._window
            labels = self._labels
            selected = window.table.selectedItems()
            window._update_next_unresolved_button()
            if not selected:
                window._current_ref_id = None
                window._selected_preview_path = None
                window._clear_preview()
                window._clear_parsed_text_viewer()
                window._set_identity_selection_style(None)
                window.selected_source_heading.set_full_text("")
                window.selection_guidance.setText(
                    labels["guided_fetch_no_sources_match"]
                    if window._model.rows()
                    else labels["guided_fetch_select_reference"]
                )
                for view in window._detail_views.values():
                    view["headline"].clear()
                    if view.get("message") is not None:
                        view["message"].clear()
                    view["fields"].set_rows([])
                    if view.get("evidence_group") is not None:
                        view["evidence_group"].setVisible(False)
                        view["evidence_fields"].set_rows([])
                    view["raw"] = "{}"
                    if view.get("preview_title") is not None:
                        view["preview_title"].set_full_text("")
                        view["preview_tier_button"].setText(
                            labels["guided_fetch_tab_preview"]
                        )
                        view["preview_tier_button"].setEnabled(False)
                window._set_staged_preview_height(False)
                window.upload_source_button.setEnabled(False)
                window.open_in_browser_button.setEnabled(False)
                window.open_in_system_browser_button.setEnabled(False)
                window.install_extension_button.setEnabled(
                    not window._proceed_preparing
                    and not window._extension_status_waiting
                    and not window._extension_status_setup_pending
                    and window._browser_install_thread is None
                )
                window.discard_source_button.setEnabled(False)
                window.identity_review_panel.setVisible(False)
                window.tabs.setTabEnabled(window._identity_review_tab, False)
                window.tabs.setTabIcon(window._identity_review_tab, QtGui.QIcon())
                window.tabs.tabBar().setTabTextColor(window._identity_review_tab, QtGui.QColor())
                window._show_queued_status("")
                window._update_proceed_button()
                if preserve_tab:
                    return
                return
            ref_id = selected[0].data(QtCore.Qt.ItemDataRole.UserRole)
            if not isinstance(ref_id, str):
                return
            if window.table.isRowHidden(selected[0].row()):
                first_visible = next(
                    (index for index in range(window.table.rowCount())
                     if not window.table.isRowHidden(index)),
                    None,
                )
                if first_visible is None:
                    window.table.clearSelection()
                else:
                    window.table.selectRow(first_visible)
                return
            selected_tab = window.tabs.currentIndex() if preserve_tab else None
            window._set_identity_selection_style(ref_id)
            selected_row = window._model.row(ref_id)
            # The panel title is the work itself, without a number prefix.
            source_heading = selected_row.title or labels["guided_fetch_title_unavailable"]
            window.selected_source_heading.set_full_text(source_heading)
            detail = window._model.detail_panels(ref_id, labels=labels)
            preview_raw = detail.get("Preview", {}).get("raw", {})
            preview_path = preview_raw.get("path")
            preview_kind = preview_raw.get("kind")
            staged_source = window._staged_source_records.get(ref_id)
            if staged_source is not None and not isinstance(preview_path, str):
                preview_path = staged_source["file_path"].strip()
                preview_kind = "guided_source_staged"
                preview_raw = {
                    "kind": preview_kind,
                    "path": preview_path,
                    "display_name": staged_source["display_name"].strip(),
                    "source_tier": staged_source.get("source_tier"),
                    "sha256": staged_source.get("sha256"),
                    "byte_count": staged_source.get("byte_count"),
                }
                preview_detail = dict(detail.get("Preview", {}))
                preview_detail["raw"] = preview_raw
                unknown = labels.get("guided_fetch_row_unknown", "Unknown")
                staged_tier = preview_raw["source_tier"]
                preview_detail["rows"] = [
                    (labels.get("guided_fetch_row_file_name", "File name"),
                     preview_raw["display_name"]),
                    (labels.get("guided_fetch_identity_source_tier", "Source tier"),
                     (staged_tier and _tier_label(staged_tier, labels=labels)) or unknown),
                    ("SHA-256", preview_raw["sha256"]
                     or labels.get("unavailable", "Unavailable")),
                    (labels.get("guided_fetch_row_bytes", "Bytes"),
                     preview_raw["byte_count"]
                     if preview_raw["byte_count"] is not None else unknown),
                ]
                detail = {**detail, "Preview": preview_detail}
            if not isinstance(preview_path, str):
                preview_path = None
            if ref_id != window._current_ref_id or preview_path != window._selected_preview_path:
                window._clear_preview()
                window._clear_parsed_text_viewer()
            window._current_ref_id = ref_id
            window._selected_preview_path = preview_path
            for name, payload in detail.items():
                view = window._detail_views[name]
                if name == "Preview":
                    pending_preview_copy = {
                        "guided_ocr_staged": labels[
                            "guided_fetch_pending_ocr_admission"
                        ],
                        "guided_source_staged": labels[
                            "guided_fetch_pending_source_admission"
                        ],
                    }.get(preview_kind)
                    view["headline"].setText(pending_preview_copy or "")
                    view["headline"].setVisible(bool(pending_preview_copy))
                    window._set_staged_preview_height(bool(pending_preview_copy))
                elif (
                    name == "Acquired"
                    and ref_id in window._queued_sources
                    and ref_id in window._browser_capture_ids_by_ref
                    and ref_id not in window._staged_ocr_refs
                ):
                    view["headline"].setText(labels["guided_fetch_browser_source_ready"])
                else:
                    view["headline"].setText(payload["headline"])
                if view.get("message") is not None:
                    view["message"].setText(payload["message"])
                    view["message"].setVisible(bool(payload["message"]))
                if name == "Preview":
                    preview_tier = preview_raw.get("source_tier")
                    if preview_kind == "guided_ocr_staged":
                        preview_tier = "fulltext"
                    elif preview_tier not in {"fulltext", "abstract"}:
                        preview_tier = selected_row.status
                    preview_heading = view["preview_heading"]
                    preview_heading.setText(
                        labels[preview_tier]
                        if preview_tier in {"fulltext", "abstract"}
                        else labels["guided_fetch_tab_preview"]
                    )
                    preview_heading.setEnabled(True)
                    view["preview_title"].set_full_text(selected_row.title or "")
                    preview_heading.setAccessibleName(
                        labels.get(
                            "guided_fetch_preview_open_accessible",
                            "Open {tier} parsed text for {title}",
                        ).format(tier=preview_heading.text(), title=selected_row.title)
                    )
                    preview_heading.setToolTip(
                        labels.get(
                            "guided_fetch_preview_open_tooltip",
                            "Open the complete parsed text for {title}",
                        ).format(title=selected_row.title)
                    )
                    view["headline"].setToolTip(pending_preview_copy or "")
                view["raw"] = json.dumps(
                    payload["raw"],
                    indent=2,
                    ensure_ascii=False,
                    sort_keys=True,
                    default=str,
                )
                view["fields"].set_rows(payload["rows"])
                evidence_group = view.get("evidence_group")
                evidence_fields = view.get("evidence_fields")
                if evidence_group is not None and evidence_fields is not None:
                    evidence_rows = payload.get("evidence_rows") or []
                    evidence_group.setVisible(bool(evidence_rows))
                    evidence_fields.set_rows(evidence_rows)
            if (
                window._compact_drawer_mode
                and window.tabs.currentWidget() is not window._preview_tab_widget
            ):
                window._apply_detail_tab_height()
            if window.tabs.currentWidget() is window._preview_tab_widget:
                window._request_preview()
            review = window._model.identity_review(ref_id)
            can_submit = window._model.can_submit_source(ref_id)
            selected_row = window._model.row(ref_id)
            can_request_fulltext = window._model.can_request_fulltext(
                ref_id, allow_flagged_no_text=True,
            )
            can_replace_fulltext = (
                selected_row.status == "fulltext"
                and window._model.can_request_fulltext(ref_id, replace_existing=True)
            )
            source_mutation = window._source_mutation_for_ref(ref_id)
            fetch_action_available = (
                can_submit or can_request_fulltext or can_replace_fulltext
            )
            window.open_in_browser_button.setEnabled(
                (fetch_action_available or review is not None)
                and not window._proceed_preparing
            )
            window.open_in_system_browser_button.setEnabled(
                window._system_browser_url(ref_id) is not None
                and not window._proceed_preparing
            )
            window.upload_source_button.setEnabled(
                review is None
                and fetch_action_available
                and source_mutation is None
                and not window._preflight_busy()
                and not window._proceed_preparing
            )
            window.install_extension_button.setEnabled(
                not window._proceed_preparing
                and not window._extension_status_waiting
                and not window._extension_status_setup_pending
                and window._browser_install_thread is None
            )
            guidance = window._model.action_guidance(ref_id, labels=labels)
            if (
                not fetch_action_available
                and window._answer_withdrawal_controller.recorded_answer(ref_id) is not None
            ):
                guidance = labels["guided_fetch_withdraw_answer_guidance"]
            warning_codes = rejected_warnings(window._model.entry(ref_id))
            rejection = (
                identity_warning_guidance(warning_codes, labels) if warning_codes
                else window._model.rejected_source_guidance(ref_id, labels=labels)
            )
            guidance_parts = [rejection or guidance]
            compatibility_notice = window._model.browser_compatibility_notice(
                ref_id, labels=labels
            )
            if compatibility_notice:
                guidance_parts.append(compatibility_notice)
            window.selection_guidance.setText("\n\n".join(guidance_parts))
            window._show_identity_review(ref_id)
            window._update_proceed_button()
            window.discard_source_button.setEnabled(
                can_submit
                and (
                    (window._discard_source is not None and ref_id in window._queued_sources)
                    or (
                        source_mutation is not None
                        and source_mutation.get("action") == "stage"
                        and source_mutation is not window._source_mutation_active_request
                    )
                )
                and not window._identity_operation_busy()
                and not window._proceed_preparing
                and not (
                    source_mutation is not None
                    and source_mutation is window._source_mutation_active_request
                )
            )
            window._show_queued_status(ref_id)
            QtCore.QTimer.singleShot(0, window, window._update_action_layouts)
            if selected_tab is not None:
                restore_tab = selected_tab
                if not window.tabs.isTabEnabled(restore_tab):
                    restore_tab = 0
                window.tabs.setCurrentIndex(restore_tab)

        def detail_tab_changed(self, _index: int):
            window = self._window
            window._apply_detail_tab_height()
            if window.tabs.currentWidget() is window._preview_tab_widget:
                window._request_preview()
            else:
                window._clear_preview()

    return DetailPanelController
