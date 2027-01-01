# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Console page construction for the desktop window.

Qt classes are supplied by the optional desktop factory so importing this
module never imports Qt into the headless application.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import lru_cache
from typing import Any

from core.gui.presentation.icons import icon as atlas_icon


@lru_cache(maxsize=None)
def _theme_filter_class(QtCore):
    class ConsoleThemeFilter(QtCore.QObject):
        """Re-run ``refresh`` whenever the window stylesheet is re-applied."""

        def __init__(self, parent, refresh):
            super().__init__(parent)
            self._refresh = refresh

        def eventFilter(self, watched, event):
            if event.type() == QtCore.QEvent.Type.StyleChange:
                self._refresh()
            return False

    return ConsoleThemeFilter


@lru_cache(maxsize=None)
def _status_chip_class(QtCore, QtGui, QtWidgets):
    class ConsoleStatusChip(QtWidgets.QLabel):
        """Wrapping label that prefers its one-line width, so short states
        stay a compact chip and long messages wrap only when the row is full."""

        def sizeHint(self):
            bold = QtGui.QFont(self.font())
            bold.setBold(True)  # the chip stylesheet sets font-weight: 600
            metrics = QtGui.QFontMetrics(bold)
            lines = self.text().splitlines() or [""]
            width = max(metrics.horizontalAdvance(line) for line in lines) + 32
            return QtCore.QSize(width, self.minimumSizeHint().height())

    return ConsoleStatusChip


@lru_cache(maxsize=None)
def _stderr_highlighter_class(QtGui):
    class ConsoleStderrHighlighter(QtGui.QSyntaxHighlighter):
        """Colour stderr lines on screen without touching the stored log."""

        def __init__(self, document, marker: str):
            super().__init__(document)
            self._marker = marker
            self._color = ""
            self._format = QtGui.QTextCharFormat()

        def set_color(self, color: str) -> None:
            if color != self._color:
                self._color = color
                self._format.setForeground(QtGui.QColor(color))
                self.rehighlight()

        def highlightBlock(self, block_text):
            if self._marker and block_text.startswith(self._marker):
                self.setFormat(0, len(block_text), self._format)

    return ConsoleStderrHighlighter


def _palette(dark: bool) -> dict[str, str]:
    """Atlante colours used by the page-local glyphs and styles."""
    if dark:
        return {
            "muted": "#9faec4", "line": "#34455b", "surface": "#182330",
            "neutral": "#223042", "on_accent": "#102034", "accent": "#7ab4ff",
            "chips": {
                "info": ("rgba(116,184,255,28)", "#74b8ff"),
                "success": ("rgba(105,211,145,28)", "#69d391"),
                "danger": ("rgba(255,135,151,28)", "#ff8797"),
            },
        }
    return {
        "muted": "#66769c", "line": "#d1def2", "surface": "#ffffff",
        "neutral": "#edf2fa", "on_accent": "#ffffff", "accent": "#175fe6",
        "chips": {
            "info": ("rgba(23,105,194,30)", "#1769c2"),
            "success": ("rgba(33,132,71,30)", "#218447"),
            "danger": ("rgba(189,52,71,30)", "#bd3447"),
        },
    }


def build_console_page(
    window: Any,
    *,
    QtCore: Any,
    QtGui: Any,
    QtWidgets: Any,
    text: Mapping[str, str],
    console_controller: Any,
    font_size: int,
    displayed_prefix: str,
    is_dark: Callable[[], bool],
    library_store_ready: bool,
    run_commands: Callable[[], Any],
    skeleton_factory: Callable[[Any], Any],
) -> Any:
    """Build the Console page and publish its widgets on ``window``."""
    tab = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(tab)
    layout.setContentsMargins(30, 26, 30, 24)
    header = QtWidgets.QHBoxLayout()
    header.setSpacing(8)
    title = QtWidgets.QLabel(text["commands_title"], tab)
    title.setObjectName("sectionTitle")
    header.addWidget(title)
    window.commands_help_button = QtWidgets.QToolButton(tab)
    window.commands_help_button.setObjectName("inlineHelp")
    window.commands_help_button.setProperty("atlasIcon", "help")
    window.commands_help_button.setProperty("atlasIconSize", 20)
    window.commands_help_button.setIcon(
        atlas_icon(QtCore, QtGui, "help", size=20)
    )
    window.commands_help_button.setIconSize(QtCore.QSize(20, 20))
    window.commands_help_button.setToolTip(text["commands_expert_notice"])
    window.commands_help_button.setAccessibleName("?")
    window.commands_help_button.setAccessibleDescription(
        text["commands_expert_notice"]
    )
    window.commands_help_button.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
    header.addWidget(window.commands_help_button)
    header.addStretch(1)
    window.commands_export_button = QtWidgets.QPushButton(
        text["commands_export"], tab
    )
    window.commands_export_button.setObjectName("commandsExportButton")
    window.commands_export_button.setProperty("atlasIcon", "download")
    window.commands_export_button.setProperty("atlasIconSize", 18)
    window.commands_export_button.setIcon(
        atlas_icon(QtCore, QtGui, "download", size=18)
    )
    window.commands_export_button.setIconSize(QtCore.QSize(18, 18))
    window.commands_export_button.setEnabled(False)
    window.commands_export_button.clicked.connect(console_controller.choose_export)
    header.addWidget(window.commands_export_button)
    layout.addLayout(header)

    output_frame = QtWidgets.QFrame(tab)
    output_frame.setObjectName("consoleOutputFrame")
    output_layout = QtWidgets.QVBoxLayout(output_frame)
    output_layout.setContentsMargins(0, 0, 0, 0)
    output_layout.setSpacing(0)
    console_tools = QtWidgets.QHBoxLayout()
    console_tools.setContentsMargins(12, 6, 12, 0)
    window.console_history_spinner = QtWidgets.QLabel("◐", tab)
    window.console_history_spinner.setObjectName("consoleHistorySpinner")
    window.console_history_spinner.setAccessibleName(
        text["commands_history_loading"]
    )
    window.console_history_spinner.hide()
    console_tools.addWidget(window.console_history_spinner)
    window.commands_history_button = QtWidgets.QPushButton(
        text["commands_load_earlier"], tab
    )
    window.commands_history_button.setObjectName("commandsHistoryButton")
    window.commands_history_button.clicked.connect(
        console_controller.load_older_page
    )
    window.commands_history_button.hide()
    console_tools.addWidget(window.commands_history_button)
    window.commands_gap_button = QtWidgets.QPushButton(
        text["commands_load_missing"], tab
    )
    window.commands_gap_button.setObjectName("commandsGapButton")
    window.commands_gap_button.clicked.connect(console_controller.load_gap_page)
    window.commands_gap_button.hide()
    console_tools.addWidget(window.commands_gap_button)
    console_tools.addStretch(1)
    output_layout.addLayout(console_tools)

    window.console_stack = QtWidgets.QStackedWidget(tab)
    window.commands_output = QtWidgets.QPlainTextEdit(tab)
    window.commands_output.setObjectName("commandsOutput")
    window.commands_output.setReadOnly(True)
    output_font = QtGui.QFontDatabase.systemFont(
        QtGui.QFontDatabase.SystemFont.FixedFont
    )
    output_font.setPixelSize(max(15, font_size + 2))
    window.commands_output.setFont(output_font)
    window.commands_output.setUndoRedoEnabled(False)
    window.commands_output.verticalScrollBar().valueChanged.connect(
        console_controller.on_scroll_changed
    )
    empty_state = QtWidgets.QWidget(window.commands_output.viewport())
    empty_state.setObjectName("consoleEmptyState")
    empty_state.setAttribute(
        QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
    )
    empty_layout = QtWidgets.QVBoxLayout(empty_state)
    empty_layout.setSpacing(6)
    empty_icon = QtWidgets.QLabel(empty_state)
    empty_title = QtWidgets.QLabel(text["commands_empty_title"], empty_state)
    empty_hint = QtWidgets.QLabel(text["commands_empty_hint"], empty_state)
    empty_title.setObjectName("consoleEmptyTitle")
    empty_hint.setObjectName("consoleEmptyHint")
    empty_hint.setWordWrap(True)
    for part in (empty_icon, empty_title, empty_hint):
        part.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(part)
    viewport_layout = QtWidgets.QVBoxLayout(window.commands_output.viewport())
    viewport_layout.setContentsMargins(20, 0, 20, 0)
    viewport_layout.addWidget(empty_state, 0, QtCore.Qt.AlignmentFlag.AlignCenter)

    def sync_empty_state():
        empty_state.setVisible(window.commands_output.document().isEmpty())

    window.commands_output.document().contentsChanged.connect(sync_empty_state)
    sync_empty_state()
    window.console_stack.addWidget(window.commands_output)
    window.console_stack.addWidget(skeleton_factory(tab, kind="console"))
    window.console_stack.setCurrentWidget(window.commands_output)
    output_layout.addWidget(window.console_stack, 1)
    layout.addWidget(output_frame, 1)

    window.commands_status_label = _status_chip_class(QtCore, QtGui, QtWidgets)("", tab)
    window.commands_status_label.setObjectName("commandsStatusChip")
    window.commands_status_label.setProperty("tone", "info")
    window.commands_status_label.setWordWrap(True)
    window.commands_status_label.hide()
    status_row = QtWidgets.QHBoxLayout()
    status_row.setContentsMargins(0, 6, 0, 0)
    status_row.addWidget(window.commands_status_label)
    status_row.addStretch(1)
    layout.addLayout(status_row)
    console_controller.bind_view(
        commands_output=window.commands_output,
        console_stack=window.console_stack,
        commands_status_label=window.commands_status_label,
        commands_history_button=window.commands_history_button,
        commands_gap_button=window.commands_gap_button,
        console_history_spinner=window.console_history_spinner,
        commands_export_button=window.commands_export_button,
    )

    window._commands_displayed_prefix = displayed_prefix
    input_frame = QtWidgets.QFrame(tab)
    input_frame.setObjectName("consoleInputFrame")
    prefix_tag = QtWidgets.QLabel(displayed_prefix, input_frame)
    prefix_tag.setObjectName("consolePrefixTag")
    prefix_tag.setFont(
        QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
    )
    prefix_tag.setAccessibleName(displayed_prefix)
    window.commands_input = QtWidgets.QLineEdit(input_frame)
    window.commands_input.setObjectName("commandsInput")
    window.commands_input.setPlaceholderText(text["commands_placeholder"])
    input_layout = QtWidgets.QHBoxLayout(input_frame)
    input_layout.setContentsMargins(6, 0, 4, 0)
    input_layout.setSpacing(8)
    input_layout.addWidget(prefix_tag)
    input_layout.addWidget(window.commands_input, 1)
    window.commands_run_button = QtWidgets.QPushButton(text["commands_run"], tab)
    window.commands_run_button.setObjectName("primaryButton")
    window.commands_run_button.setIconSize(QtCore.QSize(16, 16))
    window.commands_run_button.setEnabled(library_store_ready)
    commands_tip = "" if library_store_ready else text["library_legacy_blocked"]
    window.commands_run_button.setToolTip(commands_tip)
    window.commands_run_button.setAccessibleDescription(commands_tip)
    window.commands_run_button.clicked.connect(run_commands)
    window.commands_input.returnPressed.connect(window.commands_run_button.click)
    prompt = QtWidgets.QHBoxLayout()
    prompt.addWidget(input_frame, 1)
    prompt.addWidget(window.commands_run_button)
    layout.addLayout(prompt)

    stderr_highlighter = _stderr_highlighter_class(QtGui)(
        window.commands_output.document(),
        text["commands_stderr_prefix"].split("{", 1)[0].strip(),
    )

    def refresh_theme():
        colors = _palette(is_dark())
        stderr_highlighter.set_color(colors["chips"]["danger"][1])
        empty_icon.setPixmap(
            atlas_icon(QtCore, QtGui, "console", colors["muted"], 28).pixmap(28, 28)
        )
        window.commands_run_button.setIcon(
            atlas_icon(QtCore, QtGui, "play", colors["on_accent"], 16)
        )
        sheet = (
            f"QLabel#consoleEmptyTitle {{ color: {colors['muted']}; font-weight: 600; }}"
            f"QLabel#consoleEmptyHint {{ color: {colors['muted']}; }}"
            f"QFrame#consoleInputFrame {{ background: {colors['surface']};"
            f" border: 1px solid {colors['line']}; border-radius: 6px; }}"
            f"QFrame#consoleOutputFrame {{ background: {colors['surface']};"
            f" border: 1px solid {colors['line']}; border-radius: 8px; }}"
            "QFrame#consoleOutputFrame QPlainTextEdit { border: 0; background: transparent; }"
            "QPushButton#commandsHistoryButton, QPushButton#commandsGapButton {"
            f" background: transparent; border: 0; color: {colors['accent']};"
            " font-weight: 400; padding: 2px 4px; min-height: 0; }"
            "QPushButton#commandsHistoryButton:hover, QPushButton#commandsGapButton:hover {"
            " background: transparent; text-decoration: underline; }"
            "QPushButton#commandsHistoryButton:disabled, QPushButton#commandsGapButton:disabled {"
            f" background: transparent; color: {colors['muted']}; }}"
            "QFrame#consoleInputFrame QLineEdit { border: 0; background: transparent; }"
            + "".join(
                f"QLabel#commandsStatusChip[tone=\"{tone}\"] {{ background: {back};"
                f" color: {fore}; }}"
                for tone, (back, fore) in colors["chips"].items()
            )
            + "QLabel#commandsStatusChip { border: 0; border-radius: 11px;"
            " padding: 3px 10px; font-weight: 600; }"
            f"QLabel#consolePrefixTag {{ background: {colors['neutral']};"
            f" color: {colors['muted']}; border: 0; border-radius: 4px;"
            " padding: 0 8px; }"
        )
        # Re-assigning an identical sheet would re-trigger the StyleChange
        # event this refresh listens to.
        if tab.styleSheet() != sheet:
            tab.setStyleSheet(sheet)

    refresh_theme()
    tab.installEventFilter(_theme_filter_class(QtCore)(tab, refresh_theme))
    return tab
