# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source detail HTML presentation independent of Qt and window lifecycle."""
from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from functools import lru_cache
from html import escape
from pathlib import Path
import re
from typing import Any, NamedTuple
from urllib.parse import quote, unquote, urlsplit

from core.gui.sources.outcomes import OUTCOME_ICONS, outcome_color

# Presentation moved to sibling modules; every name stays importable from here.
from core.gui.sources.summary_icons import (
    _READ_FIELD_ICONS,
    _RESOLVE_STATE_ICONS,
    _FETCH_STATE_ICONS,
    _themed_icon_data_uri,
    _read_fields_table,
    _read_label_width,
    summary_label_tab_width,
    _read_field_row,
    _inline_icon_html,
    _DONE_OUTCOME_LABEL_KEYS,
    _DONE_CAUSE_GROUP_KEYS,
    _terminal_cause_group,
    _done_img,
    _done_icon_row,
)
from core.gui.sources.summary_text import (
    _fetch_text_state,
    _best_source_label,
    _source_evidence_html,
    _source_summary_title,
    _normalized_doi,
    _registered_doi_url,
)
from core.gui.sources.summary_parse_only import (
    _PARSE_REVIEW_KIND_LABEL_KEYS,
    _source_is_parse_only,
    _parse_only_plain,
    _parse_only_source_summary_html,
    _retrieved_text_section_html,
    next_steps_html,
)
from core.gui.sources.summary_edition_cards import (
    _title_discrepancy_html,
    _same_edition_title_html,
    _selected_record_comparison_html,
)
from core.gui.sources.summary_venue_cards import (
    _venue_integrity_html,
    _publication_year_integrity_html,
    _published_edition_html,
    _proceedings_venue_html,
    _cited_venue_unverified,
)
from core.gui.sources.summary_sections import (
    _value,
    _identity_section_html,
    _resolution_rows,
    _fetch_rows,
    _source_identity_confirmation_label,
    _technical_details_html,
)
from core.gui.sources.summary_verdicts import _claims_html
from core.gui.sources.summary_jury_diagnostics import (
    _JURY1_DIAGNOSTIC_ROLES,
    _JURY1_DIAGNOSTIC_GAPS,
    _Jury1Diagnostics,
    _jury1_badge_html,
    _jury1_diagnostics_html,
)


_ATLANTE_ASSETS = Path(__file__).resolve().parent.parent / "assets" / "atlante"


def _source_summary_html(
    row: Mapping[str, Any], text: Mapping[str, str], *, dark: bool,
    font_size: int = 16, include_title: bool = True, compact_metadata: bool = False,
    run_phase: str | None = None,
) -> str:
    """Render a readable source summary without exposing the raw snapshot payload."""
    foreground, muted, border = (
        ("#e6edf6", "#9faec4", "#34455b") if dark
        else ("#11183c", "#66769c", "#d1def2")
    )
    details = row.get("details") if isinstance(row.get("details"), Mapping) else {}
    parsed = details.get("parsed") if isinstance(details.get("parsed"), Mapping) else {}
    resolved = details.get("resolved") if isinstance(details.get("resolved"), Mapping) else {}
    fetched = details.get("fetch") if isinstance(details.get("fetch"), Mapping) else {}
    pairs = details.get("verification_pairs") if isinstance(details.get("verification_pairs"), list) else []
    live_pre_verify = run_phase in {"parse", "resolve", "fetch"}
    if _source_is_parse_only(
        details, allow_resolved=live_pre_verify, allow_fetched=run_phase == "fetch",
    ):
        return _parse_only_source_summary_html(
            row, text, details, dark=dark, font_size=font_size,
            include_title=include_title, run_phase=run_phase,
        )

    big_size = max(16, font_size + 2)
    small_size = max(12, font_size - 2)
    accent = "#7ab4ff" if dark else "#175fe6"
    title = _source_summary_title(row, text)
    claim_content, technical_pair_rows = _claims_html(
        row, pairs, text, dark=dark, muted=muted, accent=accent,
        big_size=big_size, small_size=small_size,
    )
    resolution_rows = _resolution_rows(resolved, text)
    fetch_rows = _fetch_rows(fetched, text)
    technical_details = _technical_details_html(
        row, text, resolution_rows, fetch_rows, technical_pair_rows,
        compact_metadata=compact_metadata,
    )
    heading = f"<h1>{_value(title, text)}</h1>" if include_title else ""
    fetched_state = _fetch_text_state(
        fetched.get("tier"), bool(fetched.get("pending_tasks")),
        fetched.get("current_text_availability"),
    )
    retrieved_text_section = (
        _retrieved_text_section_html(
            fetched, fetched_state, text, muted=muted, accent=accent, small=small_size,
            read=set(details.get("texts_read") or ()),
        )
        if fetched_state in {"fulltext", "abstract"} else ""
    )
    identity_section = _identity_section_html(
        row, parsed, resolved, text, title=title, compact_metadata=compact_metadata,
        icon_color=muted, icon_size=max(12, font_size - 3),
    )
    stylesheet = _summary_stylesheet(
        font_size=font_size, small_size=small_size, foreground=foreground,
        muted=muted, border=border, accent=accent,
    )
    return f"""
        <html><head><style>
{stylesheet}
        </style></head><body>
        {heading}
        {next_steps_html(details, text, accent=accent)}
        {claim_content}
        {retrieved_text_section}
        {identity_section}
        {technical_details}
        </body></html>
    """


def _summary_stylesheet(
    *, font_size: int, small_size: int, foreground: str, muted: str,
    border: str, accent: str,
) -> str:
    return f"""            body {{ color: {foreground}; font-family: 'Segoe UI', sans-serif; font-size: {font_size}px; margin: 0; }}
            h1 {{ font-size: {font_size+4}px; margin: 0 0 10px; }}
            h2 {{ font-size: {font_size}px; margin: 0 0 10px; font-weight: 600; }}
            h3 {{ font-size: {max(13, font_size-1)}px; margin: 0 0 8px; font-weight: 600; }}
            p {{ margin: 0 0 10px; }}
            .intro {{ color: {muted}; font-size: {max(12, font_size-3)}px; margin: 10px 0 24px; }}
            .claim-block {{ margin: 0 0 24px; }}
            .claim-label {{ color: {muted}; font-size: {max(12, font_size-3)}px; font-weight: 600; margin: 0 0 5px; }}
            .claim {{ font-size: {font_size}px; margin: 0 0 10px; }}
            .citation {{ color: {muted}; font-size: {max(12, font_size-3)}px; margin: 0 0 12px; }}
            .done-small {{ color: {muted}; font-size: {small_size}px; }}
            .done-toggle-row {{ margin: 0 0 8px; }}
            .done-toggle {{ text-decoration: none; font-weight: 600; }}
            .claim-separator {{ font-size: 14px; margin: 0; }}
            .card {{ border: 0; border-top: 1px solid {border}; padding: 18px 0 0; margin: 26px 0 0; }}
            table.metadata {{ border: 0; background: transparent; margin: 0; }}
            table.metadata td {{ border: 0; vertical-align: top; padding: 4px 0; }}
            .metadata-label {{ color: {muted}; font-size: {max(12, font_size-3)}px; margin: 0 0 4px; }}
            table.metadata td.metadata-label {{ width: 110px; color: {muted}; font-size: {max(12, font_size-3)}px; padding-right: 16px; }}
            table.metadata td.metadata-value {{ color: {foreground}; overflow-wrap: anywhere; }}
            .no-verdict {{ color: {muted}; }}
            .read-label {{ color: {muted}; font-size: {small_size}px; }}
            .read-value {{ color: {foreground}; }}
            .technical-toggle-row {{ margin: 20px 0 0; }}
            .technical-toggle {{ color: {accent}; text-decoration: none; font-weight: 600; }}
            .technical-toggle:hover {{ text-decoration: underline; }}
            .technical-toggle:focus {{ outline: 2px solid {accent}; outline-offset: 2px; }}
            .technical-toggle span {{ font-size: {max(11, font_size-4)}px; }}
            .technical-disclosure {{ border-left: 2px solid {border}; margin: 10px 0 0 2px; padding: 6px 0 0 14px; }}
            .technical-group {{ margin: 0 0 14px; }}
            .technical-group h3 {{ margin: 0 0 6px; }}
            .technical-disclosure p {{ color: {muted}; }}"""
