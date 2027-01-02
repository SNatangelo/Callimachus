# core/gui/settings/preferences.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Qt-free preference and secret-name helpers for the desktop shell."""
from __future__ import annotations

import json
from typing import Any


_LLM_ROLE_PREFERENCE_KEY = "llm_role_selection"
_SECRET_SUFFIXES = (
    "_API_KEY", "_API_TOKEN", "_AUTH_TOKEN", "_ACCESS_TOKEN",
    "_SECRET", "_PASSWORD", "_CREDENTIAL",
)
_SECRET_NAMES = {"CITATION_VERIFIER_SIGNING_KEY"}


def read_llm_role_preferences() -> dict[str, set[str]] | None:
    """Read the desktop's persisted Jury selectors."""
    from PySide6.QtCore import QSettings

    settings = QSettings("Callimachus", "Callimachus")
    if not settings.contains(_LLM_ROLE_PREFERENCE_KEY):
        return None
    raw = settings.value(_LLM_ROLE_PREFERENCE_KEY)
    if not isinstance(raw, str):
        raise ValueError("stored role preference is not JSON text")
    data = json.loads(raw)
    if type(data) is not dict or set(data) != {"jury1", "jury2"}:
        raise ValueError("stored role preference has invalid roles")
    for selectors in data.values():
        if type(selectors) is not list or any(
            type(selector) is not str or not selector for selector in selectors
        ):
            raise ValueError("stored role preference has invalid selectors")
    return {role: set(selectors) for role, selectors in data.items()}


def _load_language_preference() -> str | None:
    """Keep GUI preferences outside the pipeline environment boundary."""
    try:
        from PySide6.QtCore import QSettings
        value = QSettings("Callimachus", "Callimachus").value("language")
        return str(value) if value in {"en", "it"} else None
    except ModuleNotFoundError:
        return None



def install_qt_translations(language: str) -> None:
    """Translate Qt's own dialog buttons (Yes, Cancel, ...) into the interface language."""
    from PySide6 import QtCore, QtWidgets
    app = QtWidgets.QApplication.instance()
    if app is None or getattr(app, "_callimachus_qt_translator_language", None) == language:
        return
    previous = getattr(app, "_callimachus_qt_translator", None)
    if previous is not None:
        app.removeTranslator(previous)
        app._callimachus_qt_translator = None
    app._callimachus_qt_translator_language = language
    if language == "en":
        return
    translator = QtCore.QTranslator(app)
    directory = QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load(f"qtbase_{language}", directory):
        app.installTranslator(translator)
        app._callimachus_qt_translator = translator


def _save_language_preference(language: str) -> None:
    if language not in {"en", "it"}:
        return
    try:
        from PySide6.QtCore import QSettings
        QSettings("Callimachus", "Callimachus").setValue("language", language)
    except ModuleNotFoundError:
        return


def _masked_setting(key: str, value: Any) -> str:
    if _is_secret_setting_name(key):
        return "••••••••" if value else ""
    return str(value)


def _is_secret_setting_name(name: str) -> bool:
    upper = name.upper()
    return upper in _SECRET_NAMES or upper.endswith(_SECRET_SUFFIXES)
