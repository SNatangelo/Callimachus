"""Stylesheet rules of the redesigned Settings page, appended to the Atlante theme."""

from __future__ import annotations


def settings_stylesheet(*, dark, font_size, ink, muted, line, accent, hover, pressed,
                        surface, bg):
    tint = "rgba(122, 180, 255, 0.14)" if dark else "rgba(23, 95, 230, 0.08)"
    success_bg = "rgba(46, 190, 130, 0.18)" if dark else "#dff5e9"
    success_ink = "#7fe0b5" if dark else "#167449"
    danger_bg = "rgba(240, 100, 90, 0.18)" if dark else "#fde8e8"
    danger_ink = "#ff9e99" if dark else "#b42318"
    neutral_bg = "rgba(150, 165, 190, 0.18)" if dark else "#eef2f8"
    small = max(11, font_size)
    return f"""
    QFrame#settingsSection[settingsGrid="true"] {{ border: 0; padding: 0; background: transparent; }}
    QFrame#settingsSection QFrame#settingsHairline {{ background: {line}; border: 0; max-height: 1px; min-height: 1px; }}
    QFrame#settingsSection QWidget#settingLabelBlock, QFrame#settingsSection QWidget#settingControl {{ background: transparent; }}
    QFrame#settingsSection QWidget#settingLabelBlock[searchHighlight="true"], QFrame#settingsSection QWidget#settingControl[searchHighlight="true"] {{ background: {tint}; border-radius: 6px; }}
    QFrame#settingsSection QLabel#sectionTitle {{ background: transparent; color: {ink}; font-size: {font_size + 6}px; font-weight: 700; }}
    QFrame#settingsSection QLineEdit, QFrame#settingsSection QComboBox, QFrame#settingsSection QAbstractSpinBox, QFrame#settingsSection QPushButton {{ padding-top: 5px; padding-bottom: 5px; }}
    QFrame#settingsSection QLabel#settingLabel {{ background: transparent; font-weight: 600; }}
    QFrame#settingsSection QLabel#settingHelpIcon {{ color: {muted}; background: transparent; border: 1px solid {muted}; border-radius: 8px; font-size: {small - 3}px; font-weight: 700; padding: 0; }}
    QFrame#settingsSection QLabel#settingHelpIcon:hover {{ color: {accent}; border-color: {accent}; }}
    QFrame#settingsSection QFrame#settingChip {{ background: {neutral_bg}; border: 0; border-radius: 10px; }}
    QFrame#settingsSection QFrame#settingChip[chipKind="success"] {{ background: {success_bg}; }}
    QFrame#settingsSection QFrame#settingChip[chipKind="danger"] {{ background: {danger_bg}; }}
    QFrame#settingsSection QLabel#settingChipText {{ background: transparent; color: {muted}; font-size: {small - 1}px; font-weight: 600; }}
    QFrame#settingsSection QFrame#settingChip[chipKind="success"] QLabel#settingChipText {{ color: {success_ink}; }}
    QFrame#settingsSection QFrame#settingChip[chipKind="danger"] QLabel#settingChipText {{ color: {danger_ink}; }}
    QFrame#settingsSection QLabel#settingChipGlyph {{ background: transparent; }}
    QPushButton#apiKeyAction[keyRow="true"] {{ background: {surface}; border: 1px solid {line}; border-radius: 6px; color: {ink}; padding: 5px 12px; min-height: 18px; }}
    QPushButton#apiKeyAction[keyRow="true"]:hover {{ background: {hover}; border-color: {accent}; text-decoration: none; }}
    QPushButton#apiKeyAction[keyRow="true"]:disabled {{ color: {muted}; }}
    QToolButton#apiKeyPortal {{ background: {surface}; border: 1px solid {line}; border-radius: 6px; padding: 5px; }}
    QToolButton#apiKeyPortal:hover {{ background: {hover}; border-color: {accent}; }}
    QFrame#settingsTabBar {{ border: 0; border-bottom: 1px solid {line}; background: transparent; }}
    QPushButton#settingsTab {{ background: transparent; border: 0; border-bottom: 2px solid transparent; border-radius: 0; padding: 9px 14px; font-weight: 600; color: {muted}; }}
    QPushButton#settingsTab:hover {{ background: {hover}; color: {ink}; border-color: transparent; }}
    QPushButton#settingsTab:checked {{ background: transparent; color: {accent}; border-bottom: 2px solid {accent}; }}
    QPushButton#settingsTab[compactTab="true"] {{ padding: 9px 12px; }}
    QFrame#settingsSaveBar {{ background: {tint}; border: 0; border-top: 1px solid {accent}; border-radius: 0; padding: 0; }}
    QFrame#settingsSaveBar QLabel#settingsUnsavedLabel {{ background: transparent; color: {ink}; font-weight: 600; }}
    """
