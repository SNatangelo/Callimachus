# core/gui/guide/privacy_document.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Lay out the unabridged privacy disclosure with the Guide's type scale."""
from __future__ import annotations


def format_privacy_document(QtGui, privacy_browser, source_browser, *, language, dark, font_size):
    """Lay out the unabridged legal text with the Guide's type scale."""
    if privacy_browser is None or source_browser is None:
        return
    expected_path = "privacy-it.md" if language == "it" else "privacy.md"
    source_window = source_browser.window()
    if getattr(source_window, "_current_doc_path", "") != expected_path:
        return

    source_document = source_browser.document()
    document = source_document.clone(privacy_browser)
    privacy_browser.setDocument(document)
    ink = QtGui.QColor("#e6edf6" if dark else "#11183c")
    muted = QtGui.QColor("#9faec4" if dark else "#66769c")
    accent = QtGui.QColor("#7ab4ff" if dark else "#175fe6")
    document.setIndentWidth(font_size * 1.25)
    cursor = QtGui.QTextCursor(document)
    cursor.beginEditBlock()
    block = document.begin()
    while block.isValid():
        fmt = block.blockFormat()
        heading = fmt.headingLevel()
        fmt.setTopMargin(0 if block == document.begin() else 24 if heading else 2)
        fmt.setBottomMargin(14 if heading == 1 else 10 if heading else 8)
        fmt.setLineHeight(130, QtGui.QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cursor.setPosition(block.position())
        cursor.setBlockFormat(fmt)
        font = QtGui.QFont("Segoe UI")
        font.setPixelSize(font_size + (10 if heading == 1 else 4 if heading else 0))
        # Keep links and emphasis intact while matching the Guide palette.
        fragment = block.begin()
        fragments = []
        while not fragment.atEnd():
            item = fragment.fragment()
            if item.isValid():
                fragments.append((item.position(), item.length(), item.charFormat()))
            fragment += 1
        metadata = block.previous().isValid() and block.previous().blockFormat().headingLevel() == 1 and not heading
        for position, length, character in fragments:
            character.clearProperty(QtGui.QTextFormat.Property.FontSizeAdjustment)
            character.clearProperty(QtGui.QTextFormat.Property.FontPointSize)
            character.clearProperty(QtGui.QTextFormat.Property.FontPixelSize)
            character.setFont(font, QtGui.QTextCharFormat.FontPropertiesInheritanceBehavior.FontPropertiesSpecifiedOnly)
            character.setForeground(accent if character.isAnchor() else muted if metadata else ink)
            cursor.setPosition(position)
            cursor.setPosition(position + length, QtGui.QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(character)
        block = block.next()
    cursor.endEditBlock()
    document.setTextWidth(privacy_browser.viewport().width())
