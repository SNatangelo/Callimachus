# core/gui/reviews/library_identity_editor.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Inline identity editor of the Library review dialog (decision P2).

One "Identifier" row (type segments with none preselected, an input and
"Retrieve metadata") plus, below it, the DOIs found in the document as chips.
Picking a chip sets type DOI and its value; pressing another type or typing a
different value deselects the chips, which stay clickable.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote

# (scheme, button label, objectName suffix, storage key of the hidden field)
SCHEMES = (
    ("doi", "DOI", "Doi", "doi"),
    ("pmid", "PMID", "Pmid", "pmid"),
    ("pmcid", "PMCID", "Pmcid", "pmcid"),
    ("arxiv", "arXiv", "Arxiv", "arxiv_id"),
    ("isbn", "ISBN", "Isbn", "isbn"),
)
_STORAGE = {scheme: storage for scheme, _label, _suffix, storage in SCHEMES}
_VISIBLE_FIELDS = ("title", "authors", "year")
_STORAGE_FIELDS = ("doi", "pmid", "pmcid", "arxiv_id", "isbn")
_ACCENT = {False: "#175fe6", True: "#7ab4ff"}


def authors_text(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


def doi_candidates(row: Mapping[str, Any]) -> list[tuple[str, str]]:
    """DOIs the document itself contains, with where they were seen if recorded."""
    found: list[tuple[str, str]] = []
    for item in row.get("doi_candidates") or ():
        if isinstance(item, Mapping):
            doi, origin = str(item.get("doi") or "").strip(), str(item.get("origin") or "").strip()
        else:
            doi, origin = str(item or "").strip(), ""
        if doi and doi not in [d for d, _o in found]:
            found.append((doi, origin))
    return found if len(found) > 1 else []


def doi_url(doi: str) -> str:
    return "https://doi.org/" + quote(doi, safe="/:;()<>")


class _IdentifierSelection:
    """Which identifier type / DOI chip is active, and the hidden values behind it."""

    def __init__(self, edits, input_, hints, none_hint, original_doi):
        self.edits = edits
        self.input = input_
        self.hints = hints
        self.none_hint = none_hint
        self.original_doi = original_doi
        self.scheme: str | None = None
        self.picked: int | None = None  # index of the selected chip
        self.chip_dois: list[str] = []
        self.render: Callable[[], None] = lambda: None

    def _chip_value(self, value: str) -> bool:
        return value in self.chip_dois

    def press_type(self, scheme: str) -> None:
        value = self.input.text()
        if scheme != "doi":
            self.picked = None
            if self._chip_value(value):
                self.edits["doi"].setText(self.original_doi)
                value = ""
        elif self.picked is not None and value != self.chip_dois[self.picked]:
            self.picked = None
        self.scheme = scheme
        if not value.strip():
            value = self.edits[_STORAGE[scheme]].text()
        self.input.setText(value)
        self.input.setCursorPosition(0)
        self.edits[_STORAGE[scheme]].setText(value)
        self.render()

    def press_chip(self, index: int) -> None:
        self.picked = index
        self.scheme = "doi"
        doi = self.chip_dois[index]
        self.input.setText(doi)
        self.input.setCursorPosition(0)
        self.edits["doi"].setText(doi)
        self.render()

    def typed(self, value: str) -> None:
        if self.picked is not None and value != self.chip_dois[self.picked]:
            self.picked = None
        if self.scheme is not None:
            self.edits[_STORAGE[self.scheme]].setText(value)
        self.render()

    def sync_storage(self) -> None:
        """Make the hidden field behind the active type match the visible input."""
        if self.scheme is not None:
            self.edits[_STORAGE[self.scheme]].setText(self.input.text().strip())

    def reload(self) -> None:
        """Show again the stored value of the active type (after a lookup result)."""
        if self.scheme is not None:
            self.input.setText(self.edits[_STORAGE[self.scheme]].text())
            self.input.setCursorPosition(0)
        doi = self.edits["doi"].text().strip().casefold()
        self.picked = next(
            (i for i, c in enumerate(self.chip_dois) if self.scheme == "doi" and c.casefold() == doi),
            None,
        )
        self.render()


def build_identity_editor(
    QtCore, QtGui, QtWidgets, text, *, parent, row: Mapping[str, Any], available: bool,
    make_status_label, on_lookup: Callable[[Mapping[str, Any], str], None],
    on_open_file: Callable[[], None], on_cancel: Callable[[], None],
    on_confirm: Callable[[Mapping[str, Any]], None],
):
    """Build the editor frame; the caller owns placement, theme and the callbacks."""
    editor = QtWidgets.QFrame(parent)
    editor.setObjectName("libraryIdentityEditor")
    editor.lookup_busy = False
    editor._icons = []  # (button, icon key, tone) refreshed with the theme
    editor.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
    layout = QtWidgets.QVBoxLayout(editor)
    layout.setContentsMargins(52, 4, 4, 4)
    layout.setSpacing(10)

    def caption(label, owner):
        widget = QtWidgets.QLabel(label, owner)
        widget.setObjectName("libraryIdentityCaption")
        widget.setWordWrap(True)  # makes the editor height-for-width aware
        return widget

    # Title / authors / year are shown; the identifiers are hidden storage.
    edits = {}
    for key, suffix in (("title", "Title"), ("authors", "Authors"), ("year", "Year"),
                        ("doi", "Doi"), ("pmid", "Pmid"), ("pmcid", "Pmcid"),
                        ("arxiv_id", "Arxiv"), ("isbn", "Isbn")):
        edit = QtWidgets.QLineEdit(editor)
        edit.setObjectName(f"libraryIdentity{suffix}")
        value = row.get(key, "")
        edit.setText(authors_text(value) if key == "authors" else ("" if value is None else str(value)))
        edit.setCursorPosition(0)
        edit.setToolTip(edit.text())
        edit.textChanged.connect(edit.setToolTip)
        edits[key] = edit
    editor.edits = edits
    fields_host = QtWidgets.QWidget(editor)
    grid = QtWidgets.QGridLayout(fields_host)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(10)
    editor._fields = []
    for key in _VISIBLE_FIELDS:
        holder = QtWidgets.QWidget(fields_host)
        holder_layout = QtWidgets.QVBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.setSpacing(4)
        holder_layout.addWidget(caption(text[f"library_identity_{key}_label"].upper(), holder))
        edits[key].setParent(holder)
        edits[key].setMinimumHeight(32)
        holder_layout.addWidget(edits[key])
        edits[key].show()
        editor._fields.append((key, holder))
    for key in _STORAGE_FIELDS:
        edits[key].hide()
    editor._grid = grid
    layout.addWidget(fields_host)

    # Identifier row: type segments (none preselected), input, Retrieve metadata.
    id_host = QtWidgets.QWidget(editor)
    id_layout = QtWidgets.QGridLayout(id_host)
    id_layout.setContentsMargins(0, 0, 0, 0)
    id_layout.setHorizontalSpacing(8)
    id_layout.setVerticalSpacing(8)
    id_caption = caption(text["library_other_identifier"].upper(), id_host)
    segment = QtWidgets.QFrame(id_host)
    segment.setObjectName("libraryIdentitySegments")
    segment_layout = QtWidgets.QHBoxLayout(segment)
    segment_layout.setContentsMargins(0, 0, 0, 0)
    segment_layout.setSpacing(0)
    type_buttons = {}
    for scheme, label, suffix, _storage in SCHEMES:
        button = QtWidgets.QPushButton(label, segment)
        button.setObjectName(f"libraryIdentitySegment{suffix}")
        button.setCheckable(True)
        button.setProperty("scheme", scheme)
        segment_layout.addWidget(button)
        type_buttons[scheme] = button
    identifier = QtWidgets.QLineEdit(id_host)
    identifier.setObjectName("libraryIdentityIdentifier")
    identifier.setMinimumHeight(32)
    identifier.setMinimumWidth(150)
    lookup_button = QtWidgets.QPushButton(text["library_lookup_metadata"], id_host)
    lookup_button.setObjectName("libraryIdentityLookup")
    lookup_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    editor._icons.append((lookup_button, "cloud-download", "accent"))
    editor._id_layout = id_layout
    editor._id_widgets = (id_caption, segment, identifier, lookup_button)
    layout.addWidget(id_host)

    # DOIs found in the document (only when the row carries several).
    candidates = doi_candidates(row)
    selection = _IdentifierSelection(
        edits, identifier,
        {scheme: text[f"library_identifier_hint_{scheme}"] for scheme, *_rest in SCHEMES},
        text["library_identifier_choose"], str(row.get("doi") or "").strip(),
    )
    selection.chip_dois = [doi for doi, _origin in candidates]
    editor._chips = []  # (frame, pick button, open button, full label)
    editor._chips_layout = None
    if candidates:
        hint = caption(text["library_doi_found"], editor)
        hint.setObjectName("libraryIdentityHint")
        layout.addWidget(hint)
        chips_host = QtWidgets.QWidget(editor)
        editor._chips_layout = QtWidgets.QGridLayout(chips_host)
        editor._chips_layout.setContentsMargins(0, 0, 0, 0)
        editor._chips_layout.setSpacing(6)
        for position, (doi, origin) in enumerate(candidates):
            frame = QtWidgets.QFrame(chips_host)
            frame.setObjectName("libraryDoiChip")
            frame_layout = QtWidgets.QHBoxLayout(frame)
            frame_layout.setContentsMargins(0, 0, 0, 0)
            frame_layout.setSpacing(0)
            label = doi + (f"  · {origin}" if origin else "")
            pick = QtWidgets.QPushButton(label, frame)
            pick.setObjectName("libraryDoiChoice")
            pick.setCheckable(True)
            pick.setProperty("doi", doi)
            pick.setToolTip(doi)
            pick.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            pick.clicked.connect(lambda _checked=False, i=position: selection.press_chip(i))
            tip = text["library_doi_open_tooltip"].format(doi=doi)
            open_button = QtWidgets.QToolButton(frame)
            open_button.setObjectName("libraryDoiOpen")
            open_button.setFixedWidth(30)
            open_button.setToolTip(tip)
            open_button.setAccessibleName(tip)
            open_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            open_button.clicked.connect(
                lambda _checked=False, value=doi:
                QtGui.QDesktopServices.openUrl(QtCore.QUrl(doi_url(value))))
            frame_layout.addWidget(pick, 1)
            frame_layout.addWidget(open_button)
            editor._icons.append((open_button, "external", "accent"))
            editor._chips.append((frame, pick, open_button, label))
        layout.addWidget(chips_host)

    editor.status_label = make_status_label(editor)
    layout.addWidget(editor.status_label)

    def render():
        for scheme, button in type_buttons.items():
            button.setChecked(scheme == selection.scheme)
        for position, (frame, pick, _open, _label) in enumerate(editor._chips):
            selected = selection.picked == position
            pick.setChecked(selected)
            frame.setProperty("selected", selected)
            frame.style().unpolish(frame)
            frame.style().polish(frame)
        identifier.setPlaceholderText(
            selection.hints[selection.scheme] if selection.scheme else selection.none_hint)
        lookup_button.setEnabled(available_state[0] and selection.scheme is not None
                                 and not editor.lookup_busy)
        if getattr(editor, "_theme", None) is not None:
            editor.refresh_icons(*editor._theme)

    available_state = [bool(available)]
    selection.render = render
    for scheme, button in type_buttons.items():
        button.clicked.connect(lambda _checked=False, s=scheme: selection.press_type(s))
    identifier.textEdited.connect(selection.typed)

    def request_lookup():
        selection.sync_storage()
        on_lookup(edits, selection.scheme or "")
    lookup_button.clicked.connect(request_lookup)

    buttons = QtWidgets.QHBoxLayout()
    buttons.setSpacing(8)
    open_row = QtWidgets.QHBoxLayout()
    open_row.addStretch(1)
    layout.addLayout(open_row)
    open_button = QtWidgets.QPushButton(text["library_open_file"], editor)
    open_button.setObjectName("libraryIdentityOpenFile")
    open_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    open_button.setEnabled(bool(str(row.get("file") or "").strip()))
    open_button.clicked.connect(lambda _checked=False: on_open_file())
    editor._icons.append((open_button, "file-search", "accent"))
    buttons.addStretch(1)
    cancel_button = QtWidgets.QPushButton(text["library_identity_cancel"], editor)
    cancel_button.setObjectName("libraryIdentityCancel")
    cancel_button.clicked.connect(lambda _checked=False: on_cancel())
    buttons.addWidget(cancel_button)
    ok_button = QtWidgets.QPushButton(text["library_confirm_identity"], editor)
    ok_button.setObjectName("libraryIdentityOk")
    ok_button.setEnabled(bool(available))
    ok_button.clicked.connect(lambda _checked=False: on_confirm(edits))
    buttons.addWidget(ok_button)
    editor._icons.append((ok_button, "check", "onaccent"))
    layout.addLayout(buttons)
    editor._open_row, editor._buttons = open_row, buttons
    editor._open_button, editor._cancel_button, editor._ok_button = open_button, cancel_button, ok_button
    editor._lookup_button = lookup_button
    editor._selection = selection
    editor._theme = None

    def set_busy(busy: bool, identity_available: bool):
        editor.lookup_busy = bool(busy)
        available_state[0] = bool(identity_available)
        for control in (editor.findChildren(QtWidgets.QLineEdit)
                        + editor.findChildren(QtWidgets.QPushButton)
                        + editor.findChildren(QtWidgets.QToolButton)):
            control.setEnabled(not busy)
        if not busy:
            ok_button.setEnabled(bool(identity_available))
            open_button.setEnabled(bool(str(row.get("file") or "").strip()))
        render()

    def load_row(original: Mapping[str, Any]):
        """Show a result row: stored values again, chips re-matched to the DOI."""
        for key, edit in edits.items():
            value = original.get(key)
            edit.setText(authors_text(value) if key == "authors" else str(value or ""))
            edit.setCursorPosition(0)
        selection.original_doi = str(original.get("doi") or "").strip()
        selection.reload()

    def refresh_icons(qicon: Callable[..., Any], dark: bool):
        editor._theme = (qicon, dark)
        accent = _ACCENT[dark]
        for button, key, tone in editor._icons:
            color = accent if tone == "accent" else ("#102034" if dark else "#ffffff")
            button.setIcon(qicon(key, color, 16))
        for position, (_frame, pick, _open, _label) in enumerate(editor._chips):
            pick.setIcon(_indicator_icon(QtCore, QtGui, qicon, selection.picked == position, dark))

    def arrange(viewport_width: int, compact: bool):
        margin = 0 if compact else 52
        width = max(1, viewport_width - margin - 12)
        columns = max(1, min(3, width // 170))
        spacing = buttons.spacing()
        needed = sum(b.sizeHint().width() for b in (open_button, cancel_button, ok_button)) + 2 * spacing
        stack_buttons = needed > width
        cap, seg, field, lookup = editor._id_widgets
        stack_id = (seg.sizeHint().width() + 150 + lookup.sizeHint().width() + 2 * 8) > width
        chip_columns = max(1, min(len(editor._chips) or 1, width // 300))
        state = (columns, stack_buttons, stack_id, margin, chip_columns, width)
        if state == getattr(editor, "_state", None):
            return
        editor._state = state
        layout.setContentsMargins(margin, 0, 12, 12)
        for box in (open_row, buttons):
            box.removeWidget(open_button)
        (open_row if stack_buttons else buttons).insertWidget(0, open_button)
        buttons.setDirection(QtWidgets.QBoxLayout.Direction.TopToBottom if stack_buttons
                             else QtWidgets.QBoxLayout.Direction.LeftToRight)
        for widget in editor._id_widgets:
            id_layout.removeWidget(widget)
        id_layout.addWidget(cap, 0, 0, 1, 3)
        if stack_id:
            id_layout.addWidget(seg, 1, 0, 1, 3, QtCore.Qt.AlignmentFlag.AlignLeft)
            id_layout.addWidget(field, 2, 0, 1, 3)
            id_layout.addWidget(lookup, 3, 0, 1, 3, QtCore.Qt.AlignmentFlag.AlignLeft)
            id_layout.setColumnStretch(1, 0)
        else:
            id_layout.addWidget(seg, 1, 0)
            id_layout.addWidget(field, 1, 1)
            id_layout.addWidget(lookup, 1, 2)
            id_layout.setColumnStretch(1, 1)
        chips_layout = editor._chips_layout
        if chips_layout is not None:
            for frame, pick, _open, label in editor._chips:
                chips_layout.removeWidget(frame)
                room = max(120, width // chip_columns - 110)
                pick.setText(pick.fontMetrics().elidedText(
                    label, QtCore.Qt.TextElideMode.ElideRight, room))
            for position, (frame, *_rest) in enumerate(editor._chips):
                chips_layout.addWidget(frame, position // chip_columns, position % chip_columns)
            for column in range(chip_columns + 1):
                chips_layout.setColumnStretch(column, 1 if column == chip_columns else 0)
        while grid.count():
            grid.takeAt(0)
        spans = {"title": columns, "authors": min(2, columns), "year": 1}
        row_index = column = 0
        for key, holder in editor._fields:
            span = spans[key]
            if column and column + span > columns:
                row_index, column = row_index + 1, 0
            grid.addWidget(holder, row_index, column, 1, span)
            column += span
            if column >= columns:
                row_index, column = row_index + 1, 0
        for index in range(3):
            grid.setColumnStretch(index, 1 if index < columns else 0)

    editor.set_busy, editor.load_row = set_busy, load_row
    editor.refresh_icons, editor.arrange = refresh_icons, arrange
    render()
    return editor


def _indicator_icon(QtCore, QtGui, qicon, checked: bool, dark: bool):
    """A 14 px checkbox-like indicator drawn in front of a DOI chip."""
    pixmap = QtGui.QPixmap(14, 14)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    fill = ("#3b7be0" if dark else "#175fe6") if checked else ("#182330" if dark else "#ffffff")
    edge = fill if checked else ("#7d8fab" if dark else "#6f80a0")
    painter.setPen(QtGui.QPen(QtGui.QColor(edge), 1.5))
    painter.setBrush(QtGui.QColor(fill))
    painter.drawRoundedRect(QtCore.QRectF(0.75, 0.75, 12.5, 12.5), 3.5, 3.5)
    if checked:
        qicon("check", "#ffffff", 10).paint(painter, QtCore.QRect(2, 2, 10, 10))
    painter.end()
    return QtGui.QIcon(pixmap)
