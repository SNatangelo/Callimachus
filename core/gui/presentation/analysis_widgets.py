# core/gui/presentation/analysis_widgets.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Small widgets shared by the Atlante start page and its options drawer."""
from __future__ import annotations


def section_glyph(parent, QtCore, QtWidgets, glyph, icon_key, size=18):
    """A mouse-transparent glyph the theme refresh recolours."""
    mark = QtWidgets.QToolButton(parent)
    mark.setObjectName("sectionGlyph")
    mark.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
    mark.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    glyph(mark, icon_key, size)
    return mark


def section_heading_row(parent, QtCore, QtWidgets, glyph, icon_key, title, *, object_name,
                        icon_size=18):
    """Icon + title row; the icon is a mouse-transparent, theme-refreshed glyph."""
    row = QtWidgets.QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    mark = section_glyph(parent, QtCore, QtWidgets, glyph, icon_key, icon_size)
    label = QtWidgets.QLabel(title, parent)
    label.setObjectName(object_name)
    row.addWidget(mark)
    row.addWidget(label)
    return row, label


def help_button(parent, QtWidgets, glyph, tooltip):
    """The '?' affordance; the tooltip carries the explanation."""
    button = QtWidgets.QToolButton(parent)
    button.setObjectName("inlineHelp")
    glyph(button, "help", 18)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    return button


def make_toggle(parent, QtWidgets, accessible_name):
    """A switch-styled checkbox: the stylesheet draws the track and knob."""
    toggle = QtWidgets.QCheckBox(parent)
    toggle.setProperty("atlasToggle", True)
    toggle.setAccessibleName(accessible_name)
    return toggle
