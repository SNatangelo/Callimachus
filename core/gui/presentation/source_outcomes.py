# core/gui/presentation/source_outcomes.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source-table badges, outcome distribution bar and outcome summary."""
from __future__ import annotations

from collections.abc import Mapping

SOURCE_TITLE_MINIMUM_WIDTH = 140


def source_label_column_minimums(QtGui, window, text) -> dict[int, int]:
    """Minimum widths that keep each state label of the source table whole.

    Icon, cell padding and the longest label of the Text (4), Resolution (6)
    and Outcome (7) columns; a narrow viewport then elides the title instead
    of the state. The themed table font is not applied when the table is
    built, so it is sized from the window font.
    """
    font = QtGui.QFont(window.source_table.font())
    font.setPixelSize(window._font_size + 2)
    metrics = QtGui.QFontMetrics(font)

    def column_width(keys):
        return 48 + max(metrics.horizontalAdvance(text.get(key, "")) for key in keys)

    return {
        # The title keeps a readable width: the label columns give way first.
        1: SOURCE_TITLE_MINIMUM_WIDTH,
        4: column_width((
            "fulltext", "abstract", "no_text",
            "source_text_queued", "source_text_to_provide",
        )),
        6: column_width((
            "source_resolve_identified", "source_resolve_queued",
            "source_resolve_not_identified", "source_review_to_decide",
            "source_review_read",
        )),
        7: column_width(OUTCOME_LABEL_KEYS),
    }


def install_source_badges(window,QtCore,QtGui,QtWidgets,text):
    class TextBadge(QtWidgets.QStyledItemDelegate):
        def paint(self,painter,option,index):
            row = index.siblingAtColumn(0).data(QtCore.Qt.ItemDataRole.UserRole)
            if not isinstance(row,Mapping):
                return super().paint(painter,option,index)
            # Fetch-phase status cells carry a themed icon and coloured text:
            # draw them as a plain item, not as the end-of-run tier pill.
            if index.data(QtCore.Qt.ItemDataRole.DecorationRole) is not None:
                return super().paint(painter,option,index)
            styled=QtWidgets.QStyleOptionViewItem(option)
            self.initStyleOption(styled,index)
            styled.text=""
            styled.backgroundBrush=QtGui.QBrush(QtCore.Qt.BrushStyle.NoBrush)
            option.widget.style().drawControl(QtWidgets.QStyle.ControlElement.CE_ItemViewItem,styled,painter,option.widget)
            tier=str(row.get("availability") or row.get("text") or "none").lower()
            dark=window._dark
            ink,bg=("#b1e8cf","#1b4938") if dark else ("#11825a","#e0f4e9")
            if tier != "fulltext":
                ink,bg=("#adbad2","#253344") if dark else ("#78859c","#eef1f7")
            label=str(index.data() or "")
            painter.save()
            badge_font = QtGui.QFont(option.font)
            badge_font.setPixelSize(max(12, window._font_size-1))
            painter.setFont(badge_font)
            metrics=QtGui.QFontMetrics(badge_font)
            width=min(option.rect.width()-12,metrics.horizontalAdvance(label)+20)
            badge=QtCore.QRect(option.rect.x()+6,option.rect.center().y()-16,width,32)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QColor(bg));painter.drawRoundedRect(badge,5,5)
            painter.setPen(QtGui.QColor(ink))
            painter.drawText(badge.adjusted(10,0,-6,0),QtCore.Qt.AlignmentFlag.AlignVCenter,metrics.elidedText(label,QtCore.Qt.TextElideMode.ElideRight,width-16))
            painter.restore()
    window.source_table.setItemDelegateForColumn(4,TextBadge(window.source_table))

    class ResultDot(QtWidgets.QStyledItemDelegate):
        def paint(self, painter, option, index):
            # Completed-run outcome cells carry their own themed icon and
            # coloured label: draw them as plain items.
            if index.data(QtCore.Qt.ItemDataRole.DecorationRole) is not None:
                return super().paint(painter, option, index)
            row = index.siblingAtColumn(0).data(QtCore.Qt.ItemDataRole.UserRole)
            outcomes = row.get("outcomes") or () if isinstance(row, Mapping) else ()
            # A marker decorates an existing single pair outcome; mixed source
            # facts keep their original text, without an aggregate verdict.
            colors = {"supports":"#139a63", "partial":"#e3a51c",
                      "contradicts":"#e05858", "related":"#7b89ac",
                      "off_topic":"#8b81aa", "non_decidable":"#8992a1",
                      "uncertain":"#7f9a3a"}
            color = colors.get(outcomes[0]) if len(outcomes) == 1 else None
            if color is None:
                return super().paint(painter, option, index)
            styled = QtWidgets.QStyleOptionViewItem(option)
            self.initStyleOption(styled, index)
            label = styled.text
            styled.text = ""
            option.widget.style().drawControl(QtWidgets.QStyle.ControlElement.CE_ItemViewItem, styled, painter, option.widget)
            painter.save()
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QColor(color))
            painter.drawEllipse(QtCore.QPointF(option.rect.left()+13, option.rect.center().y()), 5, 5)
            painter.setFont(option.font)
            painter.setPen(styled.palette.color(QtGui.QPalette.ColorRole.Text))
            rect = option.rect.adjusted(26,0,-5,0)
            painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignVCenter,
                             QtGui.QFontMetrics(option.font).elidedText(label,QtCore.Qt.TextElideMode.ElideRight,rect.width()))
            painter.restore()
    window.source_table.setItemDelegateForColumn(7,ResultDot(window.source_table))


# Distribution bar and legend order, kept identical for both (None = not verified).
OUTCOME_SUMMARY_ORDER = (
    "supports", "uncertain", "related", "off_topic", "partial", "non_decidable",
    "contradicts", None,
)

# Every name an Outcome cell can show, to size its column.
OUTCOME_LABEL_KEYS = (
    *(f"source_outcome_{key or 'none'}" for key in OUTCOME_SUMMARY_ORDER),
    "claim_outcome_overclaim",
)


def source_row_outcomes(row):
    """Known outcomes and unknown parts recorded in one source row's result."""
    from core.gui.sources.outcomes import parse_result_outcomes
    return parse_result_outcomes(row.get("result") or row.get("verdict"))


def source_outcome_counts(rows):
    """Count sources once each by their worst known outcome (None = not verified)."""
    from core.gui.sources.outcomes import worst_outcome
    counts = {key: 0 for key in OUTCOME_SUMMARY_ORDER}
    for row in rows:
        if isinstance(row, Mapping):
            counts[worst_outcome(source_row_outcomes(row)[0])] += 1
    return counts


def make_outcome_distribution_bar(QtCore, QtGui, QtWidgets, parent):
    """Thin rounded bar whose segments are proportional to outcome counts."""
    class OutcomeDistributionBar(QtWidgets.QWidget):
        def __init__(self, owner):
            super().__init__(owner)
            self._segments = ()
            self._colors = {}
            self.setFixedHeight(10)
            self.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Fixed,
            )

        def set_segments(self, segments, colors):
            """segments: ((outcome, count), ...) with non-zero counts."""
            segments, colors = tuple(segments), dict(colors)
            if segments != self._segments or colors != self._colors:
                self._segments, self._colors = segments, colors
                self.update()

        def segments(self):
            return self._segments

        def paintEvent(self, _event):
            total = sum(count for _outcome, count in self._segments)
            if total <= 0:
                return
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            rect = QtCore.QRectF(self.rect())
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(rect, rect.height() / 2, rect.height() / 2)
            painter.setClipPath(clip)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            done = 0
            for outcome, count in self._segments:
                left = rect.width() * done / total
                done += count
                right = rect.width() * done / total
                painter.setBrush(QtGui.QColor(self._colors.get(outcome, "#66769c")))
                painter.drawRect(QtCore.QRectF(left, 0, right - left, rect.height()))
            painter.end()

    return OutcomeDistributionBar(parent)


def update_outcome_summary(window, text):
    """Refresh the completed-run distribution bar and legend from loaded rows."""
    import html
    from core.gui.sources.outcomes import outcome_color
    frame = getattr(window, "_atlas_outcome_summary", None)
    if frame is None:
        return
    rows = list(window._source_rows)
    visible = bool(window._current_report_path()) and bool(rows)
    frame.setVisible(visible)
    if not visible:
        return
    dark = bool(window._dark)
    counts = source_outcome_counts(rows)
    segments = tuple(
        (outcome, counts[outcome]) for outcome in OUTCOME_SUMMARY_ORDER
        if counts[outcome]
    )
    colors = {outcome: outcome_color(outcome, dark=dark) for outcome, _n in segments}
    label_for = lambda outcome: text[f"source_outcome_{outcome or 'none'}"]
    total = len(rows)
    sources = (
        text["done_summary_sources_one"] if total == 1
        else text["done_summary_sources"].format(count=total)
    )
    plain = ", ".join(f"{count} {label_for(outcome)}" for outcome, count in segments)
    # Inside an entry every space is non-breaking: the legend wraps only at the
    # ordinary space between two entries.
    unbroken = lambda entry: html.escape(entry).replace(" ", "&nbsp;")
    parts = [unbroken(sources)] + [
        f'<span style="color:{colors[outcome]}">●</span>&nbsp;'
        f'{unbroken(f"{count} {label_for(outcome)}")}'
        for outcome, count in segments
    ]
    markup = "&nbsp;&nbsp;&nbsp; ".join(parts)
    summary = f"{sources}: {plain}"
    window._atlas_outcome_bar.set_segments(segments, colors)
    if window._atlas_outcome_legend.text() != markup:
        window._atlas_outcome_legend.setText(markup)
    for widget in (frame, window._atlas_outcome_bar, window._atlas_outcome_legend):
        widget.setAccessibleName(summary)
        widget.setToolTip(summary)
