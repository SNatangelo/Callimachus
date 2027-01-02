# core/gui/presentation/standard_web_gate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Keep the 'Standard web' accuracy regime unselectable while no web-search key is set."""
from __future__ import annotations

import os

_REGIME = "standard_web"
_FALLBACK = "standard"


class StandardWebGate:
    """Enables the standard_web mode controls only when a Tavily or Mojeek key is configured."""

    def __init__(self, window, combo, text):
        self.window = window
        self.combo = combo
        self.text = text

    def key_configured(self, updates=None) -> bool:
        """The loaded settings inventory is authoritative; until it holds the key rows, the environment.

        ``updates`` are settings about to be saved: they win over what is stored.
        """
        from core.search.keys import WEB_SEARCH_KEY_ENVS, web_search_key_configured
        rows = [row for row in getattr(self.window, "_settings_rows", ())
                if row.get("name") in WEB_SEARCH_KEY_ENVS]
        values = ({str(row["name"]): "x" for row in rows if row.get("configured")}
                  if rows else dict(os.environ))
        return web_search_key_configured({**values, **(updates or {})})

    def refusal(self, updates) -> str | None:
        """Why saving ``updates`` must be refused, or None."""
        if updates.get("CITATION_VERIFIER_ACCURACY") != _REGIME or self.key_configured(updates):
            return None
        return self.text["mode_standard_web_needs_key"]

    def gate_choice(self, combo) -> bool:
        """Enable the Standard web entry of ``combo`` only with a key; return whether it is."""
        from PySide6 import QtCore
        available = self.key_configured()
        index = combo.findData(_REGIME)
        item = combo.model().item(index)
        flags = item.flags()
        item.setFlags(flags | QtCore.Qt.ItemFlag.ItemIsEnabled if available
                      else flags & ~QtCore.Qt.ItemFlag.ItemIsEnabled)
        tip = self.text["mode_standard_web_tip" if available else "mode_standard_web_needs_key"]
        combo.setItemData(index, tip, QtCore.Qt.ItemDataRole.ToolTipRole)
        return available

    def refresh(self) -> None:
        available = self.gate_choice(self.combo)
        button = self.window.mode_buttons[_REGIME]
        button.setEnabled(available)
        button.setToolTip(self.text["mode_standard_web_tip" if available else "mode_standard_web_needs_key"])
        if not available:
            self._leave_regime()

    def _leave_regime(self) -> None:
        """Never leave the unavailable regime selected, and say so where the user can see it."""
        buttons = self.window.mode_buttons
        if not (buttons[_REGIME].isChecked() or self.combo.currentData() == _REGIME):
            return
        buttons[_FALLBACK].setChecked(True)
        self.combo.setCurrentIndex(max(0, self.combo.findData(_FALLBACK)))
        self.window.statusBar().showMessage(self.text["mode_standard_web_needs_key"], 15000)


def install_standard_web_gate(window, combo, text) -> StandardWebGate:
    gate = StandardWebGate(window, combo, text)
    window._standard_web_gate = gate
    gate.refresh()
    return gate
