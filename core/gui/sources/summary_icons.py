# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Themed atlante icons, read-field rows and done-state icon rows for the source summary."""
from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from html import escape
from importlib import import_module
from typing import Any
import base64
import re

from core.gui.sources.outcomes import OUTCOME_ICONS


def _summary_html_module():
    """Resolve the facade at call time so tests that patch its asset root stay effective."""
    return import_module("core.gui.sources.summary_html")


# Field label key -> atlante asset; a missing asset only drops the icon.
_READ_FIELD_ICONS = {
    "summary_read_title": "file",
    "summary_read_authors": "user",
    "summary_read_journal": "books-group",
    "summary_read_year": "calendar",
    "summary_read_volume_issue": "library",
    "summary_read_pages": "pages",
    "summary_read_doi": "link",
}
_RESOLVE_STATE_ICONS = {
    "identified": "check", "queued": "history", "not_identified": "alert",
}
_FETCH_STATE_ICONS = {
    "fulltext": "check", "abstract": "pages", "queued": "history",
    "to_provide": "alert", "none": "alert",
}


@lru_cache(maxsize=None)
def _themed_icon_data_uri(name: str, color: str) -> str:
    """Return a coloured atlante SVG as a data URI, or "" when unavailable."""
    try:
        svg = (_summary_html_module()._ATLANTE_ASSETS / f"{name}.svg").read_text(encoding="utf-8")
    except OSError:
        return ""
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.DOTALL).strip()
    svg = svg.replace("currentColor", color)
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def _read_fields_table(rows: list[str]) -> str:
    """Stack the label/value rows of one card."""
    return "<div class='read-fields'>" + "".join(rows) + "</div>"


def _read_label_width(labels: list[str], small: int) -> int:
    """Pixel width that fits the longest icon + label at the small font."""
    longest = max((len(label) for label in labels), default=0)
    return int(longest * small * 0.56) + small + 16


def summary_label_tab_width(text: Mapping[str, str], font_size: int) -> int:
    """Tab stop the summary view must use so field values line up.

    Each field row is one paragraph, "label<TAB>value": the first line of the
    value starts at this tab stop in every card, while a long value wraps back
    to the left edge, under the label, instead of in a narrow column.
    """
    small = max(12, font_size - 3)
    return _read_label_width(
        [text[key] for key in _READ_FIELD_ICONS]
        + [text["summary_fetch_type"], text["summary_fetch_origin"]],
        small,
    )


def _read_field_row(icon_html: str, label: str, value_html: str) -> str:
    # Non-breaking spaces keep a multi-word label ("Volume · Numero") whole.
    return (
        "<p class='read-row' style='white-space: pre-wrap; margin: 0 0 6px'>"
        "<span class='read-label'>" + icon_html
        + escape(label).replace(" ", "&nbsp;") + "</span>\t"
        "<span class='read-value'>" + value_html + "</span></p>"
    )


def _inline_icon_html(name: str, color: str, size: int) -> str:
    uri = _themed_icon_data_uri(name, color)
    if not uri:
        return ""
    return (
        f"<img src='{uri}' width='{size}' height='{size}' "
        "style='vertical-align: middle'>&nbsp;"
    )


_DONE_OUTCOME_LABEL_KEYS = {
    outcome: f"source_outcome_{outcome}" for outcome in OUTCOME_ICONS if outcome
}
_DONE_CAUSE_GROUP_KEYS = {
    "mechanical": "mechanical",
    "infrastructure": "infrastructure",
    "semantic": "semantic",
    "deterministic_guard": "guard",
}


def _terminal_cause_group(cause: Any) -> str | None:
    """Return the done_cause_* suffix for a terminal cause, or None if unclassified."""
    from core.report.rollup import terminal_failure_dimension

    raw = str(cause or "").strip()
    if not raw:
        return None
    if raw.startswith(("jury1_technical", "jury2_technical")):
        return "technical"
    return _DONE_CAUSE_GROUP_KEYS.get(terminal_failure_dimension(raw))


def _done_img(name: str, color: str, size: int) -> str:
    uri = _themed_icon_data_uri(name, color)
    return f"<img src='{uri}' width='{size}' height='{size}'>" if uri else ""


def _done_icon_row(icon_html: str, body_html: str, size: int, bottom: int) -> str:
    """One flat row: icon beside text, without a box or border."""
    return (
        "<table width='100%' border='0' cellspacing='0' cellpadding='0' "
        f"style='margin-top: 0px; margin-bottom: {bottom}px'><tr>"
        f"<td width='{size + 10}' valign='top'>{icon_html}</td>"
        f"<td valign='top'>{body_html}</td></tr></table>"
    )
