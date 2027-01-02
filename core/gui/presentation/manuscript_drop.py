# core/gui/presentation/manuscript_drop.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Home manuscript drop card: empty/loaded state, load notice and pulse."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

GLYPH_SIZE = 58
NOTICE_MS = 2500
PULSE_MS = 1000


@dataclass(frozen=True)
class ManuscriptCard:
    drop: object
    glyph: object
    badge: object
    caption: object
    formats: object
    meta: object
    choose: object
    remove: object
    notice: object
    notice_timer: object
    pulse_timer: object


def manuscript_kind(path: str) -> str:
    """Upper-case format label from the actual file extension ("" if none)."""
    return Path(path).suffix.lstrip(".").upper() if path else ""


def format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 ** 2:
        return f"{round(size / 1024)} KB"
    if size < 1024 ** 3:
        return f"{size / 1024 ** 2:.1f} MB"
    return f"{size / 1024 ** 3:.1f} GB"


def manuscript_meta(path: str, text) -> str:
    """"<FORMAT> · <size> · ready"; parts that cannot be determined are omitted."""
    parts = []
    kind = manuscript_kind(path)
    if kind:
        parts.append(kind)
    try:
        parts.append(format_size(Path(path).stat().st_size))
    except (OSError, ValueError):
        pass
    parts.append(text.get("atlas_drop_ready", "ready for analysis"))
    return " · ".join(parts)


def install_manuscript_card(
    window, drop, drop_layout, glyph, caption, formats, choose, heading_row,
    page, QtCore, QtWidgets, text,
):
    """Add the loaded-state widgets around the existing drop-card controls."""
    center = QtCore.Qt.AlignmentFlag.AlignHCenter
    glyph.setFixedSize(GLYPH_SIZE + 22, GLYPH_SIZE + 8)
    drop_layout.setAlignment(glyph, center)
    badge = QtWidgets.QLabel(glyph)
    badge.setObjectName("dropFormatBadge")
    badge.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    badge.hide()
    meta = QtWidgets.QLabel(drop)
    meta.setObjectName("dropMeta")
    meta.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    meta.setWordWrap(True)
    meta.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    meta.hide()
    drop_layout.addWidget(meta)
    remove = QtWidgets.QPushButton(text["atlas_remove_file"], drop)
    remove.setObjectName("removeManuscriptButton")
    remove.setAccessibleName(text["atlas_remove_file"])
    remove.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    remove.clicked.connect(lambda: remove_manuscript(window))
    remove.hide()
    actions = QtWidgets.QHBoxLayout()
    actions.setContentsMargins(0, 0, 0, 0)
    actions.setSpacing(14)
    actions.addStretch(1)
    actions.addWidget(choose)
    actions.addWidget(remove)
    actions.addStretch(1)
    drop_layout.addLayout(actions)
    notice = QtWidgets.QLabel(page)
    notice.setObjectName("manuscriptLoadedNotice")
    notice.setMinimumWidth(1)
    policy = notice.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    notice.setSizePolicy(policy)
    notice.hide()
    heading_row.addWidget(notice)
    notice_timer = QtCore.QTimer(notice)
    notice_timer.setSingleShot(True)
    notice_timer.setInterval(NOTICE_MS)
    notice_timer.timeout.connect(notice.hide)
    pulse_timer = QtCore.QTimer(drop)
    pulse_timer.setSingleShot(True)
    pulse_timer.setInterval(PULSE_MS)
    pulse_timer.timeout.connect(lambda: _set_flag(drop, "pulse", False))
    window._atlas_manuscript_card = ManuscriptCard(
        drop, glyph, badge, caption, formats, meta, choose, remove,
        notice, notice_timer, pulse_timer,
    )


def remove_manuscript(window):
    """Clear the chosen manuscript; never while a run is shown or running."""
    if window._run_dir or window._process is not None:
        return
    window._set_paper("")


def announce_manuscript(window, path: str, text):
    """Pulse the card and show a transient notice for a newly chosen file."""
    card = getattr(window, "_atlas_manuscript_card", None)
    if card is None:
        return
    if not path:
        card.notice_timer.stop()
        card.notice.hide()
        card.pulse_timer.stop()
        _set_flag(card.drop, "pulse", False)
        return
    message = text["atlas_manuscript_loaded"].format(name=Path(path).name)
    card.notice.setText(message)
    card.notice.setToolTip(message)
    card.notice.show()
    card.notice_timer.start()
    _set_flag(card.drop, "pulse", True)
    card.pulse_timer.start()


def sync_manuscript_card(window, text, *, refresh_glyph=False):
    """Show the empty or loaded drop card and the matching Start emphasis."""
    card = getattr(window, "_atlas_manuscript_card", None)
    if card is None:
        return
    from PySide6 import QtCore, QtGui
    from .icons import icon
    paper = str(getattr(window, "_paper_path", "") or "")
    loaded = bool(paper)
    changed = card.drop.property("manuscriptPath") != paper
    if changed:
        card.drop.setProperty("manuscriptPath", paper)
        card.caption.setText(
            Path(paper).name if loaded
            else text.get("atlas_drop_title", "Drop your manuscript here")
        )
        kind = manuscript_kind(paper)
        card.badge.setText(kind)
        card.badge.adjustSize()
        card.badge.move(2, card.glyph.height() - card.badge.height() - 2)
        card.badge.raise_()
        card.badge.setVisible(bool(kind))
        card.meta.setText(manuscript_meta(paper, text) if loaded else "")
        card.meta.setVisible(loaded)
        card.formats.setVisible(not loaded)
        label = text["atlas_replace_file" if loaded else "atlas_choose_file"]
        card.choose.setText(label)
        card.choose.setAccessibleName(label)
        card.remove.setVisible(loaded)
        for widget in (card.drop, card.caption):
            _set_flag(widget, "loaded", loaded)
    if changed or refresh_glyph:
        card.glyph.setPixmap(drop_glyph(QtCore, QtGui, loaded, window._dark))
    start = window.start_button
    if start.property("primary") is not loaded:
        _set_flag(start, "primary", loaded)
    if window._process is None:
        accent = "#7ab4ff" if window._dark else "#175fe6"
        on_accent = "#102034" if window._dark else "#ffffff"
        start.setIcon(icon(QtCore, QtGui, "play", on_accent if loaded else accent, 24))
    reflow_startup = getattr(window, "_atlas_reflow_startup", None)
    if changed and reflow_startup is not None:
        reflow_startup()


def drop_glyph(QtCore, QtGui, loaded, dark, size=GLYPH_SIZE):
    """Document glyph; the loaded state adds a success check in the corner."""
    from .icons import icon
    if not loaded:
        return icon(QtCore, QtGui, "file", "#afbfdb" if dark else "#455374", size).pixmap(size, size)
    base = icon(QtCore, QtGui, "file-text", "#7ab4ff" if dark else "#175fe6", size).pixmap(size, size)
    canvas = QtGui.QPixmap(base.size())
    canvas.setDevicePixelRatio(base.devicePixelRatio())
    canvas.fill(QtCore.Qt.GlobalColor.transparent)
    mark = round(size * 0.4)
    inner = round(mark * 0.62)
    painter = QtGui.QPainter(canvas)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.drawPixmap(0, 0, base)
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QColor("#5cc08a" if dark else "#218447"))
    painter.drawEllipse(QtCore.QRectF(size - mark, 0, mark, mark))
    tick = icon(QtCore, QtGui, "tick", "#ffffff", inner).pixmap(inner, inner)
    offset = (mark - inner) // 2
    painter.drawPixmap(size - mark + offset, offset, tick)
    painter.end()
    return canvas


def _set_flag(widget, name, value):
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
