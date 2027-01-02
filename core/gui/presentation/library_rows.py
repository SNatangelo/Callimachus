# core/gui/presentation/library_rows.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Library row presentation: readable dates, long-text labels and the row detail.

Everything here only reshapes data the Library page already holds for a row; no
value is invented, and a missing value is shown as an em dash.  Qt is bound
lazily so this module imports without PySide6.
"""
from __future__ import annotations

import re

from collections.abc import Mapping
from datetime import datetime
from functools import lru_cache
from typing import Any

MISSING = "—"
_MONTHS = "Jan,Feb,Mar,Apr,May,Jun,Jul,Aug,Sep,Oct,Nov,Dec"


def parse_library_datetime(value: Any) -> datetime | None:
    """Return a naive local datetime for an ISO timestamp, or None when unusable."""
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            moment = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def format_library_date(value: Any, text: Mapping[str, str] | None = None,
                        *, now: datetime | None = None) -> str:
    """Format a stored timestamp as "Today 10:38"; "—" when it is missing."""
    moment = parse_library_datetime(value)
    if moment is None:
        return MISSING
    text = text or {}
    now = now or datetime.now()
    clock = f"{moment:%H:%M}"
    days = (now.date() - moment.date()).days
    if days == 0:
        return text.get("library_date_today", "Today {time}").format(time=clock)
    if days == 1:
        return text.get("library_date_yesterday", "Yesterday {time}").format(time=clock)
    months = (text.get("library_months_short") or _MONTHS).split(",")
    month = months[moment.month - 1] if len(months) == 12 else _MONTHS.split(",")[moment.month - 1]
    if moment.year == now.year:
        return f"{moment.day} {month} {clock}"
    return f"{moment.day} {month} {moment.year}"


def _author_name(value: Any) -> str:
    if not isinstance(value, Mapping):
        return str(value)
    literal = value.get("literal") or value.get("name")
    if literal:
        return str(literal)
    return " ".join(filter(None, (value.get("family"), value.get("given"))))  # "Perlis RH"


def _authors_text(row: Mapping[str, Any]) -> str:
    authors = row.get("authors") or row.get("author") or ""
    if isinstance(authors, (list, tuple)):
        return ", ".join(name for name in map(_author_name, authors) if name)
    return str(authors)


def library_meta_line(row: Mapping[str, Any]) -> str:
    """Authors, year and venue shown under the title ("" when nothing is known)."""
    venue = row.get("journal") or row.get("booktitle") or row.get("publisher")
    parts = (_authors_text(row), row.get("year"), venue)
    return " · ".join(str(value) for value in parts if value)


def library_journal_line(row: Mapping[str, Any]) -> str:
    """Journal, year and volume(issue) for the opened row; "—" when unknown."""
    volume = str(row.get("volume") or "")
    if volume and row.get("issue"):
        volume += f"({row['issue']})"
    venue = row.get("journal") or row.get("booktitle") or row.get("publisher")
    parts = (venue, row.get("year"), volume or None)
    return " · ".join(str(value) for value in parts if value) or MISSING


def library_added_value(row: Mapping[str, Any]) -> Any:
    """Earliest provenance timestamp, the only stored "added" date a row carries."""
    stamps = [
        (parse_library_datetime(entry.get("recorded_at")), entry.get("recorded_at"))
        for entry in row.get("provenance") or ()
        if isinstance(entry, Mapping)
    ]
    stamps = [pair for pair in stamps if pair[0] is not None]
    return min(stamps, key=lambda pair: pair[0])[1] if stamps else None


_TEMP_FILE_NAME = re.compile(r"^(?:tmp[a-z0-9_]{8}|\.library-source-[a-z0-9_]{8})\.[a-z0-9]{1,5}$", re.I)
_PROVENANCE_PROVIDERS = frozenset({
    "webfetch", "websearch", "websearch_locate", "unpaywall", "pubmed", "europepmc", "arxiv",
    "crossref", "openalex",
    "core", "semantic_scholar", "openlibrary", "googlebooks", "ssrn", "elsevier",
    "internet_archive_item", "springer_nature", "jstor", "browser_session",
})
_PROVENANCE_KINDS = {
    "fetch": "library_prov_fetch", "browser_import": "library_prov_browser_import",
    "user_library_review": "library_prov_user_review", "library_backup_import": "library_prov_backup",
    "resolve": "library_prov_resolve",
}
_PROVENANCE_FALLBACKS = {
    "library_prov_fetch": "Retrieved during analysis", "library_prov_fetch_user": "Supplied by you",
    "library_prov_browser_import": "Imported from the browser",
    "library_prov_user_review": "Reviewed by you",
    "library_prov_user_review_browser": "Reviewed by you from the browser",
    "library_prov_backup": "Imported from a backup", "library_prov_resolve": "Metadata from resolution",
    "library_prov_other": "Other provenance",
}


def is_temp_file_name(name: str) -> bool:
    """True for the names tempfile.mkstemp produces while a file is only staged."""
    return bool(_TEMP_FILE_NAME.match(str(name or "").strip()))


def library_original_name(original: Mapping[str, Any], text: Mapping[str, str] | None = None) -> str:
    """File name of a stored original; a temp staging name shows the document kind instead."""
    text = text or {}
    name = str(original.get("filename") or "").strip()
    if name and not is_temp_file_name(name):
        return name
    fmt = str(original.get("file_format") or "").strip().upper()
    if fmt:
        return text.get("library_original_document_format", "{format} document").format(format=fmt)
    return text.get("library_original_document", "Document")


def _provenance_label(entry: Mapping[str, Any], text: Mapping[str, str]) -> str:
    """Readable phrase for one provenance entry; method codes are never shown."""
    def phrase(key: str) -> str:
        return text.get(key) or _PROVENANCE_FALLBACKS[key]

    kind = str(entry.get("kind") or "").strip()
    provider = str(entry.get("provider") or "").strip().lower()
    key = _PROVENANCE_KINDS.get(kind)
    if key == "library_prov_fetch" and str(entry.get("supplied_by") or "") == "user":
        key = "library_prov_fetch_user"
    elif key == "library_prov_user_review" and provider == "browser_capture":
        key = "library_prov_user_review_browser"
    parts = [phrase(key or "library_prov_other")]
    if provider in _PROVENANCE_PROVIDERS:
        parts.append(text.get(f"library_prov_{provider}") or provider)
    filename = str(entry.get("import_filename") or "").strip()
    if filename and not is_temp_file_name(filename):
        parts.append(filename)
    return " · ".join(parts)


def provenance_entries(row: Mapping[str, Any], text: Mapping[str, str] | None = None
                       ) -> list[tuple[str, Any, str]]:
    """Provenance lines, newest first: (readable label, timestamp, raw-code tooltip).

    Every analysis records again where a source came from.  Only the latest
    resolution counts, and any other origin is shown once, with its latest date.
    """
    text = text or {}
    entries = []
    for position, entry in enumerate(row.get("provenance") or ()):
        if not isinstance(entry, Mapping):
            continue
        raw = []
        for field in ("kind", "origin", "provider", "method", "import_filename"):
            value = str(entry.get(field) or "").strip()
            if value and value not in raw:
                raw.append(value)
        stamp = entry.get("recorded_at") or entry.get("retrieved_at")
        moment = parse_library_datetime(stamp)
        if not raw and moment is None:
            continue
        label = _provenance_label(entry, text) if raw else MISSING
        entries.append((moment, position, label, stamp, " · ".join(raw), entry.get("kind")))
    entries.sort(key=lambda item: (item[0] is not None, item[0] or datetime.min, item[1]), reverse=True)
    lines, seen = [], set()
    for _moment, _position, label, stamp, raw, kind in entries:
        origin = kind if kind == "resolve" else (label, raw)
        if origin not in seen:
            seen.add(origin)
            lines.append((label, stamp, raw))
    return lines


def library_doi_url(row: Mapping[str, Any]) -> str:
    doi = str(row.get("doi") or "").strip()
    return f"https://doi.org/{doi}" if doi else ""


@lru_cache(maxsize=None)
def _label_class(QtCore, QtWidgets):
    class LibraryElidedLabel(QtWidgets.QLabel):
        """Single-line label: maximum width, "…", full text on hover and focus."""
        activated = QtCore.Signal()

        def __init__(self, parent=None, *, link: bool = False):
            super().__init__(parent)
            self._full = ""
            self._link = link
            self._fit_padding: int | None = None
            self.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                               QtWidgets.QSizePolicy.Policy.Preferred)
            self.setMinimumWidth(0)
            if link:
                self.setProperty("libraryLink", True)
                self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
                self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
            else:
                self.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)

        def full_text(self) -> str:
            return self._full

        def set_full_text(self, value: str) -> None:
            self._full = str(value)
            self.setToolTip(self._full)
            self.setAccessibleName(self._full)
            self._elide()

        def _elide(self) -> None:
            width = max(0, self.contentsRect().width())
            shown = self.fontMetrics().elidedText(
                self._full, QtCore.Qt.TextElideMode.ElideRight, width)
            if shown != self.text():
                super().setText(shown)

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self._elide()

        def changeEvent(self, event):
            super().changeEvent(event)
            if event.type() in (QtCore.QEvent.Type.FontChange, QtCore.QEvent.Type.StyleChange):
                QtCore.QTimer.singleShot(0, self, self._elide)

        def sizeHint(self):
            metrics = self.fontMetrics()
            return QtCore.QSize(min(metrics.horizontalAdvance(self._full) + 4, 400),
                                metrics.height() + 4)

        def fit_to_text(self, padding: int) -> None:
            """Never elide: the minimum width follows the live font, not creation time."""
            self._fit_padding = padding
            self.updateGeometry()

        def minimumSizeHint(self):
            metrics = self.fontMetrics()
            width = 0 if self._fit_padding is None else metrics.horizontalAdvance(self._full) + self._fit_padding
            return QtCore.QSize(width, metrics.height() + 4)

        def mouseReleaseEvent(self, event):
            if self._link and event.button() == QtCore.Qt.MouseButton.LeftButton \
                    and self.rect().contains(event.position().toPoint()):
                self.activated.emit()
            super().mouseReleaseEvent(event)

        def keyPressEvent(self, event):
            if self._link and event.key() in (
                    QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter, QtCore.Qt.Key.Key_Space):
                self.activated.emit()
                return
            super().keyPressEvent(event)

    return LibraryElidedLabel


def elided_label(QtCore, QtWidgets, parent, value: str, *, link: bool = False,
                 object_name: str = ""):
    label = _label_class(QtCore, QtWidgets)(parent, link=link)
    if object_name:
        label.setObjectName(object_name)
    label.set_full_text(value)
    return label


@lru_cache(maxsize=None)
def _detail_class(QtCore, QtWidgets):
    class LibraryRowDetail(QtWidgets.QWidget):
        """Opened-row panel: an identifier strip, then cards that re-flow by width."""

        def __init__(self, parent):
            super().__init__(parent)
            self.setObjectName("libraryDetail")
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
            self._grid = QtWidgets.QGridLayout(self)
            self._grid.setContentsMargins(60, 6, 16, 14)
            self._grid.setHorizontalSpacing(22)
            self._grid.setVerticalSpacing(14)
            self._groups: list[list[QtWidgets.QWidget]] = []
            self._footer: QtWidgets.QWidget | None = None
            self._rule: QtWidgets.QWidget | None = None
            self._shape: tuple[int, ...] | None = None

        def set_blocks(self, strip, cards, footer=None, rule=None):
            self._groups = [list(strip), list(cards)]
            self._footer = footer
            self._rule = rule
            for widget in (*strip, *cards, *([footer] if footer is not None else []),
                           *([rule] if rule is not None else [])):
                widget.setParent(self)
            self._shape = None
            self._arrange(self.width() or 800)

        def _arrange(self, width: int) -> None:
            left = 60 if width >= 560 else 38
            if self._grid.contentsMargins().left() != left:
                self._grid.setContentsMargins(left, 6, 16, 14)
                self._shape = None
            margins = self._grid.contentsMargins()
            inner = max(1, width - margins.left() - margins.right())
            shape = tuple(max(1, min(len(group) or 1, inner // 240)) for group in self._groups)
            if shape == self._shape:
                return
            self._shape = shape
            while self._grid.count():
                self._grid.takeAt(0)
            row = 0
            widest = max(shape)
            for number, (group, columns) in enumerate(zip(self._groups, shape)):
                for index, widget in enumerate(group):
                    self._grid.addWidget(widget, row + index // columns, index % columns,
                                         QtCore.Qt.AlignmentFlag.AlignTop)
                row += (len(group) + columns - 1) // columns
                if number == 0 and self._rule is not None:
                    self._grid.addWidget(self._rule, row, 0, 1, widest)
                    row += 1
            for column in range(widest):
                self._grid.setColumnStretch(column, 1)
            if self._footer is not None:
                self._grid.addWidget(self._footer, row, 0, 1, widest)

        def height_for_width(self, width: int) -> int:
            self._arrange(width)
            self.setFixedWidth(max(1, width))
            self._grid.activate()
            height = (self._grid.heightForWidth(width) if self._grid.hasHeightForWidth()
                      else self._grid.sizeHint().height())
            self.setMinimumWidth(0)
            self.setMaximumWidth(16777215)
            return height

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self._arrange(event.size().width())

    return LibraryRowDetail


def build_library_detail(window, row: Mapping[str, Any], text: Mapping[str, str],
                         QtCore, QtGui, QtWidgets, *, open_url, copy_text=None, parent=None):
    """Build the opened-row panel from the row the Library page already loaded."""
    from .icons import icon

    detail = _detail_class(QtCore, QtWidgets)(parent)
    dark = bool(getattr(window, "_dark", False))
    tones = {
        "accent": "#7ab4ff" if dark else "#175fe6",
        "muted": "#9faec4" if dark else "#66769c",
        "strong": "#b6c4d8" if dark else "#2f3b57",
    }

    def glyph(parent_widget, key: str, tone: str, size: int = 16) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(parent_widget)
        label.setFixedSize(size, size)
        label.setPixmap(icon(QtCore, QtGui, key, color=tones[tone], size=size).pixmap(
            QtCore.QSize(size, size), detail.devicePixelRatioF()))
        return label

    def heading(title: str, key: str, parent_widget) -> QtWidgets.QWidget:
        holder = QtWidgets.QWidget(parent_widget)
        inner = QtWidgets.QHBoxLayout(holder)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(6)
        inner.addWidget(glyph(holder, key, "accent", 16))
        label = QtWidgets.QLabel(title.upper(), holder)
        label.setObjectName("libraryDetailHeading")
        inner.addWidget(label, 1)
        return holder

    def block(title: str, key: str) -> tuple[QtWidgets.QWidget, QtWidgets.QVBoxLayout]:
        holder = QtWidgets.QWidget(detail)
        holder.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        layout = QtWidgets.QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(heading(title, key, holder))
        return holder, layout

    def value_label(parent_widget, value: str, *, muted: bool = False, elide: bool = False,
                    tooltip: str = ""):
        # Values wrap; only identifiers and file names (elide=True) are cut, with a tooltip.
        if elide:
            label = elided_label(QtCore, QtWidgets, parent_widget, value or MISSING)
        else:
            shown = re.sub(r"(?<=[_/.\-])(?=\w)", "\u200b", value or MISSING)  # allow breaks in long tokens
            label = QtWidgets.QLabel(shown, parent_widget)
            label.setToolTip(tooltip or value or "")
            label.setWordWrap(True)
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        if tooltip and elide:
            label.setToolTip(tooltip)
        if muted or not value or value == MISSING:
            label.setProperty("libraryMuted", True)
        return label

    def line(layout, left: str, right: str = "", *, muted: bool = False, elide: bool = False,
             glyph_key: str = "", stack: bool = False, tooltip: str = ""):
        holder = QtWidgets.QWidget(detail)
        inner = QtWidgets.QHBoxLayout(holder)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        if glyph_key:
            # Value-line icons sit below the section label: smaller and muted.
            inner.addWidget(glyph(holder, glyph_key, "muted", 13), 0, QtCore.Qt.AlignmentFlag.AlignTop)
        # ``stack`` puts the side value (a date) under the text instead of beside it,
        # so a narrow column never squeezes the text into one character per line.
        column = QtWidgets.QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        row_layout = column if stack else inner
        row_layout.addWidget(value_label(holder, left, muted=muted, elide=elide, tooltip=tooltip), 1,
                             QtCore.Qt.AlignmentFlag.AlignTop)
        if right:
            tail = QtWidgets.QLabel(right, holder)
            tail.setObjectName("libraryDetailSide")
            row_layout.addWidget(tail, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        if stack:
            inner.addLayout(column, 1)
        layout.addWidget(holder)

    blocks = []
    # DOI, journal and date of addition.
    doi_block, doi_layout = block(text.get("library_detail_doi", "DOI"), "fingerprint")
    doi = str(row.get("doi") or "").strip()
    if doi:
        link = elided_label(QtCore, QtWidgets, doi_block, doi, link=True, object_name="libraryDetailDoi")
        link.activated.connect(lambda url=library_doi_url(row): open_url(url))
        doi_layout.addWidget(link)
    else:
        doi_layout.addWidget(value_label(doi_block, MISSING))
    blocks.append(doi_block)
    journal_block, journal_layout = block(text.get("library_detail_journal", "Journal"), "book")
    journal_layout.addWidget(value_label(journal_block, library_journal_line(row)))
    blocks.append(journal_block)
    added_block, added_layout = block(text.get("library_detail_added", "Added"), "clock")
    added_layout.addWidget(value_label(added_block, format_library_date(library_added_value(row), text)))
    blocks.append(added_block)

    # Text and Original blocks.
    text_block, text_layout = block(text.get("library_detail_text", "Text"), "file-text")
    contents = [c for c in row.get("contents") or () if isinstance(c, Mapping)]
    tier_labels = {"fulltext": text.get("fulltext", "Full text"),
                   "abstract": text.get("abstract", "Abstract only")}
    tier_glyphs = {"fulltext": "file-text", "abstract": "align-left"}
    for content in contents:
        tier = str(content.get("tier") or "")
        chars = int(content.get("char_count") or 0)
        key = tier_glyphs.get(tier, "file-text")
        line(text_layout, tier_labels.get(tier, tier or MISSING),
             f"{QtCore.QLocale(getattr(window, '_language', 'en')).toString(chars)} "
             f"{text.get('characters', 'characters')}" if chars else "",
             glyph_key=key)
    if not contents:
        line(text_layout, text.get("library_detail_no_text", "No text stored"), muted=True,
             glyph_key="file-off")
    blocks.append(text_block)
    original_block, original_layout = block(text.get("library_detail_original", "Original"), "file-pdf")
    originals = [o for o in row.get("originals") or () if isinstance(o, Mapping)]
    for original in originals:
        name = library_original_name(original, text)
        is_pdf = str(original.get("file_format") or "").lower() == "pdf"
        line(original_layout, name, str(original.get("file_format") or "") if original.get("available") else "",
             elide=True, glyph_key="file-pdf" if is_pdf else "file")
    if not any(o.get("available") for o in originals):
        line(original_layout, text.get("library_no_original_stored", "No original file stored"),
             muted=True, glyph_key="file-off")
    blocks.append(original_block)

    # Provenance replaces any run linkage: how the work came in, newest first.
    provenance_block, provenance_layout = block(text.get("library_detail_provenance", "Provenance"), "history")
    entries = provenance_entries(row, text)
    for label, stamp, raw_codes in entries:
        line(provenance_layout, label, format_library_date(stamp, text) if stamp else "",
             glyph_key="file-text", stack=True, tooltip=raw_codes)
    if not entries:
        line(provenance_layout, MISSING, muted=True)
    blocks.append(provenance_block)

    rule = QtWidgets.QFrame(detail)
    rule.setObjectName("libraryDetailRule")
    rule.setFixedHeight(1)
    footer = None
    text_path = next((str(c.get("path")) for c in contents if c.get("path")), "")
    if text_path:
        footer = QtWidgets.QWidget(detail)
        footer_layout = QtWidgets.QHBoxLayout(footer)
        footer_layout.setContentsMargins(0, 0, 0, 0)
        footer_layout.setSpacing(6)
        footer_layout.addStretch(1)
        footer_layout.addWidget(glyph(footer, "eye", "accent"))
        show = elided_label(QtCore, QtWidgets, footer, text.get("library_show_text", "Show text"),
                            link=True, object_name="libraryDetailShowText")
        show.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Preferred)
        show.fit_to_text(24)
        show.activated.connect(lambda path=text_path: open_url(path, local=True))
        footer_layout.addWidget(show)
    detail.set_blocks(blocks[:3], blocks[3:], footer, rule)
    return detail
