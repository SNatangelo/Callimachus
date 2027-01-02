# core/report/private_data.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Keep the user's contact email and API keys out of every report."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

from core.parse.word_lists import any_of, record_list, word_list

_LISTS = Path(__file__).resolve().parent / "config"
REMOVED = "[removed]"
_VALUE = r"(?!\[removed\])(?:(?!%26)[^&#\s\"'<>`)\]\\])+"
# Also when the address is itself written inside another one.
_PRIVATE_PARAMETERS = [re.compile(
    r"(?i)((?:[?&#]|&amp;|\\u0026|%3F|%26)(?:"
    + any_of(word_list("private_parameters", "anywhere", _LISTS)) + r")(?:=|%3D))" + _VALUE
)] + [re.compile(
    r"(?i)(https?://(?:[\w-]+\.)*" + re.escape(rule["host"]) + r"/[^\s\"'<>`]{0,2000}?[?&](?:"
    + any_of(rule["parameters"]) + r")=)" + _VALUE
) for rule in record_list(
    "private_parameters", "only_on_hosts", ("host", "parameters"), _LISTS)]
_SHORTEST_KEY = 16


def remove_private_data(value: Any, contact_email: str | None = None) -> Any:
    """Return ``value`` with credentials in addresses and the contact email removed.

    The result depends only on its arguments, never on the environment: a gate
    renders the report again and must obtain the same bytes.
    """
    email = (contact_email or "").strip()
    pattern = re.compile(
        rf"(?i)(?<![\w.+-])(?:{re.escape(email)}|{re.escape(quote(email, safe=''))})(?![\w-])"
    ) if "@" in email else None

    def clean(item: Any) -> Any:
        if isinstance(item, str):
            for parameter in _PRIVATE_PARAMETERS:
                item = parameter.sub(rf"\1{REMOVED}", item)
            return pattern.sub(REMOVED, item) if pattern else item
        if isinstance(item, Mapping):
            return {key: clean(part) for key, part in item.items()}
        if isinstance(item, list):
            return [clean(part) for part in item]
        if type(item) is tuple:
            return tuple(clean(part) for part in item)
        return item

    return clean(value)


def reject_saved_keys(text: str, environ: Mapping[str, str] | None = None) -> None:
    """Refuse to write a report that still contains the value of a configured key."""
    from core.app.settings.credentials import is_secret_setting

    text = text.replace("\\", "").lower()  # Markdown writes "_" as "\_"
    found = {
        name
        for name, setting in (os.environ if environ is None else environ).items()
        # A second key of the same service is saved as NAME_2.
        if is_secret_setting(re.sub(r"_\d+$", "", name))
        for value in re.split(r"[\s,;]+", setting)
        # A short or plain word is a placeholder, and could occur in any text.
        if len(value) >= _SHORTEST_KEY
        and re.search(r"\d", value) and re.search(r"[A-Za-z]", value)
        and (value.lower() in text or quote(value, safe="").lower() in text)
    }
    if found:
        raise ValueError(
            "the report was not written because it would contain the value of "
            + ", ".join(sorted(found))
        )
