# core/gui/presentation/atlas_stylesheet.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Atlante application stylesheet builder."""
from __future__ import annotations

def stylesheet(*, dark=False, font_size=14):
    from pathlib import Path
    from core.gui.settings_page.style import settings_stylesheet
    checkmark = (Path(__file__).parent.parent / "assets" / "checkmark.svg").as_posix()
    indeterminate = (Path(__file__).parent.parent / "assets" / "indeterminate.svg").as_posix()
    menu_chevron = (Path(__file__).parent.parent / "assets" / (
        "menu-chevron-dark.svg" if dark else "menu-chevron-light.svg")).as_posix()
    strong = "#b6c4d8" if dark else "#2f3b57"
    bg, surface, ink, muted, line, accent, hover, pressed = (
        ("#111923", "#182330", "#e6edf6", "#9faec4", "#34455b", "#7ab4ff", "#223b59", "#304e70")
        if dark else
        ("#f8fbfe", "#ffffff", "#11183c", "#66769c", "#d1def2", "#175fe6", "#edf4ff", "#e3efff")
    )
    theme = "dark" if dark else "light"
    assets = Path(__file__).parent.parent / "assets" / "atlante"

    def toggle(state, disabled=False):
        return (assets / f"toggle-{state}-{theme}{'-disabled' if disabled else ''}.svg").as_posix()

    return f"""
    QWidget {{ background: transparent; color: {ink}; font-family: 'Segoe UI', sans-serif; font-size: {font_size+2}px; }}
    QDialog, QMainWindow {{ background: {bg}; }}
    QFrame#brandHeader {{ background: {surface}; border: 0; border-bottom: 1px solid {line}; border-radius: 0; padding: 8px 16px; }}
    QListWidget#navigationSidebar {{ background: {surface}; border: 0; border-radius: 0; padding: 12px 0; outline: 0; show-decoration-selected: 1; }}
    QListWidget#navigationSidebar::item {{ min-height: 36px; padding: 0 0 0 7px; margin: 1px 10px 1px 0; border: 0; border-left: 3px solid transparent; border-radius: 6px; color: {muted}; font-weight: 400; }}
    QListWidget#navigationSidebar::item:hover {{ background: {hover}; }}
    QListWidget#navigationSidebar::item:selected {{ background: {pressed}; color: {ink}; font-weight: 500; border-left: 3px solid {accent}; border-top-left-radius: 0; border-bottom-left-radius: 0; }}
    QListWidget#navigationSidebar[navMode="rail"]::item {{ padding: 0 0 0 14px; margin: 1px 5px 1px 0; }}
    QFrame#sidebarSeparator {{ background: {line}; border: 0; min-height: 1px; max-height: 1px; margin: 0 10px 6px 10px; }}
    QFrame#sidebarScrim {{ background: rgba(0, 0, 0, {115 if dark else 72}); border: 0; }}
    QLabel#sidebarBadge {{ background: {"#4a3a14" if dark else "#fff1d6"}; color: {"#f2c46b" if dark else "#8a5a00"}; border-radius: 8px; padding: 0 6px; font-size: {max(10, font_size - 3)}px; font-weight: 600; }}
    QLabel#sidebarBadge[navMode="rail"] {{ background: {"#f2c46b" if dark else "#c27a00"}; border-radius: 4px; padding: 0; }}
    QLabel#pageTitle {{ font-size: {font_size+14}px; font-weight: 700; background: transparent; }}
    QLabel#pageSubtitle, QLabel#mutedText {{ color: {muted}; background: transparent; }}
    QLabel#phaseLabel {{ border: 0; background: transparent; padding: 0; }}
    QFrame#startupCard, QFrame#runtimeCard {{ background: transparent; border: 0; }}
    QFrame#optionsDrawer {{ background: {surface}; border: 0; }}
    QLabel#paperDropArea {{ background: {surface}; border: 1px dashed {accent}; border-radius: 8px; padding: 30px 16px; font-size: {font_size+4}px; }}
    QLabel#paperDropArea:hover {{ background: {hover}; }}
    QPushButton, QToolButton {{ background: {surface}; border: 1px solid {line}; border-radius: 6px; padding: 9px 14px; font-weight: 600; }}
    QPushButton:hover, QToolButton:hover {{ background: {hover}; border-color: {accent}; }}
    QPushButton:pressed, QToolButton:pressed {{ background: {pressed}; border-color: {accent}; }}
    QPushButton:checked, QToolButton:checked {{ background: {pressed}; color: {accent}; border-color: {accent}; }}
    QPushButton#jury1ModelsButton, QPushButton#jury2ModelsButton, QPushButton#aiSummaryModel {{ background: {hover}; color: {accent}; border: 1px solid {accent}; padding: 12px 16px; text-align: left; }}
    QPushButton#jury1ModelsButton:hover, QPushButton#jury2ModelsButton:hover, QPushButton#aiSummaryModel:hover {{ background: {pressed}; }}
    QPushButton#jury1ModelsButton:pressed, QPushButton#jury2ModelsButton:pressed, QPushButton#aiSummaryModel:pressed {{ background: {line}; }}
    QPushButton#runStartButton {{ background: {accent}; color: {'#102034' if dark else '#ffffff'}; border-color: {accent}; }}
    QPushButton#runStartButton:hover {{ background: {'#a1cbff' if dark else '#1351c4'}; }}
    QPushButton#runStartButton:pressed {{ background: {'#6a9ddd' if dark else '#0f419f'}; }}
    QPushButton#runResumeButton {{ background: {surface}; color: {accent}; border-color: {accent}; }}
    QPushButton#runResumeButton:hover {{ background: {hover}; color: {accent}; border-color: {accent}; }}
    QPushButton#runResumeButton:pressed {{ background: {pressed}; color: {accent}; border-color: {accent}; }}
    QPushButton:disabled, QPushButton#runStartButton:disabled, QPushButton#runResumeButton:disabled {{ background: {line}; color: {muted}; border-color: {line}; }}
    QMenu, #settingsSection QMenu {{ background: {surface}; color: {ink}; border: 1px solid {line}; padding: 6px; }}
    QMenu::item {{ padding: 9px 16px 9px 14px; border-radius: 4px; }}
    QMenu::icon {{ padding-left: 8px; }}
    QMenu::item:selected {{ background: {hover}; color: {accent}; }}
    QComboBox:hover, QLineEdit:hover, QSpinBox:hover {{ border-color: {accent}; }}
    QComboBox:on {{ background: {pressed}; }}
    QCheckBox::indicator:pressed {{ background: {pressed}; border-color: {accent}; }}
    QAbstractItemView {{ background: {surface}; alternate-background-color: {bg}; border: 1px solid {line}; selection-background-color: {pressed}; selection-color: {ink}; outline: 0; }}
    QAbstractItemView::item:hover {{ background: {hover}; }}
    QAbstractItemView::item:selected {{ background: {pressed}; color: {ink}; }}
    QHeaderView::section {{ background: {surface}; color: {muted}; padding: 12px 8px; border: 0; border-bottom: 1px solid {line}; }}
    QPushButton#loadMoreStrip {{ padding: 5px 10px; border-radius: 0; border-top: 1px solid {line}; color: {accent}; min-height: 16px; }}
    QPushButton#loadMoreStrip[analysisSourceFooter="true"] {{ padding: 8px 14px; border-bottom: 1px solid {line}; }}
    QScrollBar::handle:hover {{ background: {accent}; }}
    QFrame#collectionTablePanel {{ background: {surface}; border: 1px solid {line}; border-radius: 4px; }}
    QFrame#collectionTablePanel QTableWidget {{ border: 0; background: {surface}; }}
    QTableWidget#libraryTable QHeaderView {{ border: 0; }}
    QWidget#collectionFooter {{ background: {surface}; border: 0; border-top: 1px solid {line}; }}
    QWidget#historySelectionBar, QWidget#historyActionStripContent {{ background: transparent; }}
    QTableWidget#libraryTable::item, QTableWidget#historyTable::item {{ padding: 12px; }}
    QLabel#libraryPendingCount {{ background: #f2aa16; color: #ffffff; border-radius: 12px; padding: 3px 7px; font-weight: 600; }}
    QLabel#historyLoadingStatus, QLabel#historySelectionSummary {{ color: {muted}; padding: 6px 0; }}
    QPushButton#libraryImport, QPushButton#libraryPendingReview, QPushButton#libraryPendingButton, QPushButton#libraryArchiveImport, QPushButton#libraryArchiveExport {{ color: {accent}; border-color: {accent}; background: {surface}; }}
    QPushButton#libraryImport:hover, QPushButton#libraryArchiveImport:hover, QPushButton#libraryArchiveExport:hover {{ background: {hover}; }}
    QPushButton#libraryImport:pressed, QPushButton#libraryArchiveImport:pressed, QPushButton#libraryArchiveExport:pressed {{ background: {pressed}; }}
    QPushButton#libraryPendingButton {{ padding-right: 48px; }}
    QPushButton#libraryPendingButton:hover {{ background: {hover}; }}
    QPushButton#libraryPendingButton:pressed {{ background: {pressed}; }}
    QPushButton#clearCacheButton, QPushButton#clearBrowserCache, QPushButton#libraryDeleteSelected {{ color: {'#ff9e99' if dark else '#cf3030'}; border-color: {'#b65f62' if dark else '#efb4b4'}; background: {surface}; }}
    QPushButton#clearCacheButton:hover, QPushButton#clearBrowserCache:hover, QPushButton#libraryDeleteSelected:hover {{ background: {'#472931' if dark else '#fff0ef'}; }}
    QPushButton#clearCacheButton:pressed, QPushButton#clearBrowserCache:pressed, QPushButton#libraryDeleteSelected:pressed {{ background: {'#66333d' if dark else '#ffdedb'}; }}
    QPushButton#clearCacheButton {{ background: {'#822c39' if dark else '#be3046'}; color: white; border-color: {'#d66d7e' if dark else '#be3046'}; }}
    QPushButton#clearCacheButton:hover {{ background: {'#a43b4c' if dark else '#a8253a'}; color: white; }}
    QPushButton#clearCacheButton:pressed {{ background: {'#6b2430' if dark else '#8b1e30'}; color: white; }}
    QPushButton#clearCacheButton:disabled, QPushButton#libraryDeleteSelected:disabled, QPushButton#dangerButton:disabled {{ background: {line}; color: {muted}; border-color: {line}; }}
    QLineEdit#librarySearch, QComboBox#libraryFilter {{ min-height: 25px; padding: 3px 12px; background: {surface}; }}
    QComboBox#libraryFilter {{ padding-right: 30px; }}
    QListWidget#settingsCategories {{ border: 0; background: transparent; min-width: 220px; }}
    QListWidget#settingsCategories::item {{ padding: 14px 10px; border-radius: 4px; margin-bottom: 5px; }}
    QListWidget#settingsCategories::item:hover {{ background: {hover}; }}
    QListWidget#settingsCategories::item:selected {{ background: {pressed}; color: {accent}; }}
    QFrame#settingsSection {{ border: 0; border-bottom: 1px solid {line}; border-radius: 0; padding: 16px 8px; }}
    QFrame#settingsSection[compactSettings="true"] {{ background: transparent; border: 0; border-radius: 0; padding: 0; }}
    QFrame#settingsFooter {{ border: 0; border-top: 1px solid {line}; background: {bg}; padding: 0; }}
    QPushButton#appearanceLight {{ background: #f5f8ff; color: #172445; border-color: #a8bbdc; }}
    QPushButton#appearanceLight:hover {{ background: #e3edff; border-color: #3978d3; }}
    QPushButton#appearanceLight:pressed, QPushButton#appearanceLight:checked {{ background: #d7e6ff; color: #103c80; border: 2px solid #3978d3; }}
    QPushButton#appearanceDark {{ background: #202e43; color: #eef5ff; border-color: #7186a6; }}
    QPushButton#appearanceDark:hover {{ background: #2b4260; border-color: #9cc6ff; }}
    QPushButton#appearanceDark:pressed, QPushButton#appearanceDark:checked {{ background: #304c70; color: #ffffff; border: 2px solid #9cc6ff; }}

    QToolButton#libraryHelp {{ border: 0; background: transparent; color: {accent}; }}
    QPushButton#libraryImport[primaryAction="true"] {{ background: {accent}; color: {'#102034' if dark else '#ffffff'}; border-color: {accent}; padding: 7px 16px; }}
    QPushButton#libraryImport[primaryAction="true"]:hover {{ background: {'#a1cbff' if dark else '#1351c4'}; }}
    QPushButton#libraryImport[primaryAction="true"]:disabled {{ background: {line}; color: {muted}; border-color: {line}; }}
    QTableWidget#libraryTable::item {{ padding: 0; border: 0; }}
    QToolButton#libraryMore, QToolButton#libraryRowMore {{ background: transparent; border: 1px solid transparent; padding: 0; border-radius: 6px; }}
    QToolButton#libraryMore::menu-indicator {{ image: none; width: 0; }}
    QToolButton#libraryMore:hover, QToolButton#libraryRowMore:hover {{ background: {hover}; border-color: transparent; }}
    QFrame#libraryPendingBanner {{ background: {'#1e3a5c' if dark else '#eef4fc'}; border: 1px solid {'#3b628f' if dark else '#a9c6ec'}; border-radius: 7px; }}
    QLabel#libraryPendingBannerText {{ color: {'#cfe1fb' if dark else '#12508f'}; }}
    QPushButton#libraryPendingButton {{ background: transparent; border: 0; color: {accent}; padding: 4px 8px; text-align: right; }}
    QPushButton#libraryPendingButton:hover {{ background: {hover}; }}
    QWidget#librarySelectionBar {{ background: {hover}; border: 0; border-bottom: 1px solid {line}; }}
    QLabel#librarySelectedCount {{ color: {accent}; font-weight: 600; }}
    QTableWidget#libraryTable QWidget#libraryRowMoreCell {{ background: transparent; }}
    QWidget#libraryDetail {{ background: {hover}; border: 0; border-bottom: 1px solid {line}; }}
    QWidget#libraryDetail QLabel {{ background: transparent; }}
    QLabel#libraryDetailHeading {{ color: {muted}; font-size: {font_size-2}px; font-weight: 600; letter-spacing: 1px; }}
    QLabel#libraryDetailSide, QLabel[libraryMuted="true"] {{ color: {muted}; font-weight: 400; }}
    QFrame#libraryDetailRule {{ background: {line}; border: 0; }}
    QLabel#pageTitle[libraryHeader="true"] {{ font-size: {font_size+11}px; }}
    QLabel#pageSubtitle[libraryHeader="true"] {{ font-size: {font_size+1}px; color: {strong}; }}
    QLabel#libraryShowLabel {{ color: {strong}; background: transparent; }}
    QComboBox#libraryFilter {{ border: 0; background: transparent; color: {accent}; font-weight: 700; padding: 3px 4px 3px 2px; min-height: 25px; }}
    QComboBox#libraryFilter:hover {{ border: 0; background: transparent; }}
    QComboBox#libraryFilter QAbstractItemView {{ background: {surface}; color: {ink}; font-weight: 400; border: 1px solid {line}; padding: 6px; outline: 0; min-width: 9em; }}
    QComboBox#libraryFilter QAbstractItemView::item {{ padding: 6px 14px; border-radius: 4px; }}
    QComboBox#libraryFilter QAbstractItemView::item:hover, QComboBox#libraryFilter QAbstractItemView::item:selected {{ background: {hover}; color: {accent}; }}
    QPushButton#libraryImport::menu-indicator {{ image: url("{menu_chevron}"); width: 12px; height: 12px; subcontrol-origin: padding; subcontrol-position: right center; right: 8px; }}
    QPushButton#libraryImport[primaryAction="true"] {{ padding-right: 30px; }}
    QCheckBox#librarySelectAll::indicator {{ width: 16px; height: 16px; border: 1.5px solid {strong}; border-radius: 4px; background: {surface}; }}
    QCheckBox#librarySelectAll::indicator:checked {{ background: {accent}; border-color: {accent}; image: url("{checkmark}"); }}
    QCheckBox#librarySelectAll::indicator:indeterminate {{ background: {accent}; border-color: {accent}; image: url("{indeterminate}"); }}
    QTableWidget#libraryTable::indicator {{ width: 16px; height: 16px; border: 1.5px solid {strong}; border-radius: 4px; background: {surface}; }}
    QTableWidget#libraryTable::indicator:checked {{ background: {accent}; border-color: {accent}; image: url("{checkmark}"); }}
    QToolButton#librarySelectionExport, QPushButton#libraryDeleteSelected[iconOnly="true"] {{ background: transparent; border: 1px solid transparent; padding: 0; border-radius: 6px; }}
    QToolButton#librarySelectionExport:hover {{ background: {pressed}; }}
    QPushButton#libraryDeleteSelected[iconOnly="true"]:hover {{ background: {'#472931' if dark else '#fff0ef'}; }}
    QPushButton#libraryDeleteSelected[iconOnly="true"]:disabled {{ background: transparent; border-color: transparent; }}
    QLabel[libraryLink="true"] {{ color: {accent}; font-weight: 600; border: 1px solid transparent; border-radius: 3px; }}
    QLabel[libraryLink="true"]:focus {{ border-color: {accent}; }}
    QScrollArea#historyActions {{ background: {surface}; border: 0; }}

    QWidget#atlasShell {{ background: {bg}; }}
    QWidget#sidebarShell {{ background: {surface}; border-right: 1px solid {line}; }}
    QSplitter#globalNavigationSplitter::handle {{ background: transparent; border: 0; }}
    QFrame#sidebarOverlay {{ background: {surface}; border: 1px solid {line}; }}
    QToolButton#navigationToggle {{
        background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 8px;
    }}
    QToolButton#navigationToggle:hover {{ background: {hover}; }}
    QToolButton#navigationToggle:checked {{ background: {pressed}; }}
    QToolButton#aboutButton {{ padding: 0; border: 0; border-radius: 4px; background: transparent; }}
    QToolButton#aboutButton:hover {{ background: {hover}; }}
    QToolButton#aboutButton:pressed {{ background: {pressed}; }}
    QToolButton#aboutButton[keyboardFocus="true"] {{ border: 1px solid {accent}; }}
    QToolButton#updateAvailableButton {{ padding: 0 9px; color: {accent}; background: {hover}; border: 1px solid {line}; }}
    QToolButton#updateAvailableButton:hover, QToolButton#updateAvailableButton:focus {{ border-color: {accent}; }}
    QFrame#aboutUpdateNotice {{ background: {hover}; border-radius: 5px; }}
    QPushButton[aboutLink="true"] {{ color: {accent}; background: transparent; border: 1px solid transparent; padding: 0; text-align: left; font-weight: 400; }}
    QPushButton[aboutLink="true"]:hover, QPushButton[aboutLink="true"]:focus {{ text-decoration: underline; border-color: transparent; }}
    QPushButton#settingsNavigationToggle, QPushButton#guideNavigationToggle {{
        background: {surface}; color: {accent}; border: 1px solid {line};
        border-radius: 6px; padding: 9px 14px; font-weight: 600;
    }}
    QPushButton#settingsNavigationToggle:hover, QPushButton#guideNavigationToggle:hover {{
        background: {hover}; border-color: {accent};
    }}
    QPushButton#settingsNavigationToggle:checked, QPushButton#guideNavigationToggle:checked {{
        background: {pressed}; border-color: {accent};
    }}
    QPushButton {{ font-weight: 600; }}
    QPushButton#runStartButton:disabled {{ background: {line}; color: #ffffff; }}
    QFrame#brandHeader {{ padding: 0; min-height: 54px; }}
    QPushButton#themeToggle, QToolButton {{ border-color: transparent; background: transparent; }}
    QPushButton#themeToggle:hover, QToolButton:hover {{ background: {hover}; border-color: {line}; }}
    QLabel#sourceDetailHeadingTitle {{ color: {ink}; font-size: {font_size+6}px; font-weight: 700; }}
    QToolButton#sourceDetailClose {{ background: transparent; color: {ink}; border: 0; border-radius: 6px; padding: 0; }}
    QToolButton#sourceDetailClose:hover {{ background: {hover}; }}
    QToolButton#sourceDetailClose:pressed {{ background: {pressed}; }}
    QToolButton#sourceDetailClose:focus {{ border: 2px solid {accent}; padding: 1px; }}
    QFrame#sourceDetailActionSeparator {{ background: {line}; border: 0; margin: 6px 0; }}
    QPushButton#splitSourceDetailButton {{ background: transparent; border: 0; border-radius: 6px; padding: 0 8px; }}
    QPushButton#splitSourceDetailButton:hover {{ background: {hover}; }}
    QToolButton#sourceDetailNext {{ background: {surface}; color: {ink}; border: 1px solid {line}; }}
    QToolButton#sourceDetailNext:hover {{ background: {hover}; border-color: {accent}; }}
    QToolButton#sourceDetailNext:pressed {{ background: {pressed}; border-color: {accent}; }}
    QToolButton#sourceDetailNext:disabled {{ background: {line}; color: {muted}; border-color: {line}; }}
    QPushButton#sidebarAction {{ min-height: 36px; border: 0; border-left: 3px solid transparent; border-radius: 6px; background: transparent; color: {muted}; text-align: left; padding: 0 0 0 7px; margin: 1px 10px 1px 0; font-weight: 400; }}
    QPushButton#sidebarAction:hover {{ background: {hover}; }}
    QPushButton#sidebarAction:pressed {{ background: {pressed}; }}
    QPushButton#sidebarAction[navActive="true"] {{ background: {pressed}; color: {ink}; font-weight: 500; border-left: 3px solid {accent}; border-top-left-radius: 0; border-bottom-left-radius: 0; }}
    QPushButton#sidebarAction[navMode="rail"] {{ padding: 0 0 0 14px; margin: 1px 5px 1px 0; }}
    QLabel#pageTitle, QLabel#reviewPageTitle {{ font-size: {font_size+18}px; font-weight: 700; }}
    QLabel#pageTitle[compactTitle="true"], QLabel#reviewPageTitle[compactTitle="true"] {{ font-size: {font_size+10}px; }}
    QLabel#pageSubtitle {{ font-size: {font_size+5}px; }}
    QLabel#fieldCaption {{ font-weight: 600; }}
    QLabel#paperDropArea {{ padding: 0; background: {bg}; border: 1px dashed {line}; border-radius: 6px; }}
    QLabel#paperDropArea:hover {{ border-color: {accent}; background: {hover}; }}
    QLabel#dropCaption {{ color: {ink}; background: transparent; font-size: {font_size+5}px; font-weight: 600; }}
    QLabel#manuscriptGlyph {{ background: transparent; border: 0; }}
    QPushButton#chooseManuscriptButton {{ background: {hover}; color: {accent}; border: 1px solid {accent}; min-height: 32px; font-size: {font_size+3}px; }}
    QPushButton#chooseManuscriptButton:hover {{ background: {pressed}; }}
    QPushButton#chooseManuscriptButton:pressed {{ background: {line}; }}
    QLabel#paperDropArea[loaded="true"] {{ background: {hover}; border: 2px solid {accent}; }}
    QLabel#paperDropArea[loaded="true"]:hover {{ background: {pressed}; }}
    QLabel#paperDropArea[pulse="true"] {{ background: {pressed}; border: 2px solid {accent}; }}
    QLabel#dropCaption[loaded="true"] {{ font-weight: 700; }}
    QLabel#dropMeta {{ color: {muted}; background: transparent; font-size: {font_size}px; }}
    QLabel#dropFormatBadge {{ background: {accent}; color: {'#102034' if dark else '#ffffff'}; border: 0; border-radius: 4px; padding: 1px 5px; font-size: {max(9, font_size - 4)}px; font-weight: 700; }}
    QPushButton#removeManuscriptButton {{ background: transparent; color: {muted}; border: 0; text-decoration: underline; padding: 4px 8px; min-height: 0; font-size: {font_size+1}px; }}
    QPushButton#removeManuscriptButton:hover {{ background: transparent; color: {accent}; border: 0; }}
    QLabel#manuscriptLoadedNotice {{ background: {'#173a2a' if dark else '#e6f4ec'}; color: {'#5cc08a' if dark else '#218447'}; border-radius: 6px; padding: 3px 10px; font-size: {font_size}px; font-weight: 600; }}
    QPushButton#runStartButton[primary="false"] {{ background: {surface}; color: {accent}; border-color: {accent}; }}
    QPushButton#runStartButton[primary="false"]:disabled {{ background: {surface}; color: {muted}; border-color: {line}; }}
    QPushButton#jury1ModelsButton, QPushButton#jury2ModelsButton, QPushButton#aiSummaryModel {{ background: {surface}; color: {accent}; font-size: {font_size+1}px; font-weight: 600; padding: 6px 12px; min-height: 38px; }}
    QPushButton#aiSummaryModel:disabled {{ background: {line}; color: {muted}; border-color: {line}; }}
    QComboBox#analysisMode {{ padding: 8px 14px; background: {surface}; min-height: 22px; }}
    QComboBox#analysisMode QAbstractItemView::item {{ min-height: 30px; padding: 0 8px; }}
    QToolButton#inlineHelp {{ padding: 3px; border: 0; }}
    QFrame#optionsDrawer, QWidget#optionsBody {{ background: {surface}; }}
    QFrame#sourceDetailPane {{ background: {bg}; border: 0; }}
    QSplitter#atlasSourceSplit::handle {{ background: transparent; width: 18px; }}
    QSplitter#analysisOptionsSplit::handle {{ background: transparent; width: 8px; }}
    QSplitter#analysisOptionsSplit::handle:hover {{ background: {accent}; }}
    QSplitter#analysisOptionsSplit::handle:horizontal {{ border: 0; }}
    QWidget#analysisSourceCard {{ background: transparent; border: 0; }}
    QStackedWidget#analysisSourceStack {{ background: transparent; border: 0; }}
    QTableWidget#sourceTable {{ background: {bg}; alternate-background-color: {bg}; border: 0; border-radius: 0; padding: 0; }}
    QTableWidget#sourceTable QHeaderView {{ background: {bg}; border: 0; padding: 0; }}
    QTableWidget#sourceTable QHeaderView::section {{ background: {bg}; }}
    QTableWidget#sourceTable QTableCornerButton::section {{ background: {bg}; border: 0; }}
    QTableWidget#sourceTable::item {{ border: 0; border-bottom: 1px solid {line}; }}
    QTableWidget#sourceTable QHeaderView::section {{ border: 0; border-bottom: 1px solid {line}; border-radius: 0; }}
    QTableWidget#historyTable {{ background: {surface}; padding: 0; }}
    QTableWidget#historyTable QHeaderView {{ border: 0; padding: 0; }}
    QTableWidget#historyTable QHeaderView::section {{ border: 0; border-bottom: 1px solid {line}; border-radius: 0; }}
    QTableWidget#historyTable::item {{ border: 0; border-bottom: 1px solid {line}; }}
    QLabel#juryChevron {{ background: transparent; border: 0; }}
    QLabel#drawerTitle {{ font-size: {font_size+12}px; font-weight: 700; }}
    QLabel#sectionTitle {{ font-size: {font_size+5}px; font-weight: 600; }}
    QFrame#sectionDivider {{ color: {line}; max-height: 1px; margin-top: 7px; margin-bottom: 7px; }}
    QPushButton#severitySegment {{ border-radius: 0; padding: 9px 8px; font-weight: 500; }}
    QPushButton#severitySegment:checked {{ background: {accent}; color: {'#102034' if dark else '#ffffff'}; }}
    QPushButton#openRunReport {{ background: #175fe6; color: #ffffff; border-color: #175fe6; }}
    QPushButton#openRunReport:hover {{ background: #1351c4; color: #ffffff; }}
    QPushButton#openRunReport:pressed {{ background: #0f419f; color: #ffffff; }}
    QPushButton#openParseReviewButton {{ background: {accent}; color: {'#102034' if dark else '#ffffff'}; border-color: {accent}; }}
    QPushButton#openParseReviewButton:hover {{ background: {'#a1cbff' if dark else '#1351c4'}; color: {'#102034' if dark else '#ffffff'}; }}
    QPushButton#openParseReviewButton:pressed {{ background: {'#6a9ddd' if dark else '#0f419f'}; color: {'#102034' if dark else '#ffffff'}; }}
    QPushButton#parsePauseReviewButton {{ background: {accent}; color: {'#102034' if dark else '#ffffff'}; border-color: {accent}; }}
    QPushButton#parsePauseReviewButton:hover {{ background: {'#a1cbff' if dark else '#1351c4'}; color: {'#102034' if dark else '#ffffff'}; }}
    QPushButton#parsePauseReviewButton:pressed {{ background: {'#6a9ddd' if dark else '#0f419f'}; color: {'#102034' if dark else '#ffffff'}; }}
    QFrame#parsePauseBanner {{ background: {surface if dark else 'rgba(154,101,0,7%)'}; border: 1px solid {'rgba(255,196,87,45%)' if dark else 'rgba(154,101,0,35%)'}; border-radius: 9px; }}
    QFrame#parsePauseBanner QLabel {{ background: transparent; border: 0; }}
    QLabel#parsePauseTitle {{ font-weight: 700; color: {'#ffd98a' if dark else '#7a5100'}; }}
    QPushButton#primaryButton {{ background: {accent}; color: {'#102034' if dark else '#ffffff'}; border-color: {accent}; min-width: 85px; }}
    QPushButton#primaryButton:hover {{ background: {'#a1cbff' if dark else '#1351c4'}; }}
    QPushButton#primaryButton:pressed {{ background: {'#6a9ddd' if dark else '#0f419f'}; }}
    QPushButton#signingKeyCancel {{ background: {surface}; color: {ink}; border-color: {line}; }}
    QPushButton#signingKeyCancel:hover {{ background: {hover}; border-color: {accent}; }}
    QPushButton#signingKeyCancel:pressed {{ background: {pressed}; border-color: {accent}; }}
    QPushButton#dangerButton, QPushButton[text="Cancel"], QPushButton[text="Annulla"], QPushButton[text="&Cancel"], QPushButton[text="&Annulla"] {{ background: {'#822c39' if dark else '#be3046'}; color: white; border-color: {'#d66d7e' if dark else '#be3046'}; }}
    QPushButton#dangerButton:hover, QPushButton[text="Cancel"]:hover, QPushButton[text="Annulla"]:hover, QPushButton[text="&Cancel"]:hover, QPushButton[text="&Annulla"]:hover {{ background: {'#a43b4c' if dark else '#a8253a'}; }}
    QPushButton#dangerButton:pressed, QPushButton[text="Cancel"]:pressed, QPushButton[text="Annulla"]:pressed, QPushButton[text="&Cancel"]:pressed, QPushButton[text="&Annulla"]:pressed {{ background: {'#6b2430' if dark else '#8b1e30'}; }}
    QFrame#optionsDrawer QCheckBox {{ spacing: 12px; }}
    QFrame#optionsDrawer QLabel#mutedText {{ color: {muted}; padding-left: 30px; font-size: {font_size}px; }}
    QCheckBox::indicator {{ width: 20px; height: 20px; border-radius: 3px; }}
    QLabel#emptyStateTitle {{ font-size: {font_size+8}px; font-weight: 600; }}
    QLabel#phaseStep {{ color: {muted}; padding: 8px 0; border: 0; }}
    QLabel#phaseBadge {{ color: {muted}; border: 1px solid {muted}; border-radius: 16px; background: {surface}; }}
    QLabel#phaseBadge[active="true"] {{ color: {accent}; border-color: {accent}; }}
    QLabel#phaseBadge[done="true"] {{ color: #ffffff; border-color: {accent}; background: {accent}; }}
    QFrame#phaseConnector {{ color: {line}; }}
    QLabel#phaseStep[active="true"] {{ color: {accent}; border-bottom-color: {accent}; font-weight: 600; }}
    QLineEdit {{ padding: 9px 12px; }}
    QLineEdit#sourceSearch {{ padding: 0px 10px; }}
    QTableWidget {{ gridline-color: {line}; alternate-background-color: {surface}; padding: 0; }}
    QTableWidget::item {{ padding: 10px 12px; border-bottom: 1px solid {line}; }}
    QTableWidget::indicator {{ width: 20px; height: 20px; border: 1px solid {line}; border-radius: 3px; background: {surface}; }}
    QTableWidget::indicator:checked {{ background: {accent}; border-color: {accent}; image: url("{checkmark}"); }}
    QHeaderView::section {{ font-weight: 600; color: {ink}; }}
    QScrollArea#startupScroll {{ border: 0; background: transparent; }}
    QScrollBar:vertical {{ background: {bg}; width: 12px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: {line}; border-radius: 5px; min-height: 32px; }}
    QScrollBar::handle:vertical:hover {{ background: {accent}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QToolButton#windowControl, QToolButton#windowClose {{ padding: 0; border: 0; border-radius: 4px; background: transparent; }}
    QToolButton#windowControl:hover {{ background: {hover}; }}
    QToolButton#windowControl:pressed {{ background: {pressed}; }}
    QToolButton#windowClose:hover {{ background: #fbe7e9; }}
    QToolButton#windowClose:pressed {{ background: #efb8be; }}
    QPushButton#apiKeyAction {{ padding: 0 6px; border: 0; background: transparent; color: {accent}; font-size: {font_size}px; }}
    QPushButton#apiKeyAction:hover {{ background: {hover}; text-decoration: underline; }}
    QPushButton#apiKeyAction:pressed {{ background: {pressed}; }}
    QPushButton#apiKeyAction[checkStatus="success"] {{ background: #dff5e9; color: #167449; }}
    QPushButton#apiKeyAction[checkStatus="error"] {{ background: #fde8e8; color: #b42318; }}
    QComboBox {{ background: {surface}; padding-right: 30px; }}
    QComboBox::drop-down {{ border: 0; width: 30px; background: transparent; }}
    QPushButton#sourceFiltersButton {{ background: transparent; color: {accent}; border: 0; border-radius: 5px; padding: 4px 8px; min-height: 26px; max-height: 26px; }}
    QPushButton#sourceFiltersButton {{ text-align: left; }}
    QPushButton#sourceFiltersButton::menu-indicator {{ image: none; width: 0; }}
    QPushButton#sourceFiltersButton:hover {{ background: {hover}; }}
    QPushButton#sourceFiltersButton:pressed {{ background: {pressed}; }}
    QTextBrowser#sourceDetailText {{ border: 0; background: transparent; padding: 0; }}
    QLabel#phaseStep {{ font-weight: 600; }}
    QFrame#analysisProgressCard {{ background: transparent; border: 0; border-radius: 0; }}
    QFrame#analysisProgressCard QProgressBar {{ border: 0; max-height: 6px; }}
    QFrame#analysisProgressCard QLabel#phaseLabel {{ font-size: {font_size+4}px; font-weight: 600; }}
    QSplitter#atlasSourceSplit::handle:horizontal {{ background: transparent; border: 0; width: 5px; }}
    QSplitter#atlasSourceSplit::handle:horizontal:hover {{ background: {accent}; }}
    QWidget#analysisFooter {{ border-top: 1px solid {line}; }}
    QWidget#analysisFooter QPushButton {{ font-size: {font_size+2}px; min-height: 0; }}
    QPushButton#runtimeContinue {{ background: {surface}; color: {accent}; border-color: {accent}; }}
    QPushButton#runtimeContinue[stopping="true"] {{ color: {'#ff9e99' if dark else '#d53030'}; border-color: {'#b65f62' if dark else '#ef7676'}; }}
    QPushButton#runtimeContinue[stopping="true"]:hover {{ background: {'#472931' if dark else '#fff0ef'}; }}
    QPushButton#runtimeContinue[stopping="true"]:pressed {{ background: {'#66333d' if dark else '#ffdedb'}; }}
    QToolButton#sectionGlyph {{ padding: 0; border: 0; background: transparent; }}
    QLabel#homeSectionTitle {{ font-size: {font_size+3}px; font-weight: 600; }}
    QLabel#dropFormats {{ color: {muted}; background: transparent; font-size: {font_size}px; }}
    QLabel#modelCaption, QCheckBox#aiSummaryEnabled {{ color: {muted}; font-size: {font_size}px; font-weight: 600; }}
    QCheckBox#aiSummaryEnabled {{ spacing: 8px; }}
    QPushButton#advancedOptionsLink {{ background: transparent; color: {accent}; border: 0; padding: 6px 10px; min-height: 0; font-size: {font_size+1}px; }}
    QPushButton#advancedOptionsLink:hover {{ background: {hover}; border: 0; color: {accent}; }}
    QPushButton#advancedOptionsLink:pressed, QPushButton#advancedOptionsLink:checked {{ background: {pressed}; border: 0; color: {accent}; }}
    QPushButton#runStartButton, QPushButton#runResumeButton, QPushButton#runStopButton {{ min-height: 40px; padding: 8px 26px; font-size: {font_size+3}px; }}
    QFrame#optionsDrawer QPushButton#drawerCancel {{ background: {surface}; color: {ink}; border-color: {line}; }}
    QFrame#optionsDrawer QPushButton#drawerCancel:hover {{ background: {hover}; color: {ink}; border-color: {accent}; }}
    QFrame#optionsDrawer QPushButton#drawerCancel:pressed {{ background: {pressed}; color: {ink}; border-color: {accent}; }}
    QFrame#optionsDrawer QLabel#mutedText {{ padding-left: 0; }}
    QFrame#optionsDrawer QLabel#sectionTitle {{ font-size: {font_size+3}px; }}
    QCheckBox[atlasToggle="true"]::indicator {{ width: 28px; height: 16px; border: 0; border-radius: 0; background: transparent; image: url("{toggle('off')}"); }}
    QCheckBox[atlasToggle="true"]::indicator:checked {{ image: url("{toggle('on')}"); }}
    QCheckBox[atlasToggle="true"]::indicator:disabled {{ image: url("{toggle('off', True)}"); }}
    QCheckBox[atlasToggle="true"]::indicator:checked:disabled {{ image: url("{toggle('on', True)}"); }}
    {settings_stylesheet(
        dark=dark, font_size=font_size, ink=ink, muted=muted, line=line, accent=accent,
        hover=hover, pressed=pressed, surface=surface, bg=bg,
    )}
    """
