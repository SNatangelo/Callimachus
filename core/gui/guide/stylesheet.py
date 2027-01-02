# core/gui/guide/stylesheet.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guide stylesheet: one pure function of the theme mode and root font size."""
from __future__ import annotations

from .palette import guide_palette


def build_guide_stylesheet(dark: bool, font_size: int) -> str:
    """Return the Guide's Qt stylesheet for a palette and root font size."""
    bg, surface, ink, muted, line, accent, hover, pressed = guide_palette(dark)
    small = max(11, font_size - 1)
    return f"""
        QWidget#desktopGuide {{ background: {bg}; color: {ink};
            font-family: 'Segoe UI', sans-serif; font-size: {font_size}px; }}
        QWidget#guideHeader, QWidget#guideHeader QWidget#guideHeaderTitleBlock {{
            background: {bg}; }}
        QWidget#guideHeader QLabel {{ background: transparent; }}
        QWidget#guidePageContent QLabel {{ color: {ink}; background: transparent; }}
        QLabel#guideHeaderTitle {{ color: {ink}; font-size: {font_size + 8}px; font-weight: 700; }}
        QLabel#guideCrumb {{ color: {muted}; font-size: {small}px; font-weight: 400; }}
        QLabel#guideMuted {{ color: {muted}; }}
        QPushButton#guideBackButton {{ color: {ink}; background: transparent;
            border: 1px solid {line}; border-radius: 6px; padding: 6px 14px;
            font-weight: 500; }}
        QPushButton#guideBackButton:hover {{ background: {hover}; border-color: {accent}; }}
        QPushButton#guideBackButton:focus {{ border: 2px solid {accent}; }}
        QPushButton#guideHeaderLink, QPushButton#guideLinkButton,
        QPushButton#guideReferenceLink {{ color: {accent}; background: transparent;
            border: 0; text-align: left; padding: 7px 2px; font-weight: 600; }}
        QPushButton#guideHeaderLink {{ padding: 6px 8px; font-size: {font_size}px;
            font-weight: 500; }}
        QPushButton#guideHeaderLink:hover, QPushButton#guideLinkButton:hover,
        QPushButton#guideReferenceLink:hover {{ text-decoration: underline; }}
        QPushButton#guideHeaderLink:focus {{ border: 1px solid {accent}; border-radius: 6px; }}
        QLineEdit#guideSearch {{ background: {bg}; color: {ink}; border: 1px solid {line};
            border-radius: 6px; padding: 5px 8px; min-height: {font_size + 8}px; }}
        QLineEdit#guideSearch:focus {{ border-color: {accent}; }}
        QScrollArea {{ background: {bg}; border: 0; }}
        QTextBrowser#guidePrivacyDocument {{ background: {bg}; color: {ink};
            border: 0; padding: 0; }}
        QWidget#guidePageContent {{ background: {bg}; color: {ink}; }}
        QLabel#guidePageTitle {{ color: {ink}; font-size: {font_size + 10}px; font-weight: 700; }}
        QLabel#guideLead {{ color: {muted}; font-size: {font_size + 1}px; }}
        QLabel#guideSectionTitle {{ color: {muted}; font-size: {font_size}px; font-weight: 600; }}
        QPushButton#guideEntryCard {{ color: {ink}; background: {surface};
            border: 1px solid {line}; border-radius: 8px; padding: 0; text-align: left; }}
        QPushButton#guideEntryCard:hover {{ background: {hover}; border-color: {accent}; }}
        QPushButton#guideEntryCard:pressed {{ background: {pressed}; border-color: {accent}; }}
        QPushButton#guideEntryCard:focus {{ border: 2px solid {accent}; }}
        QLabel#guideEntryTitle {{ color: {ink}; font-weight: 600; }}
        QPushButton#guidePhasesTitle, QPushButton#guideAlsoLink {{ color: {accent};
            background: transparent; border: 0; text-align: left; padding: 2px 2px;
            font-size: 12px; font-weight: 600; }}
        QPushButton#guidePhasesTitle {{ font-size: {font_size}px; padding: 2px 2px; }}
        QWidget#guidePageContent QLabel#guideInlineNote {{ color: {muted}; font-size: 12px; padding: 2px 0; }}
        QPushButton#guidePhasesTitle:hover, QPushButton#guideAlsoLink:hover {{
            text-decoration: underline; }}
        QPushButton#guidePhasesTitle:focus, QPushButton#guideAlsoLink:focus {{
            border: 1px solid {accent}; border-radius: 4px; }}
        QWidget#guidePageContent QLabel#guideGroupLabel {{ color: {muted}; font-size: 11px; font-weight: 600;
            margin-top: 4px; }}
        QPushButton#guideTopicTile {{ color: {ink}; background: {surface};
            border: 1px solid {line}; border-radius: 8px; padding: 0; text-align: left; }}
        QPushButton#guideTopicTile:hover {{ background: {hover}; border-color: {accent}; }}
        QPushButton#guideTopicTile:pressed {{ background: {pressed}; border-color: {accent}; }}
        QPushButton#guideTopicTile:focus {{ border: 2px solid {accent}; }}
        QLabel#guideTileTitle {{ color: {ink}; font-size: 13px; font-weight: 500; }}
        QWidget#guidePageContent QLabel#guideTileBody {{ color: {muted}; font-size: 12px; }}
        QPushButton#guidePhaseStep {{ background: {surface}; border: 1px solid {line};
            border-radius: 17px; padding: 0; text-align: left; }}
        QPushButton#guidePhaseStep:hover {{ background: {hover}; border-color: {accent}; }}
        QPushButton#guidePhaseStep:pressed {{ background: {pressed}; border-color: {accent}; }}
        QPushButton#guidePhaseStep:focus {{ border: 2px solid {accent}; }}
        QLabel#guidePhaseNumber {{ color: {accent}; background: {pressed};
            border-radius: 11px; font-size: 12px; font-weight: 600; }}
        QLabel#guidePhaseName {{ color: {ink}; font-size: {font_size}px; }}
        QLabel#guidePhaseSeparator {{ color: {muted}; font-size: {font_size}px; }}
        QPushButton#guideTopicRow {{ background: transparent; border: 0;
            border-top: 1px solid {line}; border-radius: 0; padding: 0; text-align: left; }}
        QPushButton#guideTopicRow:hover {{ background: {hover}; }}
        QPushButton#guideTopicRow:focus {{ border: 2px solid {accent}; }}
        QLabel#guideTopicTitle {{ color: {ink}; }}
        QFrame#guideNotice {{ background: {hover}; border: 1px solid {line}; border-radius: 6px; }}
        QFrame#guideExampleCard {{ background: {hover}; border: 1px solid {line};
            border-radius: 9px; }}
        QFrame#guideGlossaryCard {{ background: {surface}; border: 1px solid {line};
            border-radius: 9px; }}
        QLabel#guideCardTitle, QLabel#guideStepTitle, QLabel#guideGlossaryTerm {{
            color: {ink}; font-size: {font_size + 1}px; font-weight: 600; }}
        QLabel#guideBody, QLabel#guideFaqAnswer {{ color: {ink}; }}
        QLabel#guideStepNumber {{ color: {ink}; background: transparent;
            border: 1px solid {line}; border-radius: 11px; font-size: {small}px; }}
        QLabel#guideExampleTag {{ color: {accent}; font-weight: 700; }}
        QPushButton#guideFaqQuestion, QPushButton#guideHomeFaqQuestion {{
            color: {ink}; background: transparent; border: 0;
            border-radius: 5px; text-align: left; padding: 6px 6px; }}
        QPushButton#guideFaqQuestion:hover, QPushButton#guideFaqQuestion:checked,
        QPushButton#guideHomeFaqQuestion:hover, QPushButton#guideHomeFaqQuestion:checked {{
            color: {accent}; background: {hover}; }}
        QPushButton#guideFaqQuestion:focus, QPushButton#guideHomeFaqQuestion:focus {{
            color: {accent}; background: {pressed}; }}
        QFrame#guideHomeFaqCard, QFrame#guideArticleFaqCard {{
            background: transparent; border: 0; border-top: 1px solid {line}; }}
        QFrame#guideIndex {{ background: transparent; border: 0; border-left: 1px solid {line}; }}
        QPushButton#guideIndexItem {{ background: transparent; border: 0; text-align: left;
            padding: 0; }}
        QLabel#guideIndexText {{ color: {muted}; font-size: {small}px; }}
        QPushButton#guideIndexItem:hover {{ background: {hover}; }}
        QLabel#guideIndexText[guideCurrent="true"] {{ color: {ink}; font-weight: 600; }}
        QFrame#guideHomeFaqCard[compactGuidePanel="true"],
        QFrame#guideStepCard[compactGuidePanel="true"],
        QFrame#guideExampleCard[compactGuidePanel="true"],
        QFrame#guideGlossaryCard[compactGuidePanel="true"],
        QFrame#guideArticleFaqCard[compactGuidePanel="true"] {{
            background: transparent; border: 0; border-radius: 0; }}
        QFrame#guideReferenceHeader {{ background: {surface}; border-bottom: 1px solid {line}; }}
        QFrame#guideReferenceHeader QLabel {{ color: {ink}; background: transparent; }}
    """
