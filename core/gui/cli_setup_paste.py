# core/gui/cli_setup_paste.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Paste button inside the sign-in code field: its shape, look and place."""
from __future__ import annotations

from .presentation.icons import icon

FIELD_RADIUS = 7
FIELD_BORDER = 1
INSET = 3
# The button keeps this distance from the field's outer edge (top, right and
# bottom). Its corners are concentric with the field's only with this radius.
GAP = FIELD_BORDER + INSET
BUTTON_RADIUS = FIELD_RADIUS - GAP


def build_paste_button(QtCore, QtWidgets, field, label, hint, on_click):
    """A child of the field, so it is shown, hidden and disabled with it."""
    button = QtWidgets.QPushButton(label, field)
    button.setObjectName("cliSetupPasteCode")
    button.setAccessibleName(hint)
    button.setToolTip(hint)
    button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
    button.clicked.connect(lambda _checked=False: on_click())
    policy = QtWidgets.QSizePolicy.Policy
    button.setSizePolicy(policy.Fixed, policy.Ignored)
    row = QtWidgets.QHBoxLayout(field)
    row.setContentsMargins(0, GAP, GAP, GAP)
    row.addStretch(1)
    row.addWidget(button)
    return button


def paste_stylesheet(*, dark, surface, ink, muted, border, inset, primary) -> str:
    tint, hover, pressed = (
        ("#24395c", "#2d4872", "#375788") if dark else
        ("#e3edff", "#d2e1ff", "#bfd3fd")
    )
    field = "#cliSetupDialog QLineEdit#cliSetupCodeInput"
    button = "#cliSetupDialog QPushButton#cliSetupPasteCode"
    return f"""
        {field} {{
            color: {ink}; background: {surface}; border: {FIELD_BORDER}px solid {border};
            border-radius: {FIELD_RADIUS}px; padding: 8px 0 8px 10px;
        }}
        {field}:focus {{ border: {FIELD_BORDER}px solid {primary}; }}
        {button} {{
            color: {primary}; background: {tint}; border: none;
            border-radius: {BUTTON_RADIUS}px; padding: 0 8px; margin: 0;
            min-width: 0; min-height: 0; font-weight: 600;
        }}
        {button}:hover {{ background: {hover}; border: none; }}
        {button}:focus {{
            background: {hover}; border: none; padding: 0 8px;
            text-decoration: underline;
        }}
        {button}:pressed {{ background: {pressed}; border: none; }}
        {button}:disabled {{ color: {muted}; background: {inset}; border: none; }}
    """


def fit_paste_button(QtCore, QtGui, field, button, *, color, font_size) -> None:
    """Draw the icon and reserve the button's width, so text never runs under it."""
    button.setIcon(icon(QtCore, QtGui, "clipboard", color))
    button.setIconSize(QtCore.QSize(font_size + 2, font_size + 2))
    button.ensurePolished()
    field.setTextMargins(0, 0, button.sizeHint().width() + 2 * GAP, 0)
