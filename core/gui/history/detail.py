"""The expandable History detail panel (summary strip, progress or verdicts, sources, links).

The Qt panel is built lazily so this module imports without PySide6; the data it
shows comes from ``detail_data``.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache

from .detail_data import (
    DARK_TONES, MISSING, VERDICT_GROUPS, _KNOWN_OUTCOMES, history_detail_strip,
    history_outcome_counts, history_row_kind, history_source_blocks, history_stepper,
    history_verdict_blocks,
)


@lru_cache(maxsize=None)
def _detail_class(QtCore, QtGui, QtWidgets):
    class SegmentBar(QtWidgets.QWidget):
        def __init__(self, segments, track, parent=None):
            super().__init__(parent)
            self._segments = segments
            self._track = track
            self.setFixedHeight(7)

        def paintEvent(self, _event):
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            path = QtGui.QPainterPath()
            path.addRoundedRect(QtCore.QRectF(self.rect()), 3.5, 3.5)
            painter.setClipPath(path)
            painter.fillRect(self.rect(), QtGui.QColor(self._track))
            total = sum(weight for weight, _color in self._segments) or 1
            x = 0.0
            for weight, color in self._segments:
                width = self.width() * weight / total
                painter.fillRect(QtCore.QRectF(x, 0, width, self.height()), QtGui.QColor(color))
                x += width
            painter.end()

    class HistoryDetailPanel(QtWidgets.QWidget):
        """Summary strip, progress or verdicts, sources and links for one run."""

        def __init__(self, window, row, text, *, dark, on_link, icon_factory, parent=None):
            super().__init__(parent)
            self.setObjectName("historyDetail")
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
            self.row = dict(row)
            self.dark = dark
            self._window = window
            self._text = text
            self._on_link = on_link
            self._icon_factory = icon_factory
            self.ink = "#e6edf6" if dark else "#11183c"
            self.key = "#c4d0e2" if dark else "#2f3b57"
            self.sub = "#b6c4d8" if dark else "#4a5a7c"
            self.muted = "#9faec4" if dark else "#5a6a8c"
            self.line = "#34455b" if dark else "#d1def2"
            self.panel = "#223b59" if dark else "#edf4ff"
            self.surface = "#182330" if dark else "#ffffff"
            self.accent = "#7ab4ff" if dark else "#175fe6"
            self._layout_width = -1
            self._strip_cells = []
            self._cards = []
            self._card_groups = []
            self._links = []
            self.setStyleSheet(
                f"QWidget#historyDetail {{ background: {self.panel}; }}"
                f"QWidget#historyDetail QLabel {{ background: transparent; color: {self.ink}; }}"
                f"QLabel[sub=\"true\"] {{ color: {self.key}; }}"
                f"QLabel[muted=\"true\"] {{ color: {self.muted}; }}"
                f"QLabel[keyLabel=\"true\"] {{ font-size: 12px; font-weight: 700; color: {self.key}; }}"
                f"QLabel[groupLabel=\"true\"] {{ font-size: 11px; font-weight: 700; color: {self.sub}; }}"
                f"QLabel[big=\"true\"] {{ font-size: 22px; font-weight: 700; }}"
                f"QFrame[rule=\"true\"] {{ background: {self.line}; border: 0; max-height: 1px; min-height: 1px; }}"
                f"QFrame[chip=\"true\"] {{ background: {self.surface}; border: 1px solid {self.line};"
                " border-radius: 10px; }"
                f"QPushButton[historyLink=\"true\"] {{ background: transparent; border: 0; padding: 2px 0;"
                f" color: {self.accent}; font-weight: 600; text-align: left; }}"
                f"QPushButton[historyLink=\"true\"]:hover {{ text-decoration: underline; }}"
                f"QPushButton[historyLink=\"true\"]:disabled {{ color: {self.muted}; }}"
            )
            self._root = QtWidgets.QVBoxLayout(self)
            self._root.setContentsMargins(60, 6, 14, 12)
            self._root.setSpacing(10)
            self._build_strip()
            rule = QtWidgets.QFrame(self)
            rule.setProperty("rule", True)
            self._root.addWidget(rule)
            self._build_cards()
            self._build_links()

        # -- colours and icons ---------------------------------------------
        def tone(self, color):
            return DARK_TONES.get(color, color) if self.dark else color

        def _pixmap(self, key, color, size):
            ratio = max(1.0, float(self.devicePixelRatioF()))
            return self._icon_factory(key, color).pixmap(QtCore.QSize(size, size), ratio)

        def _icon_label(self, key, color, size=16, box=18):
            label = QtWidgets.QLabel(self)
            label.setFixedSize(box, box)
            label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            label.setPixmap(self._pixmap(key, color, size))
            return label

        def _dot(self, key, fill, *, dashed=False, size=18):
            """Filled round badge with a white vector glyph (dashed ring when empty)."""
            ratio = max(1.0, float(self.devicePixelRatioF()))
            pixmap = QtGui.QPixmap(int(size * ratio), int(size * ratio))
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(pixmap)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            if dashed:
                pen = QtGui.QPen(QtGui.QColor(self.muted), 1.5, QtCore.Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.setBrush(QtGui.QColor(self.surface))
                painter.drawEllipse(QtCore.QRectF(1, 1, size - 2, size - 2))
            else:
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.setBrush(QtGui.QColor(self.tone(fill)))
                painter.drawEllipse(QtCore.QRectF(0.5, 0.5, size - 1, size - 1))
                if key:
                    inner = size - 8
                    glyph = self._pixmap(key, "#0f1b2a" if self.dark else "#ffffff", inner)
                    painter.drawPixmap(QtCore.QPointF(4, 4), glyph)
            painter.end()
            label = QtWidgets.QLabel(self)
            label.setFixedSize(size, size)
            label.setPixmap(pixmap)
            return label

        # -- construction -------------------------------------------------
        def _label(self, value, *, key=False, sub=False, muted=False, big=False, bold=False,
                   group=False, wrap=False):
            label = QtWidgets.QLabel(value, self)
            if key or group:
                label.setProperty("keyLabel" if key else "groupLabel", True)
                label.setText(str(value).upper())
                font = label.font()
                font.setLetterSpacing(QtGui.QFont.SpacingType.PercentageSpacing, 104)
                label.setFont(font)
            if sub:
                label.setProperty("sub", True)
            if muted:
                label.setProperty("muted", True)
            if big:
                label.setProperty("big", True)
                label.setMinimumHeight(32)
            if bold:
                font = label.font()
                font.setBold(True)
                label.setFont(font)
            label.setWordWrap(wrap)
            label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.NoTextInteraction)
            return label

        def _key(self, text, icon_key):
            """Uppercase caption with its small accent icon."""
            host = QtWidgets.QWidget(self)
            layout = QtWidgets.QHBoxLayout(host)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            layout.addWidget(self._icon_label(icon_key, self.accent, 14, 16))
            layout.addWidget(self._label(text, key=True))
            layout.addStretch(1)
            return host

        def _count_row(self, container, icon_widget, label, number, bold=False, muted=False):
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(icon_widget)
            name = self._label(label, bold=bold, muted=muted)
            row.addWidget(name, 1)
            count = self._label(str(number), bold=True, muted=muted)
            count.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(count)
            container.addLayout(row)

        def _model_chip(self, value):
            chip = QtWidgets.QFrame(self)
            chip.setProperty("chip", True)
            layout = QtWidgets.QHBoxLayout(chip)
            layout.setContentsMargins(7, 2, 9, 2)
            layout.setSpacing(4)
            layout.addWidget(self._icon_label("hist-sparkles", self.accent, 13, 14))
            label = self._label(value, bold=True)
            layout.addWidget(label)
            chip.chip_label = label
            chip.chip_full = value
            return chip

        def _status_item(self, label, state):
            host = QtWidgets.QWidget(self)
            layout = QtWidgets.QHBoxLayout(host)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(5)
            if state == "ready":
                layout.addWidget(self._dot("hist-check", "#218447", size=16))
                color = self.tone("#218447")
            else:
                layout.addWidget(self._icon_label("hist-minus", self.muted, 14, 16))
                color = self.muted
            # Only a recorded state is emphasised; "not set" reads like its sibling metadata.
            text = self._label(label, bold=state == "ready")
            text.setStyleSheet(f"QLabel {{ color: {color}; background: transparent; }}")
            layout.addWidget(text)
            return host

        def _strip_cell(self, key_text, icon_key, items, *, wrap):
            cell = QtWidgets.QWidget(self)
            layout = QtWidgets.QVBoxLayout(cell)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(5)
            key = self._key(key_text, icon_key)
            layout.addWidget(key, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            value = QtWidgets.QWidget(cell)
            value_layout = QtWidgets.QVBoxLayout(value)
            value_layout.setContentsMargins(0, 0, 0, 0)
            value_layout.setSpacing(5)
            layout.addWidget(value)
            layout.addStretch(1)
            if not items:
                items = [self._label(MISSING, sub=True)]
            cell.key_widget = key
            cell.value_widget = value
            cell.items = items
            cell.wrap = wrap
            self.rewrap(cell, 10_000)
            return cell

        def rewrap(self, cell, width):
            """Pack the cell's items into rows that fit ``width`` (chips wrap)."""
            layout = cell.value_widget.layout()
            self._drain(layout)
            rows = []
            used = 0
            for item in cell.items:
                if hasattr(item, "chip_label"):
                    # A model name wider than its column is elided, never silently clipped.
                    item.chip_label.setText(item.chip_full)
                    item.chip_label.setToolTip("")
                    chrome = item.sizeHint().width() - item.chip_label.sizeHint().width()
                    room = max(24, width - chrome)
                    if item.chip_label.sizeHint().width() > room:
                        item.chip_label.setText(item.chip_label.fontMetrics().elidedText(
                            item.chip_full, QtCore.Qt.TextElideMode.ElideRight, room))
                        item.chip_label.setToolTip(item.chip_full)
                need = item.sizeHint().width()
                if not rows or not cell.wrap or used + 5 + need > width:
                    rows.append([])
                    used = 0
                rows[-1].append(item)
                used += need + (5 if len(rows[-1]) > 1 else 0)
            for members in rows:
                line = QtWidgets.QHBoxLayout()
                line.setContentsMargins(0, 0, 0, 0)
                line.setSpacing(5)
                for item in members:
                    line.addWidget(item)
                line.addStretch(1)
                layout.addLayout(line)

        def _drain(self, layout):
            while layout.count():
                item = layout.takeAt(0)
                child = item.layout()
                if child is not None:
                    self._drain(child)
                    child.deleteLater()

        def _build_strip(self):
            text = self._text
            strip = history_detail_strip(self.row, text, self._month_abbrev)
            self._strip = QtWidgets.QWidget(self)
            self._strip_grid = QtWidgets.QGridLayout(self._strip)
            self._strip_grid.setContentsMargins(0, 4, 0, 4)
            self._strip_grid.setHorizontalSpacing(18)
            self._strip_grid.setVerticalSpacing(10)
            duration = []
            for index, line in enumerate(strip["duration"]):
                duration.append(self._label(line, sub=index > 0))
            self._strip_cells.append(self._strip_cell(
                text["history_duration"], "hist-clock", duration, wrap=False))
            for key, label in (("jury1", text["history_jury1"]), ("jury2", text["history_jury2"])):
                self._strip_cells.append(self._strip_cell(
                    label, "hist-gavel", [self._model_chip(m) for m in strip[key]], wrap=True))
            ai_items = []
            summary = (self.row.get("strip") or {}).get("ai_summary") if isinstance(
                self.row.get("strip"), Mapping) else None
            if isinstance(summary, Mapping):
                if summary.get("state") == "not_set":
                    ai_items.append(self._status_item(text["history_ai_not_set"], "unset"))
                else:
                    if summary.get("model"):
                        ai_items.append(self._model_chip(str(summary["model"])))
                    if summary.get("state") == "ready":
                        ai_items.append(self._status_item(text["history_ai_ready"], "ready"))
            self._strip_cells.append(self._strip_cell(
                text["history_ai_summary"], "hist-sparkles", ai_items, wrap=True))
            self._root.addWidget(self._strip)

        def _month_abbrev(self, month):
            language = getattr(self._window, "_language", "en")
            return QtCore.QLocale(language).monthName(
                month, QtCore.QLocale.FormatType.ShortFormat).rstrip(".")

        def _card(self, title, icon_key):
            card = QtWidgets.QWidget(self)
            layout = QtWidgets.QVBoxLayout(card)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(2)
            layout.addWidget(self._key(title, icon_key))
            return card, layout

        def _build_cards(self):
            text = self._text
            self._cards_host = QtWidgets.QWidget(self)
            self._cards_grid = QtWidgets.QGridLayout(self._cards_host)
            self._cards_grid.setContentsMargins(0, 0, 0, 0)
            self._cards_grid.setHorizontalSpacing(22)
            self._cards_grid.setVerticalSpacing(14)
            kind = history_row_kind(self.row)
            loaded = not self.row.get("summary_pending")
            # Two cards sit side by side when there is room (stepper or
            # verdicts beside the sources), so counts stay near their labels.
            self._side_by_side = kind in {"paused", "active", "completed", "stopped"}
            if kind in {"paused", "active"}:
                self._cards.append(self._stepper_card())
            elif kind in {"completed", "stopped"}:
                card = self._verdict_card()
                if card is not None:
                    self._cards.append(card)
            if kind != "unavailable":
                self._cards.append(self._sources_card())
            if not self._cards and not loaded:
                self._cards.append(self._label(text["loading_run"], sub=True))
            self._root.addWidget(self._cards_host)

        def _step_palette(self, state):
            dark = self.dark
            return {
                "done": ("hist-check", "#218447", "#a5f3c5" if dark else "#145e34",
                         "rgba(165,243,197,0.14)" if dark else "rgba(33,132,71,0.13)"),
                "paused": ("hist-pause", "#c98a10", "#f7bd54" if dark else "#6e4800",
                           "rgba(247,189,84,0.18)" if dark else "rgba(201,138,16,0.20)"),
                "active": ("play", "#1769c2", "#8ec1ff" if dark else "#0f4aa8",
                           "rgba(122,180,255,0.18)" if dark else "rgba(23,95,230,0.14)"),
                "todo": ("", "", "#b6c4d8" if dark else "#3d4b6b",
                         "rgba(182,196,216,0.12)" if dark else "#dfe8f4"),
            }[state]

        def _stepper_card(self):
            text = self._text
            card, layout = self._card(text["history_progress"], "hist-route")
            labels = {
                "done": text["history_step_done"], "paused": text["history_step_paused"],
                "active": text["history_step_progress"], "todo": text["history_step_todo"],
            }
            steps = history_stepper(self.row)
            for index, (phase, state) in enumerate(steps):
                glyph, dot_color, tag_color, tag_bg = self._step_palette(state)
                frame = QtWidgets.QFrame(card)
                frame.setObjectName("stepCurrent" if state in {"paused", "active"} else "stepRow")
                if state in {"paused", "active"}:
                    frame.setStyleSheet(
                        f"QFrame#stepCurrent {{ background: {tag_bg}; border-radius: 6px; }}"
                    )
                line = QtWidgets.QHBoxLayout(frame)
                line.setContentsMargins(6, 3, 6, 3)
                line.setSpacing(10)
                line.addWidget(self._dot(glyph, dot_color, dashed=state == "todo"))
                name = self._label(
                    text["phase_" + phase], bold=state in {"paused", "active"},
                    muted=state == "todo",
                )
                line.addWidget(name, 1)
                badge = self._label(labels[state], bold=True)
                badge.setStyleSheet(
                    f"QLabel {{ color: {tag_color}; background: {tag_bg}; border-radius: 8px;"
                    " font-size: 12px; padding: 1px 8px; }"
                )
                line.addWidget(badge)
                layout.addWidget(frame)
                if index < len(steps) - 1:
                    link = QtWidgets.QFrame(card)
                    link.setFixedSize(2, 8)
                    link.setStyleSheet(
                        f"background: {self.tone('#218447') if state == 'done' else self.line}; border: 0;"
                    )
                    spacer = QtWidgets.QHBoxLayout()
                    spacer.setContentsMargins(6 + 8, 0, 0, 0)
                    spacer.addWidget(link)
                    spacer.addStretch(1)
                    layout.addLayout(spacer)
            return card

        def _verdict_card(self):
            text = self._text
            blocks = history_verdict_blocks(self.row, text)
            counts = history_outcome_counts(self.row)
            if counts is None:
                return None
            outcomes, open_count, total = counts
            if not total or not outcomes:  # never verified: the row says so
                return None
            card, layout = self._card(text["history_verdicts"], "hist-scale")
            supported = outcomes.get("supports", 0)
            headline = self._label(
                f"{supported} <span style='font-size:13px;font-weight:400;'>"
                f"{text['history_of_supported'].format(total=total)}</span>",
                big=True,
            )
            headline.setTextFormat(QtCore.Qt.TextFormat.RichText)
            layout.addWidget(headline)
            segments = []
            for _group, items in VERDICT_GROUPS:
                for outcome, _glyph, color, _bold in items:
                    if outcomes.get(outcome):
                        segments.append((outcomes[outcome], self.tone(color)))
            for outcome in sorted(set(outcomes) - _KNOWN_OUTCOMES):
                segments.append((outcomes[outcome], self.tone("#66769c")))
            if open_count:
                segments.append((open_count, self.tone("#8a9bba")))
            layout.addWidget(SegmentBar(segments, self.line, card))
            layout.addSpacing(4)
            self._fill_groups(card, layout, blocks)
            return card

        def _fill_groups(self, card, layout, blocks):
            """Group blocks sit in a grid that reflows to 1-3 columns with the width."""
            host = QtWidgets.QWidget(card)
            grid = QtWidgets.QGridLayout(host)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(24)
            grid.setVerticalSpacing(4)
            widgets = []
            for group, entries in blocks:
                block = QtWidgets.QWidget(host)
                inner = QtWidgets.QVBoxLayout(block)
                inner.setContentsMargins(0, 0, 0, 0)
                inner.setSpacing(2)
                inner.addWidget(self._label(group, group=True))
                for label, glyph, color, number, bold in entries:
                    dashed = not glyph
                    if glyph.startswith("hist-") and glyph in _DOT_GLYPHS:
                        icon_widget = self._dot(glyph, color)
                    elif dashed:
                        icon_widget = self._dot("", color, dashed=True)
                    else:
                        icon_widget = self._icon_label(glyph, self.tone(color))
                    self._count_row(inner, icon_widget, label, number, bold=bold, muted=dashed)
                inner.addStretch(1)
                widgets.append(block)
            layout.addWidget(host)
            self._card_groups.append((card, grid, widgets))

        def _sources_card(self):
            text = self._text
            card, layout = self._card(text["history_sources"], "library")
            data = history_source_blocks(self.row, text)
            if data is None:
                layout.addWidget(self._label(
                    text["loading_run"] if self.row.get("summary_pending") else MISSING,
                    sub=True,
                ))
                return card
            resolved, total, groups = data
            headline = self._label(
                f"{resolved} <span style='font-size:13px;font-weight:400;'>"
                f"{text['history_of_resolved'].format(total=total)}</span>",
                big=True,
            )
            headline.setTextFormat(QtCore.Qt.TextFormat.RichText)
            layout.addWidget(headline)
            segments = [
                (entry[3], self.tone(entry[2])) for _group, entries in groups for entry in entries
            ]
            layout.addWidget(SegmentBar(segments, self.line, card))
            layout.addSpacing(4)
            self._fill_groups(card, layout, groups)
            return card

        def _build_links(self):
            text = self._text
            self._links_host = QtWidgets.QWidget(self)
            self._links_grid = QtWidgets.QGridLayout(self._links_host)
            self._links_grid.setContentsMargins(0, 0, 0, 0)
            self._links_grid.setHorizontalSpacing(18)
            self._links_grid.setVerticalSpacing(2)
            for kind, long_key, short_key, icon_key in (
                ("sources", "view_sources", "history_link_sources_short", "hist-list-details"),
                ("stored", "history_stored_reports", "history_link_reports_short", "history"),
                ("folder", "history_open_run_folder", "history_link_folder_short", "folder"),
            ):
                button = QtWidgets.QPushButton(self)
                button.setProperty("historyLink", True)
                button.setProperty("longText", text[long_key])
                button.setProperty("shortText", text[short_key])
                button.setText(text[long_key])
                button.setIcon(self._icon_factory(icon_key, self.accent))
                button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
                button.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
                button.setFlat(True)
                button.clicked.connect(lambda _checked=False, kind=kind: self._on_link(kind))
                self._links.append((kind, button))
            self._root.addWidget(self._links_host)

        def link_button(self, kind):
            return next(button for name, button in self._links if name == kind)

        # -- responsive layout -----------------------------------------------
        def reflow(self, width: int) -> int:
            """Arrange blocks for ``width`` and return the height they need."""
            width = max(1, int(width))
            if width != self._layout_width:
                self._layout_width = width
                narrow = width < 520
                left = 36 if narrow else 60
                self._root.setContentsMargins(left, 6, 14, 12)
                inner = max(1, width - left - 14)
                self._arrange_strip(narrow, inner)
                columns = 2 if width >= 640 and self._side_by_side else 1
                self._arrange(self._cards_grid, self._cards, columns)
                card_width = inner if columns == 1 else (inner - 22) // 2
                self._arrange_groups(card_width)
                self._arrange_links(narrow, inner)
            self._root.activate()
            return max(self.sizeHint().height(), self.minimumSizeHint().height())

        def _clear(self, grid):
            while grid.count():
                grid.takeAt(0)

        def _arrange(self, grid, widgets, columns):
            self._clear(grid)
            for column in range(grid.columnCount() + 1):
                grid.setColumnStretch(column, 0)
            for index, widget in enumerate(widgets):
                grid.addWidget(widget, index // columns, index % columns, QtCore.Qt.AlignmentFlag.AlignTop)
            for column in range(columns):
                grid.setColumnStretch(column, 1)

        def _arrange_groups(self, card_width):
            for _card, grid, widgets in self._card_groups:
                columns = max(1, min(len(widgets), card_width // 214))
                self._arrange(grid, widgets, columns)

        def _arrange_strip(self, narrow, inner):
            self._clear(self._strip_grid)
            for column in range(5):
                self._strip_grid.setColumnStretch(column, 0)
            if narrow:
                key_width = max(cell.key_widget.layout().sizeHint().width() for cell in self._strip_cells) + 8
                value_width = max(60, inner - key_width - 10)
                for index, cell in enumerate(self._strip_cells):
                    cell.layout().setDirection(QtWidgets.QBoxLayout.Direction.LeftToRight)
                    cell.key_widget.setFixedWidth(key_width)
                    self.rewrap(cell, value_width)
                    self._strip_grid.addWidget(cell, index, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                self._strip_grid.setColumnStretch(0, 1)
                return
            columns = max(1, min(4, inner // 200))
            column_width = max(60, (inner - 18 * (columns - 1)) // columns)
            for index, cell in enumerate(self._strip_cells):
                cell.layout().setDirection(QtWidgets.QBoxLayout.Direction.TopToBottom)
                cell.key_widget.setMinimumWidth(0)
                cell.key_widget.setMaximumWidth(16777215)
                self.rewrap(cell, column_width)
                self._strip_grid.addWidget(cell, index // columns, index % columns, QtCore.Qt.AlignmentFlag.AlignTop)
            for column in range(columns):
                self._strip_grid.setColumnStretch(column, 1)

        def _arrange_links(self, narrow, inner):
            self._clear(self._links_grid)
            for column in range(4):
                self._links_grid.setColumnStretch(column, 0)
            buttons = [button for _kind, button in self._links]
            for button in buttons:
                button.setText(button.property("shortText" if narrow else "longText"))
            widest = max((b.sizeHint().width() for b in buttons), default=1)
            columns = max(1, min(len(buttons), inner // (widest + 18)))
            self._links_grid.setColumnStretch(0, 1)
            for index, button in enumerate(buttons):
                row, offset = divmod(index, columns)
                self._links_grid.addWidget(
                    button, row, offset + 1, QtCore.Qt.AlignmentFlag.AlignRight,
                )
            self._links_grid.setColumnStretch(0, 1)

    return HistoryDetailPanel


_DOT_GLYPHS = {
    glyph for _group, items in VERDICT_GROUPS for _o, glyph, _c, _b in items
} | {"hist-question"}


def build_history_detail_panel(
    window, QtCore, QtGui, QtWidgets, row, text, *, dark, on_link, icon_factory, parent=None,
):
    return _detail_class(QtCore, QtGui, QtWidgets)(
        window, row, text, dark=dark, on_link=on_link,
        icon_factory=icon_factory, parent=parent,
    )
