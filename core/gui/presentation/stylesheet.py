# core/gui/presentation/stylesheet.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Qt-free stylesheet builders for the optional desktop shell."""
from __future__ import annotations

from pathlib import Path


_LOCALE_DIR = Path(__file__).parents[1] / "assets" / "locales"


def _stylesheet(*, dark: bool, font_size: int = 13) -> str:
    background, text, surface, accent, border, blue = (
        ("#1b1f24", "#edf3ff", "#101722", "#1f2b3d", "#364152", "#7aa7e8") if dark
        else ("#f5f7fb", "#18202a", "#ffffff", "#eaf2ff", "#cbd5e1", "#2457a6")
    )
    muted = "#c9d6e8" if dark else "#526579"
    arrow_dir = (_LOCALE_DIR.parent).as_posix()
    progress_text = "#f3f7ff" if dark else "#18202a"
    progress_fill = "#315a91" if dark else "#a7cdf9"
    progress_error_text = "#ffe7e9" if dark else "#701523"
    progress_error_fill = "#843341" if dark else "#f4adb7"
    progress_warning_text = "#ffe2a3" if dark else "#714d00"
    progress_warning_fill = "#94702d" if dark else "#e6b645"
    warning_background = "#3a2b16" if dark else "#fff7df"
    warning_border = "#a77c2e" if dark else "#d5a437"
    progress_warning_background = "#332613" if dark else "#fff1c2"
    history_blue = "#7ab4ff" if dark else "#175fe6"
    history_primary = "#286fc4" if dark else history_blue
    history_primary_hover = "#347fd7" if dark else "#1455cf"
    history_disabled = "#202833" if dark else "#f1f3f7"
    return f"""
        QWidget {{ background: {background}; color: {text}; font-family: 'Segoe UI', sans-serif; font-size: {font_size}px; }}
        QLabel#settingsDescription {{ color: {muted}; background: transparent; }}
        QPlainTextEdit#commandsOutput {{ font-size: {max(15, font_size + 2)}px; }}
        #brandHeader, #card, #phaseLabel, #settingsSection {{ background: {surface}; border: 1px solid {border}; border-radius: 10px; padding: 8px; }}
        #brandHeader QLabel, #settingsSection QWidget, #settingsSection QLabel {{ background: transparent; }}
        QLabel#settingHelpIcon {{ color: {blue}; background: {accent}; border: 1px solid {blue}; border-radius: 11px; font-size: 12px; font-weight: 700; padding: 0; }}
        QLabel#settingHelpIcon:hover {{ background: {'#294365' if dark else '#d6e7ff'}; border-color: {'#a8d1ff' if dark else '#174a8b'}; }}
        QFrame#brandLogoTile {{ background-color: #ffffff; border: 1px solid #d5dce8; border-radius: 8px; }}
        QFrame#brandLogoTile QLabel {{ background-color: #ffffff; }}
        QFrame#loadingSkeletonBar {{ background: transparent; border: 0; }}
        QFrame#libraryImportSkeletonBar {{ background: {'#40516b' if dark else '#d7e2f1'}; border: 0; border-radius: 4px; }}
        QWidget#libraryLoadingCell {{ background: transparent; }}
        #paperDropArea {{ border: 2px dashed {blue}; border-radius: 8px; min-height: 52px; padding: 6px; }}
        #llmStatus {{ background: {accent}; border: 1px solid {border}; border-radius: 7px; padding: 7px; }}
        #phaseLabel {{ font-weight: 600; }}
        #phaseLabel[error="true"] {{ background: {'#3b1d24' if dark else '#fff0f0'}; color: {'#ffb8bd' if dark else '#9f1828'}; border: 1px solid {'#d66a75' if dark else '#d93b4d'}; }}
        #phaseLabel[warning="true"] {{ background: {warning_background}; color: {progress_warning_text}; border: 1px solid {warning_border}; }}
        #currentActivity {{ color: {text}; background: transparent; padding: 2px 1px; min-height: 20px; }}
        #currentActivity[error="true"], #phaseProgressPercent[error="true"] {{ color: {'#ffb8bd' if dark else '#9f1828'}; font-weight: 600; }}
        #currentActivity[warning="true"], #phaseProgressPercent[warning="true"] {{ color: {progress_warning_text}; font-weight: 600; }}
        #phaseProgressPercent {{ color: {muted}; font-size: {max(11, font_size - 1)}px; font-weight: 600; }}
        #cooldownStatus {{ color: {'#c8ddff' if dark else '#153b76'}; background: {'#1c314d' if dark else '#edf4ff'}; border: 1px solid {'#5f90d0' if dark else '#9bbde9'}; border-radius: 8px; padding: 6px 8px; }}
        QTableWidget, QPlainTextEdit, QTextBrowser, QLineEdit, QComboBox, QListWidget, QTreeWidget, QSpinBox {{ background: {surface}; border: 1px solid {border}; border-radius: 7px; padding: 5px; }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 2px solid {blue}; }}
        QLineEdit[unconfigured="true"], QComboBox[unconfigured="true"], QSpinBox[unconfigured="true"] {{ background: transparent; }}
        QComboBox::drop-down, QSpinBox::up-button, QSpinBox::down-button {{ border: 0; background: {accent}; width: 22px; border-radius: 5px; }}
        QComboBox::down-arrow {{ image: url({arrow_dir}/chevron-down.svg); width: 10px; height: 6px; }}
        QSpinBox::up-arrow {{ image: url({arrow_dir}/chevron-up.svg); width: 9px; height: 5px; }}
        QSpinBox::down-arrow {{ image: url({arrow_dir}/chevron-down.svg); width: 9px; height: 5px; }}
        QComboBox QAbstractItemView {{ background: {surface}; color: {text}; border: 1px solid {border}; selection-background-color: {blue}; selection-color: white; outline: 0; }}
        QComboBox QAbstractItemView::item:disabled {{ color: #8795a8; }}
        QMenu#libraryImportMenu {{ background: {surface}; color: {text}; border: 1px solid {border}; border-radius: 8px; padding: 6px; font-size: {max(14, font_size + 1)}px; }}
        QMenu#libraryImportMenu::item {{ padding: 8px 14px; margin: 2px 4px; min-width: 184px; min-height: 20px; border-radius: 5px; background: transparent; }}
        QMenu#libraryImportMenu::item:selected {{ background: {blue}; color: {'#101722' if dark else '#ffffff'}; }}
        QMenu#libraryImportMenu::item:disabled {{ color: #8795a8; }}
        QProgressBar#libraryImportProgressBar {{ background: {accent}; color: {text}; border: 1px solid {border}; border-radius: 7px; min-height: 22px; text-align: center; }}
        QProgressBar#libraryImportProgressBar::chunk {{ background: {'#315a91' if dark else '#a7cdf9'}; border-radius: 6px; }}
        QCheckBox {{ spacing: 8px; background: transparent; }}
        QCheckBox::indicator, QTableWidget#libraryReviewTable::indicator {{ width: 17px; height: 17px; border: 1px solid {border}; border-radius: 5px; background: {surface}; }}
        QCheckBox::indicator:hover, QTableWidget#libraryReviewTable::indicator:hover {{ border-color: {blue}; }}
        QCheckBox::indicator:checked, QTableWidget#libraryReviewTable::indicator:checked {{ background: {blue}; border-color: {blue}; image: url({arrow_dir}/checkmark.svg); }}
        QCheckBox::indicator:indeterminate, QTableWidget#libraryReviewTable::indicator:indeterminate {{ background: {blue}; border-color: {blue}; }}
        QTableWidget {{ gridline-color: {border}; alternate-background-color: {accent}; }}
        QHeaderView::section {{ background: {accent}; border: 0; border-bottom: 1px solid {border}; padding: 6px; font-weight: 600; }}
        QListWidget#settingsSearchResults {{ border: 1px solid {border}; border-radius: 8px; outline: 0; }}
        QListWidget#settingsSearchResults::item {{ padding: 6px 8px; border-bottom: 1px solid {border}; }}
        QListWidget#settingsSearchResults::item:selected {{ background: {blue}; color: white; }}
        QPushButton {{ background: {accent}; border: 1px solid {border}; border-radius: 7px; padding: 7px 10px; font-weight: 600; }}
        QPushButton:hover {{ border-color: {blue}; }} QPushButton:checked, #primaryButton {{ background: {blue}; color: white; border-color: {blue}; }}
        QSplitter::handle:horizontal {{ background: transparent; border-left: 1px solid {border}; width: 5px; }}
        QSplitter::handle:horizontal:hover {{ background: {accent}; border-left-color: {history_blue}; }}
        QPushButton#historyResumeButton, QPushButton#historyParseReviewButton, QPushButton#historyRegenerateReport, QPushButton#historyVerifyForkButton, QPushButton#historyReportFolder, QPushButton#historyExportReportButton {{ color: {history_blue}; background: {surface}; border: 1px solid {history_blue}; }}
        QPushButton#historyResumeButton:hover, QPushButton#historyParseReviewButton:hover, QPushButton#historyRegenerateReport:hover, QPushButton#historyVerifyForkButton:hover, QPushButton#historyReportFolder:hover, QPushButton#historyExportReportButton:hover {{ background: {accent}; border-color: {history_blue}; }}
        QPushButton#historyResumeButton:disabled, QPushButton#historyParseReviewButton:disabled, QPushButton#historyRegenerateReport:disabled, QPushButton#historyVerifyForkButton:disabled, QPushButton#historyReportFolder:disabled, QPushButton#historyExportReportButton:disabled {{ color: #8795a8; background: {history_disabled}; border-color: {border}; }}
        QPushButton#historyOpenReport[primaryAction="true"] {{ color: #ffffff; background: {history_primary}; border-color: {history_primary}; }}
        QPushButton#historyOpenReport[primaryAction="true"]:hover {{ color: #ffffff; background: {history_primary_hover}; border-color: {history_primary_hover}; }}
        QPushButton#historyOpenReport[primaryAction="true"]:disabled {{ color: #8795a8; background: {history_disabled}; border-color: {border}; }}
        QPushButton#juryModelsCheck[providerCheckState="success"], QPushButton#juryConfigureCli[providerCheckState="success"] {{ color: {'#a5f3c5' if dark else '#14532d'}; background: {'#174d35' if dark else '#dcfce7'}; border-color: {'#63d98a' if dark else '#187343'}; }}
        QPushButton#juryModelsCheck[providerCheckState="error"], QPushButton#juryConfigureCli[providerCheckState="error"] {{ color: {'#ffd0cc' if dark else '#8a1c13'}; background: {'#641d1d' if dark else '#fee4e2'}; border-color: {'#ff746c' if dark else '#b42318'}; }}
        QTreeWidget#llmChoices {{ alternate-background-color: {accent}; }}
        QTreeWidget#llmChoices::item {{ min-height: 28px; padding: 3px; }}
        QTreeWidget#llmChoices::item:hover {{ background: {accent}; }}
        QTreeWidget#llmChoices::item:selected {{ background: {blue}; color: white; }}
        #primaryButton:hover {{ background: {'#99bfff' if dark else '#1b4a93'}; border-color: {'#99bfff' if dark else '#1b4a93'}; color: white; }}
        #primaryButton:pressed {{ background: {'#5f90d0' if dark else '#153b76'}; border-color: {'#5f90d0' if dark else '#153b76'}; color: white; padding: 8px 10px 6px; }}
        #runStartButton {{ background: #16803a; color: white; border-color: #16803a; }}
        #runStartButton:hover {{ background: #126b31; border-color: #126b31; }}
        #runStopButton {{ background: #b52b36; color: white; border-color: #b52b36; }}
        #runStopButton:hover {{ background: #94222c; border-color: #94222c; }}
        #exportReportButton {{ background: {'#174b49' if dark else '#d7f2ee'}; color: {'#d8faf4' if dark else '#075d55'}; border-color: {'#3b9288' if dark else '#69b8ac'}; }}
        #exportReportButton:hover {{ background: {'#24645f' if dark else '#bce7df'}; border-color: {'#62bcae' if dark else '#298e80'}; }}
        #exportReportButton:disabled {{ background: {background}; color: #8795a8; border-color: {border}; }}
        #phaseProgress {{ min-height: 8px; max-height: 8px; border: 0; border-radius: 4px; background: {accent}; color: {progress_text}; text-align: center; font-size: {max(10, font_size - 2)}px; }}
        #phaseProgress::chunk {{ border-radius: 6px; background: {progress_fill}; }}
        #phaseProgress[error="true"] {{ background: {'#3b1d24' if dark else '#ffe5e8'}; color: {progress_error_text}; }}
        #phaseProgress[error="true"]::chunk {{ background: {progress_error_fill}; }}
        #phaseProgress[warning="true"] {{ background: {progress_warning_background}; color: {progress_warning_text}; }}
        #phaseProgress[warning="true"]::chunk {{ background: {progress_warning_fill}; }}
        QPushButton:focus, QToolButton:focus {{ border: 2px solid {blue}; outline: 0; }}
        QPushButton:disabled {{ color: #8795a8; background: {background}; }}
        QToolButton {{ background: {accent}; border: 1px solid {border}; border-radius: 7px; padding: 5px 7px; font-weight: 700; }}
        QToolButton:hover {{ border-color: {blue}; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
        QScrollBar::handle:vertical {{ background: {border}; border-radius: 5px; min-height: 24px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
        QScrollBar::handle:horizontal {{ background: {border}; border-radius: 5px; min-width: 24px; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        #settingNote {{ color: #64748b; font-size: {max(11, font_size - 1)}px; background: transparent; }}
        #historyActions {{ border: 0; background: transparent; }}
        #sectionTitle {{ font-size: 16px; font-weight: 700; }}
        #settingsFooter {{ background: {surface}; border: 1px solid {border}; border-radius: 9px; }}
        QTreeWidget#documentationOutline {{ border: 0; border-right: 1px solid {border}; border-radius: 0; padding: 8px; background: {background}; font-size: {max(12, font_size)}px; }}
        QTreeWidget#documentationOutline::item {{ padding: 7px 8px; margin: 1px 0; border-radius: 6px; }}
        QTreeWidget#documentationOutline::item:hover {{ background: {accent}; }}
        QTreeWidget#documentationOutline::item:selected {{ background: {blue}; color: white; font-weight: 600; }}
    """


def _documentation_css(*, dark: bool, font_size: int) -> str:
    body, heading, code, code_border, link, quote = (
        ("#edf3ff", "#ffffff", "#111827", "#3b4759", "#8db8ff", "#c9d6e8") if dark
        else ("#18202a", "#0f2746", "#eef4fc", "#cbd5e1", "#2457a6", "#526579")
    )
    return f"""
        body {{ color: {body}; font-family: 'Segoe UI', sans-serif; font-size: {max(14, font_size + 1)}px; line-height: 1.55; }}
        p {{ margin: 0 0 12px; }}
        ul, ol {{ margin: 6px 0 14px 22px; }}
        li {{ margin: 4px 0; }}
        h1 {{ color: {heading}; font-size: {max(23, font_size + 9)}px; margin: 14px 0 10px; }}
        h2 {{ color: {heading}; font-size: {max(19, font_size + 6)}px; margin: 22px 0 8px; }}
        h3 {{ color: {heading}; font-size: {max(16, font_size + 3)}px; margin: 18px 0 6px; }}
        a {{ color: {link}; font-weight: 600; text-decoration: none; }}
        code {{ background: {code}; color: {body}; border: 1px solid {code_border}; border-radius: 4px; font-family: Consolas, monospace; padding: 2px 4px; }}
        pre {{ background: {code}; color: {body}; border: 1px solid {code_border}; border-radius: 8px; font-family: Consolas, monospace; padding: 12px; margin: 14px 0; white-space: pre-wrap; }}
        blockquote {{ color: {quote}; border-left: 3px solid {link}; padding-left: 10px; }}
    """
