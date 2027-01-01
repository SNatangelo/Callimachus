"""Sources and Claims page widget builders for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache


@lru_cache(maxsize=None)
def _sourcespagecontroller_class(QtCore, QtWidgets):
    class SourcesPageController:
        def __init__(self, window, *, source_correction_command_builder, source_correction_target_loader, text):
            self.window = window
            self.source_correction_command_builder = source_correction_command_builder
            self.source_correction_target_loader = source_correction_target_loader
            self.text = text

        def _build_source_page(self):
            window = self.window
            source_correction_command_builder = self.source_correction_command_builder
            source_correction_target_loader = self.source_correction_target_loader
            text = self.text
            source_page = QtWidgets.QWidget(window.analysis_results_pages)
            right = QtWidgets.QVBoxLayout(source_page)
            right.setContentsMargins(0, 0, 0, 0)
            filters = QtWidgets.QHBoxLayout()
            window.source_search = QtWidgets.QLineEdit(source_page)
            window.source_search.setPlaceholderText(text["search_sources"])
            window.source_search.textChanged.connect(window._reset_source_page)
            filters.addWidget(window.source_search, 1)
            window.source_filter = QtWidgets.QComboBox(source_page)
            window.source_filter.addItems((text["all"], text["fulltext"], text["abstract"], text["no_text"]))
            window.source_filter.currentTextChanged.connect(window._reset_source_page)
            filters.addWidget(window.source_filter)
            window.source_phase_filter = QtWidgets.QComboBox(source_page)
            for label, value in (
                (text["all"], ""),
                (text["phase_parse"], "parse"),
                (text["phase_resolve"], "resolve"),
                (text["phase_fetch"], "fetch"),
                (text["phase_verify"], "verify"),
            ):
                window.source_phase_filter.addItem(label, value)
            window.source_phase_filter.currentTextChanged.connect(window._reset_source_page)
            filters.addWidget(window.source_phase_filter)
            right.addLayout(filters)
            window.source_correction_status = QtWidgets.QLabel(source_page)
            window.source_correction_status.setObjectName("sourceCorrectionStatus")
            window.source_correction_status.setWordWrap(True)
            window.source_correction_status.hide()
            right.addWidget(window.source_correction_status)
            window.source_table = QtWidgets.QTableWidget(0, 9, source_page)
            window.source_table.setObjectName("sourceTable")
            window.source_table.setHorizontalHeaderLabels((text["source_number"], text["source"], text["source_phase"], text["source_status"], text["text_availability"], text["risk_signal"], text["review_labels"], text["result"], text["details"]))
            window.source_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
            window.source_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
            window.source_table.setAlternatingRowColors(True)
            window.source_table.verticalHeader().setVisible(False)
            source_header = window.source_table.horizontalHeader()
            source_header.setSectionsClickable(True)
            source_header.setSortIndicatorShown(True)
            source_header.sectionClicked.connect(window._sort_sources)
            source_header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            source_header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
            for index in range(2, 9):
                window.source_table.horizontalHeader().setSectionResizeMode(index, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            from core.gui.shell.resize import install_table_resize
            from PySide6 import QtGui
            from ..presentation.source_outcomes import source_label_column_minimums
            install_table_resize(
                window.source_table, QtCore, QtWidgets, stretch_last_section=True,
                preferred_minimum_widths=source_label_column_minimums(QtGui, window, text),
            )
            window.source_table.cellDoubleClicked.connect(window._show_source_details)
            window.source_table.cellClicked.connect(
                lambda row, column: (
                    window._show_source_details(row, column) if column == 8 else None
                )
            )
            window.source_stack = QtWidgets.QStackedWidget(source_page)
            window.source_stack.addWidget(window.source_table)
            window.source_stack.addWidget(window._skeleton_widget(source_page, kind="sources"))
            from ..presentation.desktop_layout import empty_state
            window.source_stack.addWidget(empty_state(source_page, QtCore, QtWidgets, text["atlas_empty_sources"]))
            right.addWidget(window.source_stack, 1)
            window.source_more_button = QtWidgets.QPushButton(text["show_more"], source_page)
            window.source_more_button.setObjectName("loadMoreStrip")
            window.source_more_button.setProperty("analysisSourceFooter", True)
            window.source_more_button.clicked.connect(window._show_more_sources)
            window.source_more_button.hide()
            right.addWidget(window.source_more_button)
            window.source_table.verticalScrollBar().valueChanged.connect(
                lambda _value: window._load_more_near_bottom("source")
            )
            return source_page

        def _build_claims_page(self):
            window = self.window
            text = self.text
            claim_page = QtWidgets.QWidget(window.analysis_results_pages)
            claim_layout = QtWidgets.QVBoxLayout(claim_page)
            claim_layout.setContentsMargins(0, 8, 0, 0)
            window.claim_search = QtWidgets.QLineEdit(claim_page)
            window.claim_search.setPlaceholderText(text["search_claims"])
            window.claim_search.textChanged.connect(window._render_claim_results)
            claim_layout.addWidget(window.claim_search)
            window.claim_results_note = QtWidgets.QLabel(claim_page)
            window.claim_results_note.setObjectName("mutedText")
            window.claim_results_note.setWordWrap(True)
            claim_layout.addWidget(window.claim_results_note)
            claim_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical, claim_page)
            window.claim_tree = QtWidgets.QTreeWidget(claim_splitter)
            window.claim_tree.setObjectName("claimResultsTree")
            window.claim_tree.setColumnCount(3)
            window.claim_tree.setHeaderLabels((
                text["claim_column_source"], text["claim_column_outcome"],
                text["claim_column_status"],
            ))
            window.claim_tree.setSelectionBehavior(
                QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
            )
            window.claim_tree.setEditTriggers(
                QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
            )
            window.claim_tree.setUniformRowHeights(False)
            window.claim_tree.setWordWrap(True)
            window.claim_tree.header().setSectionResizeMode(
                0, QtWidgets.QHeaderView.ResizeMode.Stretch,
            )
            window.claim_tree.header().setSectionResizeMode(
                1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents,
            )
            window.claim_tree.header().setSectionResizeMode(
                2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents,
            )
            window.claim_tree.itemSelectionChanged.connect(
                window._show_claim_result_selection
            )
            claim_splitter.addWidget(window.claim_tree)
            claim_details = QtWidgets.QWidget(claim_splitter)
            claim_details_layout = QtWidgets.QVBoxLayout(claim_details)
            claim_details_layout.setContentsMargins(0, 0, 0, 0)
            window.claim_source_button = QtWidgets.QPushButton(
                text["claim_open_source"], claim_details,
            )
            window.claim_source_button.clicked.connect(window._open_claim_source)
            window.claim_source_button.hide()
            claim_details_layout.addWidget(window.claim_source_button, 0, QtCore.Qt.AlignmentFlag.AlignRight)
            window.claim_detail_view = QtWidgets.QTextBrowser(claim_details)
            window.claim_detail_view.setObjectName("claimResultDetails")
            window.claim_detail_view.setOpenLinks(False)
            window.claim_detail_view.setOpenExternalLinks(False)
            window.claim_detail_view.setReadOnly(True)
            window.claim_detail_view.setPlaceholderText(text["claim_select_result"])
            claim_details_layout.addWidget(window.claim_detail_view, 1)
            window.claim_explanation_button = QtWidgets.QPushButton(
                text["claim_expand_explanation"], claim_details,
            )
            window.claim_explanation_button.setCheckable(True)
            window.claim_explanation_button.toggled.connect(
                lambda visible: window._set_claim_disclosure(
                    "explanation", visible,
                )
            )
            window.claim_explanation_button.hide()
            claim_details_layout.addWidget(window.claim_explanation_button)
            window.claim_explanation_view = QtWidgets.QTextBrowser(claim_details)
            window.claim_explanation_view.setObjectName("claimRecordedExplanation")
            window.claim_explanation_view.setReadOnly(True)
            window.claim_explanation_view.hide()
            claim_details_layout.addWidget(window.claim_explanation_view)
            window.claim_evidence_button = QtWidgets.QPushButton(
                text["claim_expand_evidence"], claim_details,
            )
            window.claim_evidence_button.setCheckable(True)
            window.claim_evidence_button.toggled.connect(
                lambda visible: window._set_claim_disclosure("evidence", visible)
            )
            window.claim_evidence_button.hide()
            claim_details_layout.addWidget(window.claim_evidence_button)
            window.claim_evidence_view = QtWidgets.QTextBrowser(claim_details)
            window.claim_evidence_view.setObjectName("claimEvidenceDetails")
            window.claim_evidence_view.setReadOnly(True)
            window.claim_evidence_view.hide()
            claim_details_layout.addWidget(window.claim_evidence_view)
            claim_splitter.addWidget(claim_details)
            claim_splitter.setStretchFactor(0, 2)
            claim_splitter.setStretchFactor(1, 3)
            claim_layout.addWidget(claim_splitter, 1)
            return claim_page

        def _selected_fetch_pending_ref(self) -> str | None:
            window = self.window
            row = window.source_table.currentRow()
            item = window.source_table.item(row, 0) if row >= 0 else None
            payload = item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None
            ref_id = payload.get("ref_id") if isinstance(payload, Mapping) else None
            if ref_id is None or str(ref_id) not in window._fetch_pending_ref_ids:
                return None
            return str(ref_id)

    return SourcesPageController


def build_sources_page_controller(window, QtCore, QtWidgets, **dependencies):
    return _sourcespagecontroller_class(QtCore, QtWidgets)(window, **dependencies)
