# tests/test_outcome_legend_wrapping.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The legend of a completed run wraps between entries, never inside one."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

_LOCALES = Path(__file__).resolve().parents[1] / "core" / "gui" / "assets" / "locales"
_RESULTS = (
    "supports", "partial", "contradicts", "related", "off_topic", "non_decidable", "", "",
)


@pytest.fixture
def widgets(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtGui, QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield QtCore, QtGui, QtWidgets
    app.processEvents()


def _legend(widgets, language):
    from core.gui.presentation.source_outcomes import (
        make_outcome_distribution_bar, update_outcome_summary,
    )
    QtCore, QtGui, QtWidgets = widgets
    text = json.loads((_LOCALES / f"{language}.json").read_text(encoding="utf-8"))
    frame = QtWidgets.QFrame()
    legend = QtWidgets.QLabel(frame)
    legend.setTextFormat(QtCore.Qt.TextFormat.RichText)
    legend.setWordWrap(True)
    window = SimpleNamespace(
        _atlas_outcome_summary=frame, _atlas_outcome_legend=legend,
        _atlas_outcome_bar=make_outcome_distribution_bar(QtCore, QtGui, QtWidgets, frame),
        _source_rows=[{"result": result} for result in _RESULTS],
        _current_report_path=lambda: "report.html", _dark=False,
    )
    update_outcome_summary(window, text)
    names = [text["done_summary_sources"].format(count=8)] + [
        f"● {2 if key == 'none' else 1} {text[f'source_outcome_{key}']}"
        for key in ("supports", "related", "off_topic", "partial", "non_decidable",
                    "contradicts", "none")
    ]
    return window, names


def _lines(widgets, legend, width):
    """The visual lines Qt gives to the legend text at a width."""
    _QtCore, QtGui, _QtWidgets = widgets
    document = QtGui.QTextDocument()
    document.setDefaultFont(legend.font())
    document.setDocumentMargin(0)
    document.setHtml(legend.text())
    document.setTextWidth(width)
    document.documentLayout().documentSize()
    block = document.firstBlock()
    layout = block.layout()
    return [
        block.text()[line.textStart():line.textStart() + line.textLength()]
        for line in (layout.lineAt(index) for index in range(layout.lineCount()))
    ]


@pytest.mark.parametrize("language", ["en", "it"])
def test_legend_entries_have_no_breakable_space(widgets, language):
    _QtCore, QtGui, _QtWidgets = widgets
    window, names = _legend(widgets, language)
    document = QtGui.QTextDocument()
    document.setHtml(window._atlas_outcome_legend.text())
    # The only ordinary spaces are the ones between two entries.
    entries = document.firstBlock().text().split(" ")
    assert [entry.replace("\u00a0", " ").strip() for entry in entries] == names

    summary = f"{names[0]}: " + ", ".join(name[2:] for name in names[1:])
    for widget in (
        window._atlas_outcome_summary, window._atlas_outcome_bar, window._atlas_outcome_legend,
    ):
        assert widget.accessibleName() == widget.toolTip() == summary
        assert "\u00a0" not in summary


@pytest.mark.parametrize("language", ["en", "it"])
def test_narrow_legend_wraps_only_between_entries(widgets, language):
    window, names = _legend(widgets, language)
    legend = window._atlas_outcome_legend
    one_line = _lines(widgets, legend, 10_000)
    assert len(one_line) == 1
    widest = max(legend.fontMetrics().horizontalAdvance(name) for name in names) + 40
    seen = set()
    for width in range(widest, widest * 4, 7):
        lines = _lines(widgets, legend, width)
        seen.add(len(lines))
        shown = [
            entry.replace("\u00a0", " ").strip()
            for line in lines for entry in line.strip(" ").split(" ")
        ]
        assert shown == names, width
    assert max(seen) > 2
