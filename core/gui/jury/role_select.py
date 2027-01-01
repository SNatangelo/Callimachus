# core/gui/jury/role_select.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Home role selects: a chosen model shown as provider icon + display name."""
from __future__ import annotations

from .catalog import _provider_label, canonical_provider


def present_selector(window, selector: str) -> tuple[str, object] | None:
    """Return ``("ChatGPT · model", provider icon)`` for a selector, else ``None``."""
    chooser = getattr(window, "_atlante_jury_chooser", None)
    backend, _, model = str(selector or "").partition(":")
    if chooser is None or not backend:
        return None
    provider = canonical_provider(backend)
    return (
        f"{_provider_label(window, provider)} · {model or selector}",
        chooser._provider_icon(provider),
    )


def show_selection(window, button, selector: str, fallback_text: str) -> str:
    """Set the select's icon (none when empty) and return its display text."""
    from PySide6 import QtCore, QtGui

    presented = present_selector(window, selector) if selector else None
    # The theme refresh recolours only buttons carrying ``atlasIcon``; provider
    # icons are redrawn by the model refresh instead.
    button.setProperty("atlasIcon", None)
    button.setIconSize(QtCore.QSize(22, 22))
    button.setIcon(presented[1] if presented else QtGui.QIcon())
    return presented[0] if presented else fallback_text


def show_stacked_selection(window, button, role: str) -> str | None:
    """Several models for one role: draw the role cards' overlapping provider
    logos on the select and return the cards' model-names text, else ``None``."""
    from PySide6 import QtCore, QtGui

    from .role_cards import distinct_providers, logo_slots, logo_stack_pixmap, names_text, role_models

    chooser = getattr(window, "_atlante_jury_chooser", None)
    models = role_models(chooser, role) if chooser is not None else []
    if len(models) < 2:
        return None
    palette = chooser._palette()
    pixmap = logo_stack_pixmap(chooser, logo_slots(distinct_providers(models)), palette, palette["accent"])
    ratio = max(1.0, pixmap.devicePixelRatioF())
    button.setProperty("atlasIcon", None)
    button.setIconSize(QtCore.QSize(round(pixmap.width() / ratio), round(pixmap.height() / ratio)))
    button.setIcon(QtGui.QIcon(pixmap))
    return names_text(models)
