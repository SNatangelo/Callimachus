# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only viewer for the text extracted from a retrieved source.

The text is the file already stored in the run for the source's best retrieved
text; nothing is fetched, re-extracted or modified here. Qt is bound lazily.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

MIN_FONT_PX = 10
MAX_FONT_PX = 24
DEFAULT_FONT_PX = 14


def extracted_text_record(row: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the stored best-source record of a source row, or an empty mapping."""
    details = row.get("details") if isinstance(row.get("details"), Mapping) else {}
    fetch = details.get("fetch") if isinstance(details.get("fetch"), Mapping) else {}
    best = fetch.get("best_source")
    return best if isinstance(best, Mapping) else {}


def read_extracted_text(record: Mapping[str, Any]) -> str | None:
    """Read the stored text through the run-confined path; None when unavailable."""
    preview_path = record.get("preview_path")
    if not isinstance(preview_path, str) or not preview_path:
        return None
    try:
        text = Path(preview_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return text if text.strip() else None


def extracted_text_meta(
    record: Mapping[str, Any], body: str | None, text: Mapping[str, str],
) -> str:
    """Compose "Testo estratto · PDF · N caratteri" from stored facts only."""
    parts = [text["extracted_text_title"]]
    file_format = str(record.get("file_format") or "").strip()
    if file_format:
        parts.append(file_format.upper())
    if body is not None:
        parts.append(text["extracted_text_chars"].format(count=f"{len(body):,}"))
    return " · ".join(parts)


def clamp_font_px(value: int) -> int:
    return max(MIN_FONT_PX, min(MAX_FONT_PX, value))


def build_text_viewer_dialog(
    parent, QtCore, QtGui, QtWidgets, *, title: str, meta_text: str,
    labels: Mapping[str, str], body: str | None,
):
    """Build the read-only text viewer and return ``(dialog, meta, view, set_text)``.

    ``labels`` carries ``font_smaller``, ``font_larger``, ``copy``, ``close`` and
    ``empty``. ``set_text(text, available)`` replaces the shown text; Copy (and
    the view) are enabled only when ``available`` is true, and Copy copies
    exactly the text last shown as available.
    """
    dialog = QtWidgets.QDialog(parent)
    dialog.setObjectName("extractedTextDialog")
    dialog.setWindowTitle(title)
    dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(12)

    header = QtWidgets.QHBoxLayout()
    meta = QtWidgets.QLabel(meta_text, dialog)
    meta.setObjectName("extractedTextMeta")
    meta.setWordWrap(True)
    header.addWidget(meta, 1)
    smaller = QtWidgets.QToolButton(dialog)
    larger = QtWidgets.QToolButton(dialog)
    for button, label, tip in (
        (smaller, "A−", labels["font_smaller"]),
        (larger, "A+", labels["font_larger"]),
    ):
        button.setText(label)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.setMinimumSize(36, 36)
        header.addWidget(button)
    layout.addLayout(header)

    view = QtWidgets.QPlainTextEdit(dialog)
    view.setObjectName("extractedTextView")
    view.setReadOnly(True)
    layout.addWidget(view, 1)

    def set_font(px: int) -> None:
        px = clamp_font_px(px)
        dialog._font_px = px
        font = QtGui.QFont(view.font())
        font.setPixelSize(px)
        view.setFont(font)
        # An inherited stylesheet font-size (Guided Fetch) would override setFont.
        view.setStyleSheet(f"font-size: {px}px;")
        smaller.setEnabled(px > MIN_FONT_PX)
        larger.setEnabled(px < MAX_FONT_PX)

    smaller.clicked.connect(lambda: set_font(dialog._font_px - 1))
    larger.clicked.connect(lambda: set_font(dialog._font_px + 1))
    set_font(DEFAULT_FONT_PX)

    footer = QtWidgets.QHBoxLayout()
    footer.addStretch(1)
    copy = QtWidgets.QPushButton(labels["copy"], dialog)
    copy.clicked.connect(
        lambda: QtGui.QGuiApplication.clipboard().setText(dialog._copy_text)
    )
    close = QtWidgets.QPushButton(labels["close"], dialog)
    close.setDefault(True)
    close.clicked.connect(dialog.close)
    footer.addWidget(copy)
    footer.addWidget(close)
    layout.addLayout(footer)

    def set_text(shown: str, available: bool) -> None:
        dialog._copy_text = shown if available else ""
        view.setPlainText(shown)
        view.setEnabled(available)
        copy.setEnabled(available)

    if body is not None:
        set_text(body, True)
    else:
        set_text(labels["empty"], False)
    return dialog, meta, view, set_text


def show_extracted_text_dialog(window, QtCore, QtGui, QtWidgets, row, text) -> None:
    """Open the resizable viewer over the page without blocking the event loop."""
    record = extracted_text_record(row)
    body = read_extracted_text(record)
    dialog, _meta, _view, _set_text = build_text_viewer_dialog(
        window, QtCore, QtGui, QtWidgets,
        title=text["extracted_text_title"],
        meta_text=extracted_text_meta(record, body, text),
        labels={
            "font_smaller": text["extracted_text_font_smaller"],
            "font_larger": text["extracted_text_font_larger"],
            "copy": text["extracted_text_copy"],
            "close": text["close"],
            "empty": text["extracted_text_empty"],
        },
        body=body,
    )
    dialog.setModal(True)
    dialog.resize(720, 560)
    window._extracted_text_dialog = dialog
    dialog.show()
