# core/gui/presentation/collection_icons.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Icon construction and refresh for the Library and History pages."""
from __future__ import annotations


def _set_icons(window, QtCore, QtGui) -> None:
    refresh_selection_box(window, QtCore, QtGui)
    export_button = getattr(window, "_atlas_library_selection_export", None)
    if export_button is not None:
        export_button.setIcon(_atlas_icon(QtCore, QtGui, "download", window,
                                          color="#b6c4d8" if getattr(window, "_dark", False) else "#2f3b57"))
    color = "#7ab4ff" if getattr(window, "_dark", False) else "#175fe6"
    empty_color = "#a4bad7" if getattr(window, "_dark", False) else "#61728b"
    for name, key in (("_atlas_history_empty_icon", "history"),
                      ("_atlas_library_empty_icon", "library")):
        label = getattr(window, name, None)
        if label is not None:
            label.setPixmap(_atlas_icon(QtCore, QtGui, key, window, color=empty_color).pixmap(
                QtCore.QSize(96, 96), window.devicePixelRatioF(),
            ))
    if hasattr(window, "_atlas_history_spinner"):
        window._atlas_history_spinner.setPixmap(_atlas_icon(QtCore, QtGui, "loading", window, color=color).pixmap(22, 22))
    for button, key in getattr(window, "_atlas_collection_icon_keys", ()):
        if button.property("primaryAction") or button is window.history_delete_run_button:
            button.setIcon(_history_primary_icon(QtCore, QtGui, key, window))
        elif button is window.cache_delete_button:
            button.setIcon(_history_primary_icon(QtCore, QtGui, key, window, color="#ff9e99" if window._dark else "#cf3030"))
        else:
            button.setIcon(_atlas_icon(QtCore, QtGui, key, window, color=color))
    action = getattr(window, "_atlas_library_search_action", None)
    if action is not None:
        action.setIcon(_atlas_icon(QtCore, QtGui, "search", window, color=color))
    more = getattr(window, "_atlas_library_more_button", None)
    if more is not None:
        more.setIcon(_atlas_icon(QtCore, QtGui, "dots", window, color=color))
        menu = window._atlas_library_menu
        for action, key in zip(menu.actions(), ("review-check", "library-import", "library-export", "download", "folder", None, "database-x")):
            if key and not action.isSeparator():
                action.setIcon(_atlas_icon(QtCore, QtGui, key, window,
                                           color=("#ff9e99" if window._dark else "#cf3030") if key == "database-x" else color))
    banner_icon = getattr(window, "_atlas_library_pending_icon", None)
    if banner_icon is not None:
        banner_icon.setPixmap(_atlas_icon(QtCore, QtGui, "review-check", window, color=color).pixmap(
            QtCore.QSize(18, 18), window.devicePixelRatioF()))
    table = getattr(window, "cache_table", None)
    if table is not None:
        row_color = "#9faec4" if getattr(window, "_dark", False) else "#2f3b57"
        for table_row in range(table.rowCount()):
            holder = table.cellWidget(table_row, 4)
            button = holder.findChild(QtCore.QObject, "libraryRowMore") if holder is not None else None
            if button is not None:
                button.setIcon(_atlas_icon(QtCore, QtGui, "dots", window, color=row_color))


def _atlas_icon(QtCore, QtGui, key: str, window, *, color: str | None = None):
    from .icons import icon

    if color is None:
        color = "#7ab4ff" if getattr(window, "_dark", False) else "#175fe6"
    return icon(QtCore, QtGui, key, color=color, size=18)


def _history_primary_icon(QtCore, QtGui, key: str, window, *, color="#ffffff"):
    """Keep action glyphs legible, with a neutral disabled state."""
    size = QtCore.QSize(18, 18)
    dpr = window.devicePixelRatioF()
    normal = _atlas_icon(QtCore, QtGui, key, window, color=color)
    disabled = _atlas_icon(QtCore, QtGui, key, window, color="#8795a8")
    result = QtGui.QIcon()
    for mode in (
        QtGui.QIcon.Mode.Normal,
        QtGui.QIcon.Mode.Active,
        QtGui.QIcon.Mode.Selected,
    ):
        result.addPixmap(
            normal.pixmap(size, dpr), mode, QtGui.QIcon.State.Off
        )
    result.addPixmap(
        disabled.pixmap(size, dpr),
        QtGui.QIcon.Mode.Disabled,
        QtGui.QIcon.State.Off,
    )
    return result


def refresh_selection_box(window, QtCore, QtGui, *, full: bool | None = None) -> None:
    """Accent-filled box with a minus (partial) or a tick (all) for the selection bar."""
    label = getattr(window, "_atlas_library_selected_box", None)
    if label is None:
        return
    if full is not None:
        window._atlas_library_selection_full = bool(full)
    dark = bool(getattr(window, "_dark", False))
    accent = "#7ab4ff" if dark else "#175fe6"
    dpr = window.devicePixelRatioF()
    pixmap = QtGui.QPixmap(int(16 * dpr), int(16 * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QColor(accent))
    painter.drawRoundedRect(QtCore.QRectF(0.5, 0.5, 15, 15), 4, 4)
    glyph = "check" if getattr(window, "_atlas_library_selection_full", False) else "minus"
    _atlas_icon(QtCore, QtGui, glyph, window, color="#102034" if dark else "#ffffff").paint(
        painter, QtCore.QRect(2, 2, 12, 12))
    painter.end()
    label.setPixmap(pixmap)
