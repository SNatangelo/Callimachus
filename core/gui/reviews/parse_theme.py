# core/gui/reviews/parse_theme.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Light and dark stylesheet application."""
from __future__ import annotations

from ..presentation.desktop_layout import stylesheet as atlante_stylesheet


def make_theme_controller(QtCore, QtGui, labels):
    """Return the theme section controller class bound to one dialog's inputs."""

    class ThemeController:
        """Light and dark stylesheet application.

        State stays on the window.
        """

        def __init__(self, window):
            self.window = window

        def set_dark_theme(self, dark: bool):
            """Apply the desktop's current light or dark surface colors."""
            window = self.window
            background, foreground, surface, border, accent, hover, pressed, muted, guidance, success, error = (
                ("#1b1f24", "#edf3ff", "#101722", "#45546a", "#3979c7",
                 "#4c91e4", "#285c9b", "#273140", "#20354d", "#59c896", "#ff908c")
                if dark else
                ("#f8fbfe", "#11183c", "#ffffff", "#d1def2", "#2457a6",
                 "#316dc1", "#184485", "#e8edf5", "#e9f2ff", "#16744b", "#b4232f")
            )
            window._dark = dark
            tab_accent = "#7ab4ff" if dark else "#175fe6"
            window._tab_accent = tab_accent
            if hasattr(window, "progress_strip"):
                window.progress_strip.set_dark(dark)
            window.setStyleSheet(
                f"QDialog {{ background: {background}; color: {foreground}; }}"
                f"QWidget {{ color: {foreground}; }}"
                f"QWidget#parseReviewWorkspace {{ background: {background}; }}"
                f"QScrollArea#parseReviewOverviewScroll, QWidget#parseReviewOverview {{ background: {background}; }}"
                f"QScrollArea#parseReviewDetailScroll, QWidget#parseReviewDetail {{ background: {background}; }}"
                f"QScrollArea#parseReviewDetailScroll > QWidget > QWidget {{ background: {background}; }}"
                f"QPlainTextEdit, QLineEdit {{ background: {surface}; "
                f"border: 1px solid {border}; border-radius: 4px; }}"
                "QTabBar#parseReviewTaskTabs { background: transparent; border: none; }"
                f"QTabBar#parseReviewTaskTabs::tab {{ background: transparent; "
                f"border: 0; border-radius: 0; border-bottom: 2px solid transparent; "
                f"padding: 8px 12px; min-width: 80px; }}"
                f"QTabBar#parseReviewTaskTabs::tab:hover {{ background: transparent; "
                f"color: {tab_accent}; }}"
                f"QTabBar#parseReviewTaskTabs::tab:selected {{ background: transparent; "
                f"border-bottom: 2px solid {tab_accent}; }}"
                f"QTabBar#parseReviewTaskTabs[summaryActive='true']::tab:selected {{ "
                f"background: transparent; border-bottom: 2px solid transparent; }}"
                f"QTabBar#parseReviewTaskTabs QToolButton {{ background: {surface}; "
                f"border: 1px solid {border}; padding: 4px; }}"
                f"QTabBar#parseReviewTaskTabs QToolButton:hover {{ background: {muted}; }}"
                f"QTabBar#parseReviewTaskTabs QToolButton:pressed {{ background: {pressed}; }}"
                f"QPushButton#parseReviewSummaryTab, QPushButton#parseReviewSummaryTab:hover, "
                f"QPushButton#parseReviewSummaryTab:pressed {{ background: transparent; "
                f"border: 0; border-radius: 0; border-bottom: 2px solid transparent; padding: 0; }}"
                f"QPushButton#parseReviewSummaryTab:checked {{ "
                f"border-bottom: 2px solid {tab_accent}; }}"
                f"QLabel#parseReviewSummaryBadge {{ background: {'#ffc457' if dark else '#9a6500'}; "
                f"border-radius: 4px; padding: 0; }}"
                f"QLabel#parseReviewProgressCount {{ font-weight: 700; }}"
                f"QLabel#parseReviewActionEffect {{ color: {'#c0c9d8' if dark else '#48556a'}; padding: 0 0 0 2px; }}"
                f"QFrame#parseReviewOptionCard {{ background: {surface}; "
                f"border: 1px solid {border}; border-radius: 8px; }}"
                f"QFrame#parseReviewOptionCard QLabel {{ background: transparent; border: 0; }}"
                f"QToolButton#parseReviewTaskList {{ background: transparent; border: 0; "
                f"padding: 6px 8px; color: {tab_accent}; }}"
                f"QToolButton#parseReviewTaskList:hover {{ background: {muted}; }}"
                f"QPushButton[role='filterChip'] {{ border-radius: 14px; padding: 4px 14px; }}"
                f"QPushButton[role='filterChip']:checked {{ background: {tab_accent}; "
                f"border-color: {tab_accent}; color: {'#0b1220' if dark else 'white'}; }}"
                f"QPushButton#parseReviewPrevious {{ background: transparent; border: 0; "
                f"color: {tab_accent}; }}"
                f"QPushButton#parseReviewPrevious:hover {{ background: {muted}; }}"
                f"QPushButton#parseReviewPrevious:disabled {{ color: {border}; }}"
                f"QPushButton#parseReviewFooterNext:enabled {{ background: {tab_accent}; "
                f"border-color: {tab_accent}; color: {'#0b1220' if dark else 'white'}; }}"
                f"QPushButton#parseReviewFooterNext:enabled:hover {{ background: {hover}; }}"
                f"QLabel#parseReviewProgressSubtitle {{ color: {'#c0c9d8' if dark else '#48556a'}; }}"
                f"QLabel#parseReviewProgress {{ color: {accent}; font-weight: 700; }}"
                f"QLabel#parseReviewAssignmentQuestion {{ color: {accent}; font-size: 18px; font-weight: 700; }}"
                f"QLabel#parseReviewOverviewHeading {{ font-size: 22px; font-weight: 700; }}"
                f"QPushButton#parseReviewTaskCard {{ text-align: left; background: {surface}; border: 1px solid {border}; border-radius: 6px; padding: 2px; }}"
                f"QPushButton#parseReviewTaskCard:hover {{ background: {muted}; border-color: {accent}; }}"
                f"QPushButton#parseReviewTaskCard:focus {{ border-color: {accent}; }}"
                f"QPushButton#parseReviewTaskCard[selected='true'] {{ border-color: {accent}; }}"
                f"QLabel#parseReviewTaskTitle {{ font-weight: 700; }}"
                f"QLabel#parseReviewTaskContext {{ color: {'#c0c9d8' if dark else '#48556a'}; }}"
                f"QLabel#parseReviewTaskState[status='selected'] {{ color: {success}; font-weight: 700; }}"
                f"QLabel#parseReviewTaskState[status='unresolved'] {{ color: {'#ffca66' if dark else '#a6600c'}; font-weight: 700; }}"
                f"QLabel#parseReviewTaskState[status='pending'], QLabel#parseReviewTaskState[status='unknown'] {{ color: {'#a8b1c0' if dark else '#687386'}; }}"
                f"QLabel#parseReviewHeading {{ font-size: 18px; font-weight: 700; }}"
                f"QLabel#parseReviewSectionHeading, QLabel#parseReviewSavedHeading {{ font-weight: 700; }}"
                f"QLabel#parseReviewGuidance {{ background: {guidance}; "
                f"padding: 9px; border-radius: 3px; }}"
                f"QLabel#parseReviewTarget {{ background: {surface}; border: 0; "
                f"padding: 9px; border-radius: 3px; }}"
                f"QLabel#parseReviewStatus[kind='error'] {{ color: {error}; font-weight: 600; }}"
                f"QLabel#parseReviewStatus[kind='success'] {{ color: {success}; font-weight: 600; }}"
                f"QWidget#parseReviewCandidateRow {{ background: {surface}; "
                f"border: 1px solid {border}; border-radius: 4px; }}"
                f"QWidget#parseReviewCandidateRow:hover {{ background: {muted}; }}"
                f"QRadioButton {{ spacing: 10px; }}"
                f"QRadioButton::indicator {{ width: 22px; height: 22px; "
                f"border: 2px solid {border}; border-radius: 12px; background: {surface}; }}"
                f"QRadioButton::indicator:hover {{ background: {muted}; border-color: {accent}; }}"
                f"QRadioButton::indicator:checked {{ background: {accent}; border-color: {accent}; }}"
                f"QRadioButton::indicator:checked:hover {{ background: {hover}; border-color: {hover}; }}"
                f"QRadioButton:hover {{ color: {accent}; }}"
                f"QRadioButton:pressed {{ color: {pressed}; }}"
                f"QPushButton {{ background: {surface}; border: 1px solid {border}; "
                f"border-radius: 4px; padding: 7px 12px; }}"
                f"QPushButton:hover {{ background: {muted}; border-color: {accent}; }}"
                f"QPushButton:pressed {{ background: {pressed}; color: white; }}"
                f"QPushButton:disabled {{ color: {border}; border-color: {border}; }}"
                f"QPushButton[role='choice']:checked {{ background: {accent}; border-color: {accent}; color: white; }}"
                f"QPushButton[role='choice']:checked:hover {{ background: {hover}; }}"
                f"QPushButton[role='choice']:checked:pressed {{ background: {pressed}; }}"
                f"QPushButton#parseReviewAnswer:enabled, QPushButton#parseReviewResume[ready='true'] {{ "
                f"background: {accent}; border-color: {accent}; color: white; }}"
                f"QPushButton#parseReviewAnswer:enabled:hover, "
                f"QPushButton#parseReviewResume[ready='true']:hover {{ background: {hover}; }}"
                f"QPushButton#parseReviewAnswer:enabled:pressed, "
                f"QPushButton#parseReviewResume[ready='true']:pressed {{ background: {pressed}; }}"
                f"QPushButton#parseReviewSkip:enabled {{ border-color: {accent}; color: {accent}; }}"
                f"QPushButton#parseReviewSkip:enabled:hover {{ background: {muted}; }}"
                f"QPushButton#parseReviewSkip:enabled:pressed {{ background: {pressed}; color: white; }}"
                + atlante_stylesheet(
                    dark=dark,
                    font_size=getattr(window, "_font_size", 13),
                )
                + f"""
                QFrame#parseAssignmentTarget {{ background: transparent; border: 0; border-right: 1px solid {border}; }}
                QFrame#parseAssignmentTarget QLabel#parseReviewTarget {{ border: 0; font-size: 16px; }}
                QWidget#parseReviewCandidateRow {{ background: {surface}; border: 1px solid {border}; border-radius: 5px; min-height: 120px; }}
                QWidget#parseReviewCandidateRow:hover {{ background: {muted}; border-color: {accent}; }}
                QLabel#parseReviewSectionHeading {{ font-size: {getattr(window, '_font_size', 13)+8}px; font-weight: 700; }}
                QLabel#parseReviewCitationMarker {{ color: {accent}; font-size: {getattr(window, '_font_size', 13)+2}px; padding: 8px 0; }}
                QLabel#parseReviewOriginalClaim {{ font-family: Georgia, serif; font-size: {getattr(window, '_font_size', 13)+10}px; }}
                QLabel#parseCandidateDescription {{ font-size: {getattr(window, '_font_size', 13)+3}px; }}
                QLabel#parseDecisionBanner {{ background: {'#4b3617' if dark else '#fff3d7'}; color: {'#ffd27b' if dark else '#98600c'}; border: 1px solid #e7ac36; border-radius: 5px; padding: 12px 12px 12px 44px; }}
                QFrame#parseDecisionFooter {{ background: transparent; border: 0; border-top: 1px solid {border}; }}
                QLabel#parseReviewOriginalEntry {{ font-size: 18px; }}
                QPushButton#parseReviewAction_keep_unresolved {{ text-align: left; padding-left: 24px; min-height: 74px; font-weight: 400; }}
                QCheckBox:hover, QRadioButton:hover {{ color: {accent}; }}
                QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
                    background: {muted}; border-color: {accent}; }}
                QCheckBox::indicator:pressed, QRadioButton::indicator:pressed {{
                    background: {pressed}; border-color: {accent}; }}
                """
            )
            from core.gui.shell.navigation import set_back_button_presentation
            set_back_button_presentation(
                window.back_button, QtCore, QtGui, dark=dark,
                label=labels["back_to_list"], text=labels["back_to_list"],
            )
            window.back_button.setToolTip(labels["back_to_list_tip"])
            from ..presentation.icons import icon as _icon
            window.tab_divider.setStyleSheet(f"background: {border};")
            window.list_button.setIcon(_icon(QtCore, QtGui, "menu", tab_accent, 20))
            window._dot_icons.clear()
            window._tab_scroller.refresh()
            window._refresh_progress()
            window._update_compact_navigation()
            window._refresh_overview_cards()
            self.refresh_resume_icon()

        def refresh_resume_icon(self):
            """White play glyph on the ready (accent) Resume button, muted otherwise."""
            window = self.window
            from ..presentation.icons import icon as _icon
            ready = bool(window.resume_button.property("ready"))
            dark = bool(getattr(window, "_dark", False))
            color = "#ffffff" if ready else ("#a8b1c0" if dark else "#52617d")
            window.resume_button.setIcon(_icon(QtCore, QtGui, "play", color, 24))

    return ThemeController
