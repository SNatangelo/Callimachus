# core/gui/guided/theme.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Colour surfaces and stylesheet for the Guided Fetch window."""
from __future__ import annotations

from ..presentation.desktop_layout import stylesheet as atlante_stylesheet


def _theme_stylesheet(*, dark: bool, font_size: int = 13) -> str:
    colors = (
        (
            "#111923", "#e6edf6", "#182330", "#223b59", "#34455b",
            "#7ab4ff", "#a1cbff", "#274b73", "#7ab4ff", "#adbed7",
            "#e9f1ff", "#175fe6", "#3679ee", "#124cba",
        )
        if dark else
        (
            "#f8fbfe", "#11183c", "#ffffff", "#edf4ff", "#d1def2",
            "#175fe6", "#1351c4", "#e3efff", "#175fe6", "#66769c",
            "#1351c4", "#175fe6", "#1351c4", "#0f419f",
        )
    )
    (
        background, text, surface, accent_surface, border, blue, blue_dark,
        selection, button_text, disabled_text, hover_text, active_button,
        active_button_hover, pressed_button,
    ) = colors
    ocr_background = "#694a16" if dark else "#fff0bf"
    ocr_hover = "#7b581c" if dark else "#ffe39b"
    ocr_foreground = "#fff4da" if dark else "#613d00"
    ocr_border = "#b4832b" if dark else "#b87713"
    cancel_background = "#822c39" if dark else "#be3046"
    cancel_hover = "#a43b4c" if dark else "#a8253a"
    cancel_pressed = "#6b2430" if dark else "#8b1e30"
    return f"""
        QWidget {{ background: {background}; color: {text}; font-family: 'Segoe UI', sans-serif; font-size: {font_size}px; }}
        #brandHeader, #actionPanel {{ background: {surface}; border: 1px solid {border}; border-radius: 10px; padding: 7px; }}
        #selectionGuidance {{ background: {accent_surface}; border: 0; border-radius: 3px; padding: 4px 7px; color: {disabled_text}; }}
        QFrame#sourceListPanel {{ background: transparent; border: 0; }}
        QWidget#sourceFilterEmptyState {{ background: transparent; }}
        QLabel#sourceFilterEmptyLabel {{ color: {text}; padding: 6px; }}
        QFrame#guidedFetchDetailsPanel {{ background: {background}; border: 0; }}
        QFrame#guidedFetchFooter {{ background: {background}; border: 0; border-top: 1px solid {border}; }}
        QLabel#guidedFetchSourcesTitle {{ color: {text}; font-size: {font_size + 3}px; font-weight: 700; }}
        QLabel#guidedFetchSourceCount, QLabel#guidedFetchCaptureHint {{ color: {disabled_text}; }}
        QLabel#guidedFetchSourceListHint {{ color: {blue}; font-size: {max(11, font_size - 1)}px; font-weight: 600; }}
        QLabel#guidedFetchFilterLabel {{ color: {text}; font-weight: 600; }}
        QLineEdit#guidedFetchSourceSearch {{ padding: 0px 10px; }}
        #brandHeader QWidget, #brandHeader QLabel {{ background: transparent; }}
        #selectionGuidance {{ font-size: {max(font_size, 16)}px; line-height: 1.2; }}
        QPushButton#sourceFilter {{ min-width: 0; min-height: 20px;
            background: {surface}; color: {blue}; border: 1px solid {blue}; border-radius: 5px;
            padding: 6px 26px 6px 10px; font-weight: 600; }}
        QPushButton#sourceFilter:hover {{ background: {accent_surface}; border-color: {blue_dark}; }}
        QPushButton#sourceFilter:focus {{ border: 2px solid {blue}; padding: 5px 25px 5px 9px; }}
        QPushButton#sourceFilter:pressed {{ background: {selection}; color: {hover_text}; }}
        QMenu#sourceFilterPopup {{ background: {surface}; color: {text};
            border: 1px solid {border}; padding: 6px; }}
        QMenu#sourceFilterPopup::item {{ min-height: 28px; padding: 7px 12px;
            border-radius: 3px; }}
        QMenu#sourceFilterPopup::item:selected {{ background: {selection};
            color: {hover_text}; }}
        QCheckBox#sourceFilterChoice {{ background: transparent; color: {text};
            spacing: 9px; padding: 5px 12px; min-height: 24px; }}
        QCheckBox#sourceFilterChoice:hover {{ background: {selection};
            color: {hover_text}; border-radius: 3px; }}
        QCheckBox#sourceFilterChoice::indicator {{ width: 16px; height: 16px; }}
        #captureStatusPanel {{ background: {surface}; border: 1px solid {border}; border-radius: 6px; }}
        #captureStatus {{ background: transparent; color: {text}; border: 0; padding: 0; font-size: {max(font_size - 1, 11)}px; font-weight: 400; }}
        QFrame#identityReviewPanel {{ border: 0; }}
        QScrollArea#identityFactsScroll {{ background: {surface}; border: 1px solid {border}; border-radius: 8px; }}
        QLabel#identityReviewFacts {{ background: {surface}; color: {text}; padding: 12px; }}
        QLineEdit#identityReviewReason {{ background: {surface}; color: {text}; border: 1px solid {border};
            border-radius: 6px; padding: 8px 10px; min-height: 28px; }}
        QPushButton#attestIdentityButton {{ background: {active_button}; color: white; border-color: {blue}; min-height: 40px; }}
        QPushButton#attestIdentityButton:hover {{ background: {active_button_hover}; color: white; }}
        QPushButton#attestIdentityButton:pressed {{ background: {pressed_button}; color: white; }}
        QDialog#guidedFetchChromeLaunchDialog QPushButton#messageConfirm {{
            background: {active_button}; color: white; border-color: {blue}; }}
        QDialog#guidedFetchChromeLaunchDialog QPushButton#messageConfirm:hover {{
            background: {active_button_hover}; }}
        QDialog#guidedFetchChromeLaunchDialog QPushButton#messageConfirm:pressed {{
            background: {pressed_button}; }}
        QPushButton#attestIdentityButton:disabled, QPushButton#keepUnverifiedButton:disabled {{
            background: {background}; color: {disabled_text}; border-color: {border}; }}
        QPushButton#keepUnverifiedButton {{ background: {surface}; color: {blue}; border-color: {blue}; min-height: 40px; }}
        QPushButton#keepUnverifiedButton:hover {{ background: {selection}; color: {blue_dark}; }}
        QPushButton#keepUnverifiedButton:pressed {{ background: {pressed_button}; color: white; }}
        QPushButton#attestIdentityButton, QPushButton#keepUnverifiedButton {{
            padding-left: 3px; padding-right: 3px; }}
        QPlainTextEdit, QTableWidget {{ background: {surface}; color: {text}; border: 1px solid {border}; border-radius: 8px; }}
        QTableWidget {{ gridline-color: {border}; alternate-background-color: {accent_surface}; selection-background-color: {selection}; selection-color: {text}; }}
        QHeaderView::section {{ background: {accent_surface}; color: {text}; border: 0; border-bottom: 1px solid {border}; padding: 4px 5px; font-weight: 600; }}
        QTabBar#guidedFetchSourceTabBar {{ background: transparent; border: 0; }}
        QTabBar#guidedFetchSourceTabBar::tab {{ background: transparent; color: {disabled_text};
            border: 0; border-bottom: 2px solid transparent; border-radius: 0;
            padding: 5px 9px; margin-right: 2px;
            font-size: {max(font_size - 2, 12)}px; }}
        QTabBar#guidedFetchSourceTabBar::tab:hover {{ background: {selection};
            color: {hover_text}; }}
        QTabBar#guidedFetchSourceTabBar::tab:pressed {{ background: {selection};
            color: {blue_dark}; }}
        QTabBar#guidedFetchSourceTabBar::tab:focus {{ border-bottom: 2px solid {blue}; }}
        QTabBar#guidedFetchSourceTabBar::tab:selected {{ background: transparent;
            color: {blue}; border-bottom: 2px solid {blue}; font-weight: 600; }}
        QTabBar#guidedFetchSourceTabBar::tab:selected:hover {{ background: {selection};
            color: {blue_dark}; }}
        QTabBar#guidedFetchSourceTabBar::tab:disabled {{ color: {disabled_text}; }}
        QToolButton#guidedFetchTabScrollLeft, QToolButton#guidedFetchTabScrollRight {{
            padding: 1px;
            background: {accent_surface}; color: {blue};
            border: 1px solid {blue}; border-radius: 5px; }}
        QToolButton#guidedFetchTabScrollLeft:hover, QToolButton#guidedFetchTabScrollRight:hover {{
            background: {selection}; border-color: {blue_dark}; }}
        QToolButton#guidedFetchTabScrollLeft:pressed, QToolButton#guidedFetchTabScrollRight:pressed {{
            background: {pressed_button}; border-color: {pressed_button}; }}
        QToolButton#guidedFetchTabScrollLeft:disabled, QToolButton#guidedFetchTabScrollRight:disabled {{
            background: {surface}; color: {disabled_text}; border-color: {border}; }}
        #detailHeadline {{ font-size: 16px; font-weight: 700; padding: 0; border: 0; }}
        #selectedSourceHeading {{ font-size: 18px; font-weight: 700; padding: 0 0 2px 0; border: 0; }}
        QToolButton#guidedFetchCloseDetail {{ background: transparent; border: 0;
            border-radius: 6px; padding: 0; }}
        QToolButton#guidedFetchCloseDetail:hover {{ background: {selection}; }}
        QToolButton#guidedFetchCloseDetail:focus {{ border: 2px solid {blue}; padding: 1px; }}
        #previewSourceTitle {{ font-size: 14px; font-weight: 700; padding: 0; border: 0; }}
        QPushButton#previewTierButton, QPushButton#guidedOpenLlm {{ min-height: 22px; padding: 3px 9px; border-radius: 6px; }}
        QPushButton {{ background: {accent_surface}; color: {button_text}; border: 1px solid {border}; border-radius: 7px; padding: 6px 9px; font-weight: 600; }}
        QPushButton:hover {{ background: {selection}; color: {hover_text}; border-color: {blue}; }}
        QPushButton:pressed {{ background: {pressed_button}; color: white; border-color: {pressed_button}; }}
        QPushButton:disabled {{ background: {background}; color: {disabled_text}; border-color: {border}; }}
        QPushButton#dangerButton {{ background: {cancel_background}; color: white; border-color: {cancel_background}; }}
        QPushButton#dangerButton:hover {{ background: {cancel_hover}; border-color: {cancel_hover}; }}
        QPushButton#dangerButton:pressed {{ background: {cancel_pressed}; border-color: {cancel_pressed}; }}
        QPushButton#instructionsButton, QPushButton#rawJsonButton {{
            background: transparent; color: {blue}; border: 0; border-radius: 3px;
            padding: 2px 4px; font-weight: 400; }}
        QPushButton#instructionsButton:hover, QPushButton#rawJsonButton:hover {{
            background: {selection}; color: {blue_dark}; border: 0; }}
        QPushButton:checked {{ background: {active_button}; color: white; border-color: {blue}; }}
        QPushButton:checked:hover {{ background: {active_button_hover}; color: white; }}
        QPushButton:checked:pressed {{ background: {pressed_button}; color: white; border-color: {pressed_button}; }}
        #themeToggle {{ min-width: 96px; }}
        #proceedButton {{ background: {active_button}; color: white; border-color: {blue}; }}
        #proceedButton:hover {{ background: {active_button_hover}; color: white; }}
        #proceedButton:pressed {{ background: {pressed_button}; color: white; border-color: {pressed_button}; }}
        #proceedButton:disabled, #discardSourceButton:disabled {{ background: {background}; color: {disabled_text}; border-color: {border}; }}
        #runOcrButton {{ background: {ocr_background}; color: {ocr_foreground}; border-color: {ocr_border}; }}
        #runOcrButton:hover {{ background: {ocr_hover}; color: {ocr_foreground}; }}
        #runOcrButton:disabled {{ background: {background}; color: {disabled_text}; border-color: {border}; }}
        #ocrRowProgress {{ background: {surface}; border: 1px solid {ocr_border}; border-radius: 4px; min-height: 8px; }}
        #ocrRowProgress::chunk {{ background: {ocr_border}; border-radius: 3px; }}
        QFrame#previewSkeletonBar {{ background: transparent; border: 0; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 3px 1px; }}
        QScrollBar::handle:vertical {{ background: {border}; border-radius: 5px; min-height: 28px; }}
        QScrollBar::handle:vertical:hover {{ background: {blue}; }}
        QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 1px 3px; }}
        QScrollBar::handle:horizontal {{ background: {border}; border-radius: 5px; min-width: 28px; }}
        QScrollBar::handle:horizontal:hover {{ background: {blue}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; background: transparent; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    """ + atlante_stylesheet(dark=dark, font_size=font_size) + f"""
        QLabel#guidedFetchSectionHeading {{ color: {blue}; font-size: {font_size + 2}px;
            font-weight: 700; padding: 3px 0 2px 0; }}
        QCheckBox:hover, QRadioButton:hover {{ color: {blue}; }}
        QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
            background: {selection}; border-color: {blue}; }}
        QCheckBox::indicator:pressed, QRadioButton::indicator:pressed {{
            background: {pressed_button}; border-color: {blue}; }}
        QFrame#actionPanel {{ background: transparent; border: 0; border-radius: 0; padding: 0; }}
        QPushButton#guidedOpenInChrome, QPushButton#guidedOpenInBrowser {{
            background: {surface}; color: {text}; border: 1px solid {border};
            border-radius: 6px; padding: 7px 12px; font-weight: 600; }}
        QPushButton#guidedOpenInChrome:hover, QPushButton#guidedOpenInBrowser:hover {{
            background: {accent_surface}; color: {text}; border-color: {blue}; }}
        QPushButton#guidedOpenInChrome:pressed, QPushButton#guidedOpenInBrowser:pressed {{
            background: {selection}; color: {text}; border-color: {blue}; }}
        QPushButton#guidedOpenInChrome:disabled, QPushButton#guidedOpenInBrowser:disabled {{
            background: {background}; color: {disabled_text}; border-color: {border}; }}
        QLabel#suppliedSourceCaption, QLabel#suppliedSourceReview {{
            color: {disabled_text}; background: transparent; font-size: {max(font_size - 1, 11)}px; }}
        QFrame#suppliedSourceCard {{ background: {surface}; border: 1px solid {border}; border-radius: 6px; }}
        QFrame#suppliedSourceCard QLabel {{ background: transparent; border: 0; }}
        QFrame#suppliedSourceCard[dropActive="true"] {{ background: {selection}; border-color: {blue}; }}
        QLabel#suppliedSourceName {{ color: {text}; font-weight: 600; }}
        QLabel#suppliedSourceMeta {{ color: {disabled_text}; font-size: {max(font_size - 1, 11)}px; }}
        QPushButton#replaceSourceButton, QPushButton#withdrawAnswerButton {{ background: transparent; color: {blue}; border: 0;
            border-radius: 6px; padding: 4px 8px; font-weight: 600; }}
        QPushButton#replaceSourceButton:hover, QPushButton#withdrawAnswerButton:hover {{ background: {selection}; color: {blue_dark}; }}
        QPushButton#replaceSourceButton:disabled, QPushButton#withdrawAnswerButton:disabled {{ background: transparent; color: {disabled_text}; }}
        QFrame#guidedFetchTabRemainderDivider {{ background: {border}; border: 0; }}
        QTabWidget#guidedFetchSourceTabs::pane {{ border: 1px solid {border}; border-left: 0; border-top: 0;
            border-radius: 0 0 6px 0; background: {surface}; }}
        QPlainTextEdit#previewText, QScrollArea#identityFactsScroll {{ border-radius: 6px; }}
        QWidget#detailFields, QWidget#findingEvidenceFields, QWidget#detailFieldRow {{
            background: transparent; border: 0; }}
        QLabel#detailFieldLabel {{ color: {disabled_text}; background: transparent;
            font-size: {max(font_size - 2, 11)}px; font-weight: 600; }}
        QLabel#detailFieldValue {{ background: transparent; color: {text}; }}
        QTableWidget#sourceTable {{ border: 0; border-top: 1px solid {border}; border-radius: 0;
            selection-background-color: {selection}; selection-color: {text}; }}
        QTableWidget#sourceTable::item {{ border: 0; border-bottom: 1px solid {border}; padding: 3px; }}
        QPushButton#instructionsButton, QPushButton#rawJsonButton {{
            font-size: {max(11, font_size - 2)}px; font-weight: 400; padding: 2px 3px;
            color: {blue}; border: 0; background: transparent; }}
        QPushButton#instructionsButton:hover, QPushButton#rawJsonButton:hover {{ background: {selection}; }}
        QPushButton#instructionsButton:pressed, QPushButton#rawJsonButton:pressed {{ background: {border}; }}
        QPushButton#uploadSourceDropZone {{ background: transparent; color: {text};
            border: 1px dashed {border}; border-radius: 6px; padding: 12px; font-weight: 600; }}
        QPushButton#uploadSourceDropZone:hover {{ background: {accent_surface}; color: {text};
            border-color: {blue}; }}
        QPushButton#uploadSourceDropZone:disabled {{ background: transparent; color: {disabled_text};
            border-color: {border}; }}
        QPushButton#uploadSourceDropZone[dropActive="true"] {{
            background: {selection}; color: {blue}; border-color: {blue}; }}
        QPushButton#discardSourceButton {{ color: {'#ff8797' if dark else '#bd3447'};
            border: 0; border-radius: 6px; padding: 4px 8px; background: transparent; }}
        QPushButton#discardSourceButton:hover {{ background: {'#452b31' if dark else '#fff0f0'}; }}
        QPushButton#discardSourceButton:pressed {{ background: {'#61353d' if dark else '#ffdcdc'}; }}
        QPushButton#discardSourceButton:disabled {{ color: {disabled_text}; border: 0; background: transparent; }}
        QPushButton#guidedFetchStop {{ color: {'#ff9e99' if dark else '#d53030'};
            border-color: {'#b65f62' if dark else '#ef7676'}; }}
        QPushButton#guidedFetchStop:hover {{ background: {'#472931' if dark else '#fff0ef'}; }}
        QPushButton#guidedFetchStop:pressed {{ background: {'#66333d' if dark else '#ffdedb'}; }}
        QSplitter#detailSplitter::handle:horizontal {{ background: {background}; width: 7px; }}
        QSplitter#detailSplitter::handle:horizontal:hover {{ background: {selection}; }}
        QSplitter#detailSplitter::handle:horizontal:pressed {{ background: {blue}; }}
        QFrame#previewSkeletonBar {{ background: transparent; border: 0; }}
    """


def _identity_review_colors(*, dark: bool) -> tuple[str, str, str]:
    """Readable warning surface, text, and border for a pending identity decision."""
    return ("#3d331c", "#fff0c2", "#e0ad45") if dark else (
        "#fff4d1", "#3b2d0a", "#c28a00"
    )


def _status_badge_surfaces(tone: str, *, dark: bool) -> tuple[str, str]:
    """Return subdued fill and border colors for compact source status badges."""
    light = {
        "green": ("#e7f6ec", "#b8e4c5"),
        "yellow": ("#fff3cf", "#f0d98c"),
        "amber": ("#fff3cf", "#f0d98c"),
        "red": ("#fde8e7", "#f4c5c3"),
        "purple": ("#f1eafe", "#ddccfa"),
        "blue": ("#e8f1ff", "#c5dcff"),
        "neutral": ("#eef1f5", "#d9dee8"),
    }
    dark_palette = {
        "green": ("#20382b", "#356447"),
        "yellow": ("#40371f", "#6a5928"),
        "amber": ("#40371f", "#6a5928"),
        "red": ("#432a2a", "#704242"),
        "purple": ("#352b48", "#554571"),
        "blue": ("#26384e", "#3b5778"),
        "neutral": ("#303846", "#495465"),
    }
    return (dark_palette if dark else light).get(
        tone, (dark_palette if dark else light)["neutral"]
    )


# Leading Tabler glyph for each source-availability tone, shared by the source
# table and the overview chips so a status looks the same everywhere.
_STATUS_ICONS = {
    "purple": "shield-lock",
    "amber": "hist-search-off",
    "neutral": "hist-question",
    "yellow": "file-minus",
    "green": "file-text",
}
_STATUS_FALLBACK_ICON = "alert-circle"
# Abstract-only is information, not a warning: drawn in the light info blue.
# Known work without text is drawn in the same grey as an uncertain identity.
_STATUS_COLOR_TONES = {"yellow": "blue", "blue": "neutral"}


def _status_tone_role(QtCore) -> int:
    """Item role holding a status cell's tone; unlike the badge role, no pill."""
    return int(QtCore.Qt.ItemDataRole.UserRole) + 5


def _muted_foreground(*, dark: bool) -> str:
    """Grey secondary text, e.g. the source-number column."""
    return "#9faec4" if dark else "#66769c"


def _status_color_tone(tone: str) -> str:
    """Palette tone used to draw a source-availability status."""
    return _STATUS_COLOR_TONES.get(tone, tone)


def _status_foregrounds(*, dark: bool) -> dict[str, str]:
    """Readable semantic foregrounds for the source-availability column."""
    return (
        {
            "green": "#69db9c", "yellow": "#ffd166", "red": "#ff8787",
            "amber": "#ffd166", "purple": "#d0bfff", "blue": "#7dd3fc",
            "neutral": "#e5e7eb",
        }
        if dark
        else {
            "green": "#147a3d", "yellow": "#8a6200", "red": "#b42318",
            "amber": "#9a6700", "purple": "#7048a8", "blue": "#1d4f91",
            "neutral": "#4b5563",
        }
    )
