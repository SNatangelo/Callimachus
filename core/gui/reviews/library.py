# core/gui/library_review.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Review dialog for files imported into the user Library.

Imported papers are grouped as Ready to save, Needs your review and Could not
read.  Each row shows how it was identified (or why it needs checking) and opens
the identity correction inline.  Only confirmed rows are ever saved.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .library_identity_editor import authors_text as _authors_text, build_identity_editor
from .library_reasons import _method_label, _row_key, _row_reason_text, library_reason_text  # noqa: F401
from .library_review_style import _ACCENT, _CHIPS, _GROUPS, _STRONG, _TONES, review_dialog_stylesheet

_COMPACT_WIDTH = 560
_WIDE_WIDTH = 900
_CHOICE_CODES = frozenset({
    "multiple_identifiers", "choose_doi", "choose_pmid", "choose_identifier", "multiple_matches",
})


def QtGui_():
    from PySide6 import QtGui

    return QtGui


def create_library_review_dialog(QtCore, QtWidgets, text, rows: Sequence[Mapping[str, Any]], parent=None):
    """Create a Qt dialog while keeping PySide optional at module import time."""
    from ..presentation.library_rows import elided_label

    class _StatusLabel(QtWidgets.QLabel):
        """Shows itself only while it has something to say."""

        def setText(self, value):  # noqa: N802
            super().setText(value)
            self.setVisible(bool(value))

    def _status_label(parent_widget):
        label = _StatusLabel(parent_widget)
        label.setObjectName("libraryIdentityStatus")
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setVisible(False)
        return label

    class LibraryReviewDialog(QtWidgets.QDialog):
        save_requested = QtCore.Signal(object)
        identity_requested = QtCore.Signal(object, str, str)
        file_open_requested = QtCore.Signal(str)

        identity_fields = (
            ("title", "Title"),
            ("authors", "Authors"),
            ("year", "Year"),
            ("doi", "Doi"),
            ("pmid", "Pmid"),
            ("pmcid", "Pmcid"),
            ("arxiv_id", "Arxiv"),
            ("isbn", "Isbn"),
        )

        def __init__(self):
            super().__init__(parent)
            self.setObjectName("libraryReviewDialog")
            self.setWindowTitle(text["library_review_title"])
            self.resize(920, 660)
            self._rows = [dict(row) for row in rows]
            self._dark = False
            self._busy = False
            self._compact = False
            self._identity_editor = None
            self._identity_index = None
            self._identity_available = False
            self._identity_request_index = None
            self._identity_lookup = False
            self._accepted_identity_snapshots = {}
            self._row_widgets = []
            self._group_headers = {}

            layout = QtWidgets.QVBoxLayout(self)
            layout.setContentsMargins(20, 18, 20, 16)
            layout.setSpacing(10)
            head = QtWidgets.QHBoxLayout()
            titles = QtWidgets.QVBoxLayout()
            titles.setSpacing(2)
            self.heading = QtWidgets.QLabel(text["library_review_heading"], self)
            self.heading.setObjectName("libraryReviewHeading")
            self.heading.setWordWrap(True)
            titles.addWidget(self.heading)
            self.subtitle = QtWidgets.QLabel(text["library_review_subtitle"], self)
            self.subtitle.setObjectName("libraryReviewSubtitle")
            self.subtitle.setWordWrap(True)
            titles.addWidget(self.subtitle)
            head.addLayout(titles, 1)
            self.close_icon_button = QtWidgets.QToolButton(self)
            self.close_icon_button.setObjectName("libraryReviewClose")
            self.close_icon_button.setFixedSize(32, 32)
            self.close_icon_button.setIconSize(QtCore.QSize(18, 18))
            self.close_icon_button.setToolTip(text["library_close_dialog"])
            self.close_icon_button.setAccessibleName(text["library_close_dialog"])
            self.close_icon_button.clicked.connect(self.close)
            head.addWidget(self.close_icon_button, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            layout.addLayout(head)
            self.status = QtWidgets.QLabel("", self)
            self.status.setObjectName("libraryReviewStatus")
            self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.status.setWordWrap(True)
            layout.addWidget(self.status)
            self.progress_bar = QtWidgets.QProgressBar(self)
            self.progress_bar.setObjectName("libraryImportProgressBar")
            self.progress_bar.setFormat(text["library_progress_count"])
            self.progress_bar.setAccessibleName(text["library_saving"])
            self.progress_bar.hide()
            layout.addWidget(self.progress_bar)

            self.scroll = QtWidgets.QScrollArea(self)
            self.scroll.setObjectName("libraryReviewScroll")
            self.scroll.setWidgetResizable(True)
            self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._content = QtWidgets.QWidget(self.scroll)
            self._content.setObjectName("libraryReviewContent")
            self._content_layout = QtWidgets.QVBoxLayout(self._content)
            self._content_layout.setContentsMargins(0, 0, 0, 0)
            self._content_layout.setSpacing(0)
            self.scroll.setWidget(self._content)
            layout.addWidget(self.scroll, 1)

            self.select_all = QtWidgets.QCheckBox(self)
            self.select_all.setObjectName("librarySelectAll")
            self.select_all.setTristate(True)
            self.select_all.setAccessibleName(text["library_select_all_ready"])
            self.select_all.setToolTip(text["library_select_all_ready"])
            self.select_all.clicked.connect(self._toggle_all)

            for key, title_key, _icon_key in _GROUPS:
                header = self._make_group_header(key, text[title_key])
                self._group_headers[key] = header
            for index in range(len(self._rows)):
                self._row_widgets.append(self._make_row(index))

            footer = QtWidgets.QHBoxLayout()
            footer.setSpacing(10)
            self.footer_label = QtWidgets.QLabel("", self)
            self.footer_label.setObjectName("libraryReviewFooter")
            self.footer_label.setWordWrap(True)
            footer.addWidget(self.footer_label, 1)
            self.close_button = QtWidgets.QPushButton(text["close"], self)
            self.close_button.clicked.connect(self.close)
            footer.addWidget(self.close_button)
            self.save_button = QtWidgets.QPushButton(text["library_save_papers_none"], self)
            self.save_button.setObjectName("primaryButton")
            self._save_available = True
            self.save_button.clicked.connect(self._request_save)
            footer.addWidget(self.save_button)
            self._footer_layout = footer
            layout.addLayout(footer)

            # Papers identified from local evidence start selected.
            for index in self._eligible_indices():
                self._row_widgets[index].checkbox.setChecked(True)
            self._refresh_all()
            self._relayout()
            self._refresh_icons()

        # ------------------------------------------------------------ building

        def _make_group_header(self, key: str, title: str):
            header = QtWidgets.QFrame(self._content)
            header.setObjectName("libraryReviewGroup")
            header.setProperty("tone", key)
            header_layout = QtWidgets.QHBoxLayout(header)
            header_layout.setContentsMargins(8, 12, 8, 6)
            header_layout.setSpacing(8)
            if key == "ready":
                header_layout.addWidget(self.select_all)
            header.icon = QtWidgets.QLabel(header)
            header.icon.setFixedSize(18, 18)
            header_layout.addWidget(header.icon)
            header.title = QtWidgets.QLabel(title.upper(), header)  # shortened when narrow
            header.title.setObjectName("libraryReviewGroupTitle")
            header.title.setProperty("tone", key)
            header.title.setWordWrap(True)  # long group names wrap instead of widening the list
            header.title.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
            header_layout.addWidget(header.title, 1)
            header.count = QtWidgets.QLabel("0", header)
            header.count.setObjectName("libraryReviewCount")
            header.count.setProperty("tone", key)
            header_layout.addWidget(header.count)
            return header

        def _make_row(self, index: int):
            row = QtWidgets.QFrame(self._content)
            row.setObjectName("libraryReviewRow")
            row.index = index
            row.editor = None
            outer = QtWidgets.QGridLayout(row)
            outer.setContentsMargins(8, 10, 8, 10)
            outer.setHorizontalSpacing(12)
            outer.setVerticalSpacing(6)
            row.checkbox = QtWidgets.QCheckBox(row)
            row.checkbox.setObjectName("libraryReviewCheck")
            row.checkbox.toggled.connect(lambda _checked: self._sync_selection())
            outer.addWidget(row.checkbox, 0, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            row.chevron = QtWidgets.QToolButton(row)
            row.chevron.setObjectName("libraryReviewChevron")
            row.chevron.setAutoRaise(True)
            row.chevron.setFixedSize(18, 20)
            row.chevron.setIconSize(QtCore.QSize(16, 16))
            row.chevron.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            row.chevron.clicked.connect(lambda _checked=False, i=index: self._toggle_identity_editor(i))
            outer.addWidget(row.chevron, 0, 1, QtCore.Qt.AlignmentFlag.AlignTop)
            block = QtWidgets.QVBoxLayout()
            block.setSpacing(2)
            title_line = QtWidgets.QHBoxLayout()
            title_line.setSpacing(6)
            row.title_icon = QtWidgets.QLabel(row)
            row.title_icon.setFixedSize(18, 18)
            row.title_icon.hide()
            title_line.addWidget(row.title_icon)
            row.title = elided_label(QtCore, QtWidgets, row, "", object_name="libraryReviewTitle")
            title_line.addWidget(row.title, 1)
            block.addLayout(title_line)
            row.meta = elided_label(QtCore, QtWidgets, row, "", object_name="libraryReviewMeta")
            block.addWidget(row.meta)
            reason_line = QtWidgets.QHBoxLayout()
            reason_line.setSpacing(6)
            row.reason_icon = QtWidgets.QLabel(row)
            row.reason_icon.setFixedSize(16, 16)
            reason_line.addWidget(row.reason_icon, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            row.reason = QtWidgets.QLabel("", row)
            row.reason.setObjectName("libraryReviewReason")
            row.reason.setWordWrap(True)
            row.reason.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            row.reason.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
            reason_line.addWidget(row.reason, 1)
            block.addLayout(reason_line)
            row.file_icon = QtWidgets.QLabel(row)
            row.file_icon.setFixedSize(16, 16)
            row.file_link = elided_label(QtCore, QtWidgets, row, "", link=True, object_name="libraryReviewFile")
            row.file_link.activated.connect(lambda i=index: self._open_row_file(i))
            file_line = QtWidgets.QHBoxLayout()
            file_line.setSpacing(5)
            block.addLayout(file_line)
            row.reason_line = reason_line
            row.file_line = file_line
            row.block = block
            outer.addLayout(block, 0, 2)
            row.review_button = QtWidgets.QPushButton(text["library_review_button"], row)
            row.review_button.setObjectName("libraryReviewButton")
            row.review_button.setFixedWidth(120)
            row.review_button.clicked.connect(lambda _checked=False, i=index: self._toggle_identity_editor(i))
            outer.addWidget(row.review_button, 0, 3, QtCore.Qt.AlignmentFlag.AlignTop)
            outer.setColumnStretch(2, 1)
            row.outer = outer
            row.mode = None
            self._set_row_mode(row, False, False)
            return row

        def _set_row_mode(self, row, compact: bool, wide: bool):
            """Wide: file name follows the reason; medium: own line; compact: Review below."""
            if row.mode == (compact, wide):
                return
            row.mode = (compact, wide)
            for layout in (row.reason_line, row.file_line):
                layout.removeWidget(row.file_icon)
                layout.removeWidget(row.file_link)
            if wide and not compact:
                row.reason_line.addWidget(row.file_icon, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                row.reason_line.addWidget(row.file_link, 0)
                row.reason_line.addStretch(1)
                row.reason_line.setStretchFactor(row.reason, 0)
                row.reason.setWordWrap(False)
                row.reason.setMinimumWidth(0)
                row.file_link.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Preferred)
                row.reason.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Preferred)
            else:
                row.file_line.addWidget(row.file_icon)
                row.file_line.addWidget(row.file_link, 1)
                row.file_link.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
                row.reason.setWordWrap(True)
                row.reason.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
                row.reason_line.setStretchFactor(row.reason, 1)
            row.outer.removeWidget(row.review_button)
            if compact:
                row.outer.addWidget(row.review_button, 1, 2, QtCore.Qt.AlignmentFlag.AlignRight)
            else:
                row.outer.addWidget(row.review_button, 0, 3, QtCore.Qt.AlignmentFlag.AlignTop)

        # ------------------------------------------------------------- queries

        def _is_stored(self, row: Mapping[str, Any]) -> bool:
            return bool(row.get("saved")) or str(row.get("status") or "").casefold() in {
                "stored", "saved",
            }

        def _eligible_indices(self):
            return [
                index for index, row in enumerate(self._rows)
                if not self._is_stored(row) and row.get("status") == "identified"
            ]

        def _group_of(self, row: Mapping[str, Any]) -> str:
            status = str(row.get("status") or "needs_review")
            if self._is_stored(row) or status == "identified":
                return "ready"
            if status in {"unreadable", "error"}:
                return "error"
            return "review"

        def _checkable(self, index: int) -> bool:
            return index in self._eligible_indices() and not self._busy

        def selected_rows(self):
            selected = []
            for index in self._eligible_indices():
                if self._row_widgets[index].checkbox.isChecked():
                    selected.append(dict(self._rows[index]))
            return selected

        def _request_save(self):
            selected = self.selected_rows()
            if selected:
                self.save_requested.emit(selected)

        # ----------------------------------------------------------- rendering

        def _reason_line(self, row: Mapping[str, Any]) -> str:
            status = str(row.get("status") or "needs_review")
            if self._is_stored(row):
                return text["library_status_stored"]
            if status == "identified":
                method = str(row.get("method") or "")
                label = _method_label(method, text) if method else ""
                if not label or label == text["library_method_local"]:
                    return text["library_status_identified"]
                return label
            return _row_reason_text(text, row) or text.get(
                f"library_status_{status}", text["library_status_other"]
            )

        def _meta_line(self, row: Mapping[str, Any]) -> str:
            parts = []
            authors = _authors_text(row.get("authors"))
            if authors:
                parts.append(authors)
            year = str(row.get("year") or "").strip()
            if year:
                parts.append(year)
            doi = str(row.get("doi") or "").strip()
            if doi:
                value = text["library_doi_prefix"].format(doi=doi)
                origin = str(row.get("doi_origin") or "").strip()
                parts.append(f"{value} · {origin}" if origin else value)  # only when recorded
            return " · ".join(parts)

        def _reason_glyph(self, row: Mapping[str, Any], group: str) -> str:
            if self._is_stored(row):
                return "circle-check"
            if group == "ready":
                return "fingerprint" if "doi" in str(row.get("method") or "").casefold() else "file-search"
            if group == "error":
                return "file-off"
            return "split" if str(row.get("reason_code") or "") in _CHOICE_CODES else "alert-circle"

        def _refresh_row(self, index: int):
            row = self._rows[index]
            widget = self._row_widgets[index]
            group = self._group_of(row)
            path = str(row.get("file") or "").strip()
            name = Path(path).name if path else ""
            title = str(row.get("title") or "").strip()
            unreadable = group == "error" and not title
            meta = self._meta_line(row)
            widget.setProperty("tone", group)
            widget.title_icon.setVisible(unreadable)
            if unreadable:
                widget.title.set_full_text(name or text["library_untitled"])
                widget.title.setProperty("muted", False)
                widget.meta.hide()
                widget.file_link.hide()
                widget.file_icon.hide()
            else:
                widget.title.set_full_text(title or text["library_untitled"])
                widget.title.setProperty("muted", not title)
                widget.meta.set_full_text(meta or text["library_no_author_year"])
                widget.meta.setProperty("muted", not meta)
                widget.meta.setVisible(not self._compact)
                widget.file_link.set_full_text(name)
                widget.file_link.setToolTip(path)
                widget.file_link.setVisible(bool(name) and not self._compact)
                widget.file_icon.setVisible(bool(name) and not self._compact)
            widget.chevron.setVisible(not unreadable and not self._compact)
            reason = self._reason_line(row)
            widget.reason.setText(reason)
            widget.reason.setToolTip(reason)
            widget.reason.setProperty("tone", group)
            widget.checkbox.setAccessibleName(title or name)
            checkable = index in self._eligible_indices()
            widget.checkbox.blockSignals(True)
            if not checkable:
                widget.checkbox.setChecked(False)
            widget.checkbox.blockSignals(False)
            widget.checkbox.setEnabled(checkable and not self._busy)
            widget.review_button.setEnabled(not self._busy and not self._is_stored(row))
            widget.chevron.setEnabled(not self._busy and not self._is_stored(row))
            widget.setProperty("open", widget.editor is not None)
            for item in (widget, widget.title, widget.meta, widget.reason):
                item.style().unpolish(item)
                item.style().polish(item)
            self._refresh_row_icons(index)

        def _refresh_all(self):
            for index in range(len(self._rows)):
                self._refresh_row(index)
            self._refresh_icons()
            self._sync_selection()

        def _relayout(self):
            layout = self._content_layout
            while layout.count():
                layout.takeAt(0)
            counts = {key: 0 for key, _title, _icon in _GROUPS}
            for key, _title, _icon in _GROUPS:
                members = [i for i, row in enumerate(self._rows) if self._group_of(row) == key]
                counts[key] = len(members)
                header = self._group_headers[key]
                header.setVisible(bool(members))
                if members:
                    layout.addWidget(header)
                for index in members:
                    widget = self._row_widgets[index]
                    widget.setVisible(True)
                    layout.addWidget(widget)
                    if self._identity_editor is not None and index == self._identity_index:
                        layout.addWidget(self._identity_editor)
            layout.addStretch(1)
            for key, count in counts.items():
                if key == "ready":  # rows already saved stay listed but are not "ready to save"
                    count = len(self._eligible_indices())
                self._group_headers[key].count.setText(str(count))

        def _sync_selection(self):
            eligible = self._eligible_indices()
            checkable = [i for i in eligible if self._row_widgets[i].checkbox.isEnabled()]
            selected = sum(self._row_widgets[i].checkbox.isChecked() for i in eligible)
            if selected == 0:
                state = QtCore.Qt.CheckState.Unchecked
            elif selected == len(eligible):
                state = QtCore.Qt.CheckState.Checked
            else:
                state = QtCore.Qt.CheckState.PartiallyChecked
            self.select_all.blockSignals(True)
            self.select_all.setCheckState(state)
            self.select_all.blockSignals(False)
            self.select_all.setEnabled(bool(checkable) and not self._busy)
            if self._compact:
                label = text["library_save_short"].format(count=selected) if selected else text["library_save_papers_none"]
            elif selected == 0:
                label = text["library_save_papers_none"]
            elif selected == 1:
                label = text["library_save_papers_one"]
            else:
                label = text["library_save_papers"].format(count=selected)
            self.save_button.setText(label)
            self.save_button.setEnabled(bool(selected) and self._save_available and not self._busy)
            self.footer_label.setText(text[
                "library_review_footer_short" if self._compact else "library_review_footer"
            ].format(ready=len(eligible), total=len(self._rows)))

        def _toggle_all(self, checked: bool):
            for index in self._eligible_indices():
                box = self._row_widgets[index].checkbox
                if box.isEnabled():
                    box.blockSignals(True)
                    box.setChecked(bool(checked))
                    box.blockSignals(False)
            self._sync_selection()

        def _open_row_file(self, index: int):
            if 0 <= index < len(self._rows):
                path = str(self._rows[index].get("file") or "").strip()
                if path:
                    self.file_open_requested.emit(path)

        def resizeEvent(self, event):
            super().resizeEvent(event)
            width = event.size().width()
            compact = width < _COMPACT_WIDTH
            wide = width >= _WIDE_WIDTH
            if self._row_widgets and (compact != self._compact or wide != getattr(self, "_wide", False)):
                changed_compact = compact != self._compact
                self._compact = compact
                self._wide = wide
                for widget in self._row_widgets:
                    self._set_row_mode(widget, compact, wide)
                if changed_compact:
                    self._footer_layout.setDirection(
                        QtWidgets.QBoxLayout.Direction.TopToBottom if compact
                        else QtWidgets.QBoxLayout.Direction.LeftToRight
                    )
                    self.subtitle.setVisible(not compact)
                    for key, header in self._group_headers.items():
                        header.title.setText(self._group_title(key))
                    self._refresh_all()
                    self._relayout()
            if self._identity_editor is not None:
                self._identity_editor.arrange(self.scroll.viewport().width(), self._compact)

        def _group_title(self, key: str) -> str:
            titles = {key: title_key for key, title_key, _icon in _GROUPS}
            title_key = titles[key]
            if self._compact:
                title_key = {"library_group_ready": "library_group_ready_short",
                             "library_group_review": "library_group_review_short"}.get(title_key, title_key)
            return text[title_key].upper()

        # --------------------------------------------------- identity editor

        def _toggle_identity_editor(self, index: int):
            if self._identity_editor is not None and self._identity_index == index:
                if not self._identity_editor.lookup_busy:
                    self._close_identity_editor()
                return
            self._open_identity_editor(index)

        def _close_identity_editor(self):
            editor = self._identity_editor
            if editor is None:
                return
            index = self._identity_index
            self._identity_editor = None
            self._identity_index = None
            if index is not None and index < len(self._row_widgets):
                widget = self._row_widgets[index]
                widget.editor = None
            self._relayout()
            editor.hide()
            editor.setParent(None)
            editor.deleteLater()
            if index is not None and index < len(self._row_widgets):
                self._refresh_row(index)

        def _open_identity_editor(self, index: int):
            if index < 0 or index >= len(self._rows) or self._is_stored(self._rows[index]):
                return
            if self._identity_editor is not None:
                if self._identity_editor.lookup_busy:
                    return
                self._close_identity_editor()
            row = self._rows[index]
            editor = build_identity_editor(
                QtCore, QtGui_(), QtWidgets, text, parent=self._content, row=row,
                available=self._identity_available, make_status_label=_status_label,
                on_lookup=lambda edits, scheme, i=index: self._request_identity(i, edits, scheme),
                on_open_file=lambda i=index: self._open_row_file(i),
                on_cancel=self._close_identity_editor,
                on_confirm=lambda edits, i=index: self._apply_identity(i, edits),
            )
            self._identity_editor = editor
            self._identity_index = index
            self._identity_edits = editor.edits
            self._row_widgets[index].editor = editor
            self._relayout()
            editor.arrange(self.scroll.viewport().width(), self._compact)
            editor.refresh_icons(self._qicon, self._dark)
            editor.show()
            self._refresh_row(index)
            QtCore.QTimer.singleShot(0, lambda: self._identity_editor is editor and self.scroll.ensureWidgetVisible(editor))

        def _apply_identity(self, index: int, edits: Mapping[str, Any]):
            if index < 0 or index >= len(self._rows) or self._is_stored(self._rows[index]):
                self._close_identity_editor()
                return
            values = self._identity_edit_snapshot(edits)
            if (
                str(self._rows[index].get("status") or "").casefold() == "identified"
                and self._accepted_identity_snapshots.get(index) == values
            ):
                self._select_identity_for_save(index)
                return
            self._request_identity(index, edits, "", operator_attested=True)

        @staticmethod
        def _identity_edit_snapshot(edits: Mapping[str, Any]) -> dict[str, str]:
            return {key: str(edit.text()).strip() for key, edit in edits.items()}

        def _select_identity_for_save(self, index: int):
            if (
                index in self._eligible_indices()
                and str(self._rows[index].get("status") or "").casefold() == "identified"
            ):
                self._row_widgets[index].checkbox.setChecked(True)
                self._sync_selection()
                self._close_identity_editor()

        def _request_identity(
            self,
            index: int,
            edits: Mapping[str, Any],
            scheme: str,
            *,
            operator_attested: bool = False,
        ):
            if self._busy or not self._identity_available:
                return
            identifier = edits["arxiv_id" if scheme == "arxiv" else scheme].text().strip() if scheme else ""
            if scheme and not identifier:
                self._identity_editor.status_label.setText(text["library_identifier_required"])
                return
            row = dict(self._rows[index])
            row.update({key: edit.text().strip() for key, edit in edits.items()})
            if operator_attested:
                row["_operator_attested"] = True
            self._identity_request_index = index
            self._identity_lookup = bool(scheme)
            self._identity_operator_attested = operator_attested
            self._invalidate_identity(index)
            self.identity_requested.emit(row, scheme, identifier)

        def _invalidate_identity(self, index: int):
            if self._is_stored(self._rows[index]):
                return
            self._accepted_identity_snapshots.pop(index, None)
            self._rows[index].update(status="needs_review", reason_code="identity_review_required", reason_params={})
            self._row_widgets[index].checkbox.setChecked(False)
            self._refresh_row(index)
            self._relayout()
            self._sync_selection()

        def set_identity_enabled(self, enabled: bool):
            self._identity_available = bool(enabled)

        def apply_identity_result(self, result: Mapping[str, Any] | None, error: str | None = None):
            index = self._identity_request_index
            editor = self._identity_editor
            if index is None or editor is None:
                return
            self._identity_request_index = None
            status_label = editor.status_label
            if error:
                status_label.setText(error)
                return
            original = self._rows[index]
            if not result or _row_key(original) != _row_key(result):
                status_label.setText(text["library_operation_failed"])
                return
            for key in (*[key for key, _suffix in self.identity_fields], "status", "reason", "reason_code", "reason_params", "method", "score"):
                if key in result:
                    original[key] = result[key]
            editor.load_row(original)
            editor.refresh_icons(self._qicon, self._dark)
            raw_status = str(original.get("status") or "needs_review")
            reason = _row_reason_text(text, original)
            self._row_widgets[index].checkbox.setChecked(False)
            self._refresh_row(index)
            self._relayout()
            self._sync_selection()
            if raw_status == "identified":
                self._accepted_identity_snapshots[index] = self._identity_edit_snapshot(
                    self._identity_edits
                )
                status_label.setText(text["library_identity_ready"])
                if not self._identity_lookup:
                    self._select_identity_for_save(index)
            else:
                self._accepted_identity_snapshots.pop(index, None)
                status_label.setText(reason or text["library_reason_identity_inconclusive"])

        # ------------------------------------------------------ state changes

        def set_busy(self, busy: bool):
            self._busy = bool(busy)
            self.progress_bar.setVisible(busy)
            if busy:
                self.progress_bar.setRange(0, 0)
            self.close_button.setEnabled(not busy)
            self.close_icon_button.setEnabled(not busy)
            for index in range(len(self._rows)):
                self._refresh_row(index)
            self._sync_selection()
            if self._identity_editor is not None:
                editor = self._identity_editor
                editor.set_busy(busy, self._identity_available)
                if busy:
                    key = "library_confirming_identity" if getattr(self, "_identity_operator_attested", False) else "library_validating_identity"
                    editor.status_label.setText(text[key])

        def set_save_enabled(self, enabled: bool):
            self._save_available = bool(enabled)
            self._sync_selection()

        def set_message(self, message: str):
            self.status.setText(message)

        def set_progress(self, completed: int, total: int, message: str):
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(completed)
            self.set_message(message)

        def apply_saved(self, rows: Sequence[Mapping[str, Any]]):
            by_key = {_row_key(row): dict(row) for row in rows}
            for index, original in enumerate(self._rows):
                saved = by_key.get(_row_key(original))
                if not saved:
                    continue
                for key in (
                    "status", "reason", "reason_code", "reason_params",
                    "library_item_id", "work_id", "parsed_text_id",
                ):
                    if key in saved:
                        original[key] = saved[key]
                if self._is_stored(original) and self._identity_index == index:
                    self._close_identity_editor()
            self._refresh_all()
            self._relayout()

        # ------------------------------------------------------------- styling

        def _qicon(self, key: str, color: str, size: int = 16):
            from ..presentation.icons import icon

            return icon(QtCore, QtGui_(), key, color=color, size=size)

        def _pixmap(self, key: str, color: str, size: int = 16):
            return self._qicon(key, color, size).pixmap(QtCore.QSize(size, size), self.devicePixelRatioF())

        def _refresh_row_icons(self, index: int):
            tones = _TONES[self._dark]
            widget = self._row_widgets[index]
            group = self._group_of(self._rows[index])
            widget.reason_icon.setPixmap(self._pixmap(self._reason_glyph(self._rows[index], group), tones[group]))
            widget.file_icon.setPixmap(self._pixmap("file-pdf", _STRONG[self._dark]))
            widget.title_icon.setPixmap(self._pixmap("file-pdf", _STRONG[self._dark], 18))
            widget.review_button.setIcon(self._qicon("pencil", _ACCENT[self._dark]))
            widget.chevron.setIcon(self._qicon(
                "chevron" if widget.editor is not None else "chevron-right", _STRONG[self._dark]))

        def _refresh_icons(self):
            tones = _TONES[self._dark]
            for key, _title, icon_key in _GROUPS:
                self._group_headers[key].icon.setPixmap(self._pixmap(icon_key, tones[key]))
            for index in range(len(self._row_widgets)):
                self._refresh_row_icons(index)
            self.close_icon_button.setIcon(self._qicon("close", _STRONG[self._dark], 18))
            self.save_button.setIcon(self._qicon("device-floppy", "#102034" if self._dark else "#ffffff"))
            if self._identity_editor is not None:
                self._identity_editor.refresh_icons(self._qicon, self._dark)

        def set_dark_theme(self, dark: bool):
            self._dark = bool(dark)
            self.setStyleSheet(review_dialog_stylesheet(
                dark=self._dark, compact=self._compact, font_size=getattr(parent, "_font_size", 13)))
            self._refresh_icons()

        def reject(self):
            if not self.close_button.isEnabled():
                return  # a lookup or save is running
            if self._identity_editor is not None:
                self._close_identity_editor()  # Esc closes the open editor first
                return
            super().reject()

        def closeEvent(self, event):  # noqa: N802
            if not self.close_button.isEnabled():
                event.ignore()
                return
            if self._identity_editor is not None:
                self._close_identity_editor()  # Close / title-bar X close the dialog in one step
            super().closeEvent(event)

    return LibraryReviewDialog()
