# core/gui/reviews/library_review_style.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Palette and stylesheet of the Library review dialog (no Qt)."""
from __future__ import annotations

from pathlib import Path

from ..presentation.desktop_layout import stylesheet as atlante_stylesheet

_TONES = {
    False: {"ready": "#145e34", "review": "#6e4800", "error": "#8f2434", "muted": "#52617d"},
    True: {"ready": "#b5eed3", "review": "#ffe0a1", "error": "#ffb8bd", "muted": "#a4bad7"},
}
_CHIPS = {
    False: {"ready": "#d7efe0", "review": "#f6e8c7", "error": "#fbdde1"},
    True: {"ready": "#14382c", "review": "#43351a", "error": "#3b1d24"},
}
_GROUPS = (
    ("ready", "library_group_ready", "circle-check"),
    ("review", "library_group_review", "alert-circle"),
    ("error", "library_group_error", "file-alert"),
)
_ACCENT = {False: "#175fe6", True: "#7ab4ff"}
_STRONG = {False: "#2f3b57", True: "#b6c4d8"}


def review_dialog_stylesheet(*, dark: bool, compact: bool, font_size: int) -> str:
    """Application stylesheet plus the Library review dialog rules."""
    from ..desktop import _stylesheet

    tones = _TONES[dark]
    chips = _CHIPS[dark]
    line = "#34455b" if dark else "#d1def2"
    open_fill = "#1b2c42" if dark else "#edf4ff"
    accent = "#7ab4ff" if dark else "#175fe6"
    strong = _STRONG[dark]
    surface = "#182330" if dark else "#ffffff"
    edge = "#4d6480" if dark else "#9fb1cf"
    on_accent = "#102034" if dark else "#ffffff"
    selected = "#1d3a63" if dark else "#e3efff"
    assets = Path(__file__).parent.parent / "assets"
    checkmark = (assets / "checkmark.svg").as_posix()
    minus = (assets / "indeterminate.svg").as_posix()
    return (
        _stylesheet(dark=dark, font_size=font_size)
        + atlante_stylesheet(dark=dark, font_size=font_size)
        + f"""
        QLabel#libraryReviewHeading {{ font-size: {font_size + (5 if compact else 7)}px; font-weight: 700; }}
        QLabel#libraryReviewSubtitle {{ color: {strong}; font-size: {font_size + 1}px; }}
        QToolButton#libraryReviewClose, QToolButton#libraryReviewChevron {{ background: transparent; border: 1px solid transparent; padding: 0; border-radius: 6px; }}
        QToolButton#libraryReviewClose:hover {{ background: {open_fill}; }}
        QPushButton#libraryReviewButton {{ background: {surface}; border: 1px solid {edge}; padding: 5px 10px; }}
        QPushButton#libraryReviewButton:disabled {{ background: {line}; border-color: {line}; color: {tones['muted']}; }}
        QCheckBox#libraryReviewCheck::indicator, QCheckBox#librarySelectAll::indicator {{ width: 16px; height: 16px; border: 1.5px solid {strong}; border-radius: 4px; background: {surface}; }}
        QCheckBox#libraryReviewCheck::indicator:checked, QCheckBox#librarySelectAll::indicator:checked {{ background: {accent}; border-color: {accent}; image: url("{checkmark}"); }}
        QCheckBox#librarySelectAll::indicator:indeterminate {{ background: {accent}; border-color: {accent}; image: url("{minus}"); }}
        QCheckBox#libraryReviewCheck::indicator:disabled, QCheckBox#librarySelectAll::indicator:disabled {{ background: {line}; border-color: {line}; }}
        QCheckBox#libraryReviewCheck::indicator:checked:disabled {{ background: {line}; image: none; }}
        QFrame#libraryDoiChip {{ background: {surface}; border: 1px solid {edge}; border-radius: 6px; }}
        QFrame#libraryDoiChip[selected="true"] {{ border-color: {accent}; background: {selected}; }}
        QPushButton#libraryDoiChoice {{ background: transparent; border: 0; padding: 5px 8px 5px 10px; font-weight: 600; text-align: left; }}
        QToolButton#libraryDoiOpen {{ background: transparent; border: 0; border-left: 1px solid {line}; border-radius: 0; padding: 0; }}
        QToolButton#libraryDoiOpen:hover {{ background: {open_fill}; }}
        QLabel#libraryIdentityHint {{ color: {tones['muted']}; }}
        QFrame#libraryIdentitySegments {{ border: 1px solid {edge}; border-radius: 6px; background: {surface}; }}
        QFrame#libraryIdentitySegments QPushButton {{ border: 0; border-right: 1px solid {line}; border-radius: 0; padding: 6px 10px; background: transparent; }}
        QFrame#libraryIdentitySegments QPushButton:checked {{ background: {accent}; color: {on_accent}; }}
        QPushButton#libraryIdentityLookup, QPushButton#libraryIdentityOpenFile {{ background: transparent; border: 0; color: {accent}; padding: 4px 2px; }}
        QPushButton#libraryIdentityLookup:disabled, QPushButton#libraryIdentityOpenFile:disabled {{ background: transparent; color: {tones['muted']}; }}
        QLineEdit {{ padding: 5px 10px; background: {surface}; }}
        QLabel#libraryReviewStatus {{ padding: 2px 0; }}
        QLabel#libraryReviewFooter {{ color: {tones['muted']}; }}
        QProgressBar#libraryImportProgressBar {{ min-height: 14px; border-radius: 7px; }}
        QScrollArea#libraryReviewScroll, QWidget#libraryReviewContent {{ background: transparent; border: 0; }}
        QFrame#libraryReviewGroup {{ border-bottom: 1px solid {line}; background: transparent; }}
        QLabel#libraryReviewGroupTitle {{ font-weight: 700; letter-spacing: 1px; font-size: {font_size}px; }}
        QLabel#libraryReviewGroupTitle[tone="ready"] {{ color: {tones['ready']}; }}
        QLabel#libraryReviewGroupTitle[tone="review"] {{ color: {tones['review']}; }}
        QLabel#libraryReviewGroupTitle[tone="error"] {{ color: {tones['error']}; }}
        QLabel#libraryReviewCount {{ font-weight: 700; padding: 1px 8px; border-radius: 9px; }}
        QLabel#libraryReviewCount[tone="ready"] {{ background: {chips['ready']}; color: {tones['ready']}; }}
        QLabel#libraryReviewCount[tone="review"] {{ background: {chips['review']}; color: {tones['review']}; }}
        QLabel#libraryReviewCount[tone="error"] {{ background: {chips['error']}; color: {tones['error']}; }}
        QFrame#libraryReviewRow {{ border-bottom: 1px solid {line}; background: transparent; }}
        QFrame#libraryReviewRow[open="true"] {{ background: {open_fill}; border-bottom-color: transparent; }}
        QFrame#libraryReviewRow QLabel {{ background: transparent; }}
        QLabel#libraryReviewTitle {{ font-weight: 700; }}
        QLabel#libraryReviewTitle[muted="true"], QLabel#libraryReviewMeta[muted="true"] {{ color: {tones['muted']}; font-style: italic; }}
        QLabel#libraryReviewReason[tone="ready"] {{ color: {tones['ready']}; }}
        QLabel#libraryReviewReason[tone="review"] {{ color: {tones['review']}; }}
        QLabel#libraryReviewReason[tone="error"] {{ color: {tones['error']}; }}
        QFrame#libraryIdentityEditor {{ background: {open_fill}; border: 0; border-bottom: 1px solid {line}; }}
        QLabel#libraryIdentityCaption {{ color: {strong}; font-weight: 700; font-size: {font_size}px; }}
        QPushButton#libraryIdentityCancel {{ background: {surface}; border: 1px solid {edge}; color: {strong}; }}
        QPushButton#libraryIdentityOk {{ background: {accent}; color: {'#102034' if dark else '#ffffff'}; border-color: {accent}; }}
        QPushButton#libraryIdentityOk:hover {{ background: {'#a1cbff' if dark else '#1351c4'}; }}
        QPushButton#libraryIdentityOk:disabled {{ background: {line}; color: {tones['muted']}; border-color: {line}; }}
        QCheckBox:hover {{ color: {accent}; }}
        QCheckBox::indicator:hover {{ background: {'#223b59' if dark else '#edf4ff'};
            border-color: {accent}; }}
        QCheckBox::indicator:pressed {{ background: {'#304e70' if dark else '#d9e8fc'};
            border-color: {accent}; }}
        """
    )
