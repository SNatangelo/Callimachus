"""Settings page chrome: the category tabs and the unsaved-changes bar.

Qt is passed in, so this module imports without PySide6.
"""

from __future__ import annotations

from ..presentation.icons import icon
from .rows import theme_ink


class SettingsTabs:
    """A row of icon tabs; the active tab is underlined in the accent colour."""

    def __init__(self, bar, buttons, labels, on_select):
        self.bar = bar
        self._buttons = buttons
        self._labels = labels
        self._on_select = on_select
        self._current = next(iter(buttons), "")
        for key, button in buttons.items():
            button.clicked.connect(lambda _checked=False, k=key: self.select(k))
        if self._current:
            buttons[self._current].setChecked(True)

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(self._buttons)

    def current_key(self) -> str:
        return self._current

    def select(self, key: str) -> None:
        button = self._buttons.get(key)
        if button is None:
            return
        button.setChecked(True)
        if key == self._current:
            return
        self._current = key
        self._on_select(key)

    def set_compact(self, compact: bool) -> None:
        """Icon-only tabs keep their label as tooltip and accessible name."""
        for key, button in self._buttons.items():
            label = self._labels[key]
            button.setText("" if compact else label)
            button.setToolTip(label if compact else "")
            button.setAccessibleName(label)
            button.setProperty("compactTab", compact)
            button.style().unpolish(button)
            button.style().polish(button)


def build_tabs(QtCore, QtGui, QtWidgets, parent, *, categories, labels, icons, dark,
               on_select):
    bar = QtWidgets.QFrame(parent)
    bar.setObjectName("settingsTabBar")
    layout = QtWidgets.QHBoxLayout(bar)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    group = QtWidgets.QButtonGroup(bar)
    group.setExclusive(True)
    buttons = {}
    for category in categories:
        button = QtWidgets.QPushButton(labels[category], bar)
        button.setObjectName("settingsTab")
        button.setCheckable(True)
        button.setFlat(True)
        button.setProperty("settingsCategory", category)
        button.setProperty("atlasIcon", icons[category])
        button.setProperty("atlasIconSize", 18)
        button.setIcon(icon(QtCore, QtGui, icons[category], theme_ink(dark), 18))
        button.setIconSize(QtCore.QSize(18, 18))
        button.setAccessibleName(labels[category])
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        group.addButton(button)
        layout.addWidget(button)
        buttons[category] = button
    layout.addStretch(1)
    tabs = SettingsTabs(bar, buttons, dict(labels), on_select)
    tabs._group = group
    return tabs


def build_save_bar(QtCore, QtWidgets, parent, text, *, on_discard, on_save):
    """The accent-tinted bar shown only while settings have unsaved changes."""
    bar = QtWidgets.QFrame(parent)
    bar.setObjectName("settingsSaveBar")
    layout = QtWidgets.QHBoxLayout(bar)
    layout.setContentsMargins(16, 10, 16, 10)
    layout.setSpacing(10)
    message = QtWidgets.QLabel("", bar)
    message.setObjectName("settingsUnsavedLabel")
    message.setWordWrap(True)
    discard = QtWidgets.QPushButton(text["settings_discard"], bar)
    discard.setObjectName("settingsDiscardButton")
    discard.clicked.connect(on_discard)
    save = QtWidgets.QPushButton(text["settings_save"], bar)
    save.setObjectName("primaryButton")
    save.clicked.connect(on_save)
    for button in (discard, save):
        button.setAccessibleName(button.text())
    layout.addWidget(message, 1)
    layout.addWidget(discard)
    layout.addWidget(save)
    bar.setVisible(False)
    return bar, message, discard, save


def unsaved_message(text, count: int) -> str:
    if count == 1:
        return text["settings_unsaved_one"]
    return text["settings_unsaved_many"].format(count=count)
