"""Two-column setting rows, section cards and chips for the Settings page.

A section card owns one grid: the label block (label and a ``?`` help marker) sits in the left column and the control in the right one.  Rows are
separated by hairlines.  In a narrow window the control moves under the label.
Qt is passed in, so this module imports without PySide6.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

NARROW_MAX_WIDTH = 780
CONTROL_COLUMN_MIN = 340
LABEL_COLUMN_MIN = 260
CONTROL_HEIGHT = 36
_CHIP_INK = {"neutral": "#7b8aa6", "success": "#1f9d6a", "danger": "#d4493c"}


@dataclass(frozen=True)
class SettingRow:
    """The grid cells of one setting; ``base`` is its first grid row."""

    base: int
    label_block: object
    control: object
    divider: object | None
    align_left: bool


def theme_ink(dark: bool) -> str:
    return "#afbfdb" if dark else "#455374"


def make_icon_button(QtCore, QtGui, QtWidgets, parent, key, size, dark, *, name):
    """A flat button whose glyph the theme refresh recolours through ``atlasIcon``."""
    from ..presentation.icons import icon
    button = QtWidgets.QToolButton(parent)
    button.setObjectName(name)
    button.setProperty("atlasIcon", key)
    button.setProperty("atlasIconSize", size)
    button.setIcon(icon(QtCore, QtGui, key, theme_ink(dark), size))
    button.setIconSize(QtCore.QSize(size, size))
    return button


def make_chip(QtCore, QtWidgets, parent):
    chip = QtWidgets.QFrame(parent)
    chip.setObjectName("settingChip")
    layout = QtWidgets.QHBoxLayout(chip)
    layout.setContentsMargins(8, 2, 10, 2)
    layout.setSpacing(5)
    glyph = QtWidgets.QLabel(chip)
    glyph.setObjectName("settingChipGlyph")
    glyph.setFixedSize(14, 14)
    label = QtWidgets.QLabel(chip)
    label.setObjectName("settingChipText")
    layout.addWidget(glyph)
    layout.addWidget(label)
    chip._glyph = glyph
    chip._label = label
    chip.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Fixed,
    )
    return chip


def set_chip(QtCore, QtGui, chip, text, *, kind="neutral", icon_key=None):
    from ..presentation.icons import icon
    chip._label.setText(text)
    if chip.property("chipKind") != kind:
        chip.setProperty("chipKind", kind)
        chip.style().unpolish(chip)
        chip.style().polish(chip)
    chip._glyph.setVisible(bool(icon_key))
    if icon_key:
        chip._glyph.setPixmap(
            icon(QtCore, QtGui, icon_key, _CHIP_INK[kind], 14).pixmap(14, 14)
        )


def new_section(QtWidgets, parent):
    card = QtWidgets.QFrame(parent)
    card.setObjectName("settingsSection")
    card.setProperty("settingsGrid", True)
    grid = QtWidgets.QGridLayout(card)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(24)
    grid.setVerticalSpacing(0)
    grid.setColumnStretch(0, 2)
    grid.setColumnStretch(1, 3)
    grid.setColumnMinimumWidth(0, LABEL_COLUMN_MIN)
    grid.setColumnMinimumWidth(1, CONTROL_COLUMN_MIN)
    card._setting_rows = []
    card._grid_cursor = 0
    card._setting_compact = False
    return card


def add_heading(card, widget):
    card.layout().addWidget(widget, card._grid_cursor, 0, 1, 2)
    card._grid_cursor += 1


def _label_block(
    QtCore, QtWidgets, parent, *, name, label_text, help_text, help_accessible,
):
    block = QtWidgets.QWidget(parent)
    block.setObjectName("settingLabelBlock")
    layout = QtWidgets.QHBoxLayout(block)
    layout.setContentsMargins(0, 12, 0, 12)
    layout.setSpacing(8)
    label = QtWidgets.QLabel(label_text, block)
    label.setObjectName("settingLabel")
    label.setProperty("settingName", name)
    label.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum,
    )
    block._label = label
    layout.addWidget(label)
    if help_text:
        tip = f"<qt>{escape(help_text)}</qt>"
        label.setToolTip(tip)
        marker = QtWidgets.QLabel("?", block)
        marker.setObjectName("settingHelpIcon")
        marker.setProperty("settingName", name)
        marker.setProperty("atlasIcon", "help")
        marker.setFixedSize(16, 16)
        marker.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        marker.setToolTip(tip)
        marker.setAccessibleName(help_accessible)
        marker.setAccessibleDescription(help_text)
        layout.addWidget(marker, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
    layout.addStretch(1)
    return block


def equalise_controls(QtWidgets, control) -> None:
    """Give every input and button of a row the same height."""
    kinds = (
        QtWidgets.QComboBox, QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox,
        QtWidgets.QPushButton, QtWidgets.QToolButton,
    )
    for widget in (control, *control.findChildren(QtWidgets.QWidget)):
        if not isinstance(widget, kinds) or isinstance(
            widget.parentWidget(), (QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox),
        ):
            continue
        widget.setFixedHeight(CONTROL_HEIGHT)


def add_row(
    QtCore, QtGui, QtWidgets, card, *, name, label_text, help_text, control,
    dark=False, help_accessible="", align_left=False,
):
    """Append one setting row; ``control`` is reparented into the row holder."""
    base = card._grid_cursor
    card._grid_cursor += 3
    divider = None
    if card._setting_rows:
        divider = QtWidgets.QFrame(card)
        divider.setObjectName("settingsHairline")
        divider.setFixedHeight(1)
        card.layout().addWidget(divider, base, 0, 1, 2)
    block = _label_block(
        QtCore, QtWidgets, card, name=name, label_text=label_text,
        help_text=help_text,
        help_accessible=help_accessible or label_text,
    )
    holder = QtWidgets.QWidget(card)
    holder.setObjectName("settingControl")
    holder_layout = QtWidgets.QVBoxLayout(holder)
    holder_layout.setContentsMargins(0, 10, 0, 10)
    holder_layout.addWidget(control)
    equalise_controls(QtWidgets, control)
    row = SettingRow(base, block, holder, divider, align_left)
    block._setting_row = row
    holder._setting_row = row
    card._setting_rows.append(row)
    _place(QtCore, card, row, card._setting_compact)
    return row


def _place(QtCore, card, row, compact):
    grid = card.layout()
    grid.removeWidget(row.label_block)
    grid.removeWidget(row.control)
    middle = row.base + 1
    centre = QtCore.Qt.AlignmentFlag.AlignVCenter
    label = getattr(row.label_block, "_label", None)
    if label is not None:
        # One line while the label column is wide; wrapping only when stacked.
        label.setWordWrap(compact)
    if compact:
        grid.addWidget(row.label_block, middle, 0, 1, 2, centre)
        grid.addWidget(row.control, middle + 1, 0, 1, 2, centre)
        return
    grid.addWidget(row.label_block, middle, 0, 1, 1, centre)
    control_alignment = (
        centre | QtCore.Qt.AlignmentFlag.AlignLeft if row.align_left else centre
    )
    grid.addWidget(row.control, middle, 1, 1, 1, control_alignment)


def reflow(QtCore, card, compact):
    """Move every row of ``card`` between the wide and the narrow arrangement."""
    if getattr(card, "_setting_compact", None) is compact:
        return
    card._setting_compact = compact
    card.layout().setColumnMinimumWidth(0, 0 if compact else LABEL_COLUMN_MIN)
    card.layout().setColumnMinimumWidth(1, 0 if compact else CONTROL_COLUMN_MIN)
    for row in card._setting_rows:
        _place(QtCore, card, row, compact)
    card.layout().invalidate()


def set_row_visible(row, visible):
    for widget in (row.label_block, row.control, row.divider):
        if widget is not None:
            widget.setVisible(visible)


def set_row_highlight(row, active):
    for widget in (row.label_block, row.control):
        widget.setProperty("searchHighlight", bool(active))
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def row_of(widget):
    """The ``SettingRow`` that contains ``widget``, if any."""
    while widget is not None:
        row = getattr(widget, "_setting_row", None)
        if row is not None:
            return row
        widget = widget.parentWidget()
    return None


def add_aside(QtCore, QtWidgets, card, widget):
    """Append ``widget`` in the control column of its own, label-less row."""
    placeholder = QtWidgets.QWidget(card)
    placeholder.setFixedHeight(0)
    holder = QtWidgets.QWidget(card)
    holder_layout = QtWidgets.QVBoxLayout(holder)
    holder_layout.setContentsMargins(0, 0, 0, 10)
    holder_layout.addWidget(widget)
    equalise_controls(QtWidgets, widget)
    base = card._grid_cursor
    card._grid_cursor += 3
    row = SettingRow(base, placeholder, holder, None, False)
    holder._setting_row = row
    card._setting_rows.append(row)
    _place(QtCore, card, row, card._setting_compact)
    return row


class CardForm:
    """Lets code written for ``QFormLayout.addRow("", widget)`` fill a card."""

    def __init__(self, QtCore, QtWidgets, card):
        self._QtCore = QtCore
        self._QtWidgets = QtWidgets
        self._card = card

    def addRow(self, _label, widget):
        add_aside(self._QtCore, self._QtWidgets, self._card, widget)
