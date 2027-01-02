# core/gui/presentation/desktop_layout.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Atlante presentation helpers. Qt is supplied by the optional desktop shell.

Page layouts live in the sibling modules; every name stays importable from here.
"""
from __future__ import annotations

from collections.abc import Mapping  # noqa: F401  (re-exported name)
from ..sources.filter_menu import (  # noqa: F401  (re-exported names)
    configure_source_filter_button,
    create_checkbox_source_menu,
    refresh_checkbox_source_menu,
    set_source_filter_count,
)
from .analysis_page import install_analysis  # noqa: F401
from .analysis_update import update_analysis  # noqa: F401
from .atlas_stylesheet import stylesheet  # noqa: F401
from .jury_model_button import make_jury_model_button  # noqa: F401
from .source_filters import (  # noqa: F401
    apply_source_counts,
    filtered_source_page,
    install_source_filters,
    matches_source,
    refresh_source_filters,
    set_source_filter_button_text,
)
from .source_outcomes import (  # noqa: F401
    OUTCOME_SUMMARY_ORDER,
    install_source_badges,
    make_outcome_distribution_bar,
    source_outcome_counts,
    source_row_outcomes,
    update_outcome_summary,
)


def navigation_icon(QtCore, QtGui, index, dark=False):
    """Small monoline navigation glyphs drawn with the same theme ink."""
    import math
    canvas = QtGui.QPixmap(24, 24)
    canvas.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(canvas)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.setPen(QtGui.QPen(QtGui.QColor("#a6b8d1" if dark else "#526780"), 1.7))
    if index == 0:
        painter.drawRoundedRect(QtCore.QRectF(5, 3, 14, 18), 1, 1)
        painter.drawLine(8, 9, 16, 9)
        painter.drawLine(8, 13, 16, 13)
        painter.drawLine(8, 17, 13, 17)
    elif index == 1:
        painter.drawEllipse(QtCore.QRectF(3, 3, 18, 18))
        painter.drawLine(12, 6, 12, 12)
        painter.drawLine(12, 12, 16, 15)
    elif index == 2:
        for x in (4, 10, 16):
            painter.drawRoundedRect(QtCore.QRectF(x, 4, 4, 17), .5, .5)
    else:
        painter.drawEllipse(QtCore.QRectF(5, 5, 14, 14))
        painter.drawEllipse(QtCore.QRectF(9, 9, 6, 6))
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            painter.drawLine(QtCore.QPointF(12+8*math.cos(rad),12+8*math.sin(rad)),
                             QtCore.QPointF(12+11*math.cos(rad),12+11*math.sin(rad)))
    painter.end()
    return QtGui.QIcon(canvas)



def settings_category(row):
    """Curated GUI settings, independent of the engine's environment inventory."""
    name = str(row.get("name") or "")
    if name in {"CITATION_VERIFIER_MAILTO", "CITATION_VERIFIER_VERIFY_TABLE_CITATIONS"}:
        return "general"
    if name in {"CITATION_VERIFIER_OCR_LANG", "CITATION_VERIFIER_OA_ALTERNATES",
                "CITATION_VERIFIER_WAYBACK", "CITATION_VERIFIER_PERMA",
                "CITATION_VERIFIER_GUIDED_SEARCH_URL", "CITATION_VERIFIER_GUIDED_SEARCH_QUERY"}:
        return "fetch"
    if name == "CITATION_VERIFIER_SIGNING_KEY_FILE":
        return "general"
    if row.get("group") == "resolution" and (row.get("secret") or name.endswith(
            ("_API_KEY", "_API_TOKEN", "_ACCESS_TOKEN"))):
        return "resolution"
    if name in {"SEARXNG_URL", "CITATION_VERIFIER_RESOLVE_WEB_SEARCH"}:
        return "resolution"
    if name.startswith("BIBLIO_GLUTTON_") and name.endswith(("_URL", "_HOST")):
        return "resolution"
    return "hidden"



def fade_in(widget, QtCore, QtWidgets):
    """A short content transition; it never gates background work or user input."""
    effect = QtWidgets.QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    # Owned by the effect, which the next fade replaces and deletes.
    animation = QtCore.QPropertyAnimation(effect, b"opacity", effect)
    animation.setStartValue(.35)
    animation.setEndValue(1.0)
    animation.setDuration(160)
    animation.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
    widget._atlante_fade = animation
    animation.start()


def empty_state(parent, QtCore, QtWidgets, message):
    view = QtWidgets.QWidget(parent)
    layout = QtWidgets.QVBoxLayout(view)
    layout.addStretch()
    label = QtWidgets.QLabel(message, view)
    label.setObjectName("pageSubtitle")
    label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    label.setWordWrap(True)
    layout.addWidget(label)
    layout.addStretch()
    return view

