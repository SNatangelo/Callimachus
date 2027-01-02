# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Parse-only source summary view (before a source is resolved)."""
from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any
from urllib.parse import quote

from core.report.markdown.tier_progression import version_note
from core.gui.sources.summary_icons import (
    _READ_FIELD_ICONS,
    _RESOLVE_STATE_ICONS,
    _FETCH_STATE_ICONS,
    _read_fields_table,
    _read_field_row,
    _inline_icon_html,
)
from core.gui.sources.summary_text import (
    _fetch_text_state,
    _best_source_label,
    _source_summary_title,
    _normalized_doi,
    cited_authors_text,
)


_PARSE_REVIEW_KIND_LABEL_KEYS = {
    "reference_identity_review": "parse_review_kind_identity",
    "citation_reference_review": "parse_review_kind_citation",
    "reference_claim_review": "parse_review_kind_inverse",
    "footnote_source_review": "parse_review_kind_footnote",
}


def _source_is_parse_only(
    details: Mapping[str, Any], *, allow_resolved: bool = False,
    allow_fetched: bool = False,
) -> bool:
    """Return True only when the payload proves the source has not passed Parse.

    The loader's ``parse_review`` list is the explicit signal that the payload
    carries Parse-review state; without it the full panel is kept. A source is
    Parse-only when it has no resolution record, no fetch evidence of any kind
    and no verification pair. ``allow_resolved`` accepts a resolution record
    too, for the live run still in Parse/Resolve (nothing fetched or verified);
    ``allow_fetched`` also accepts fetch evidence, for the live run in Fetch.
    """
    if not isinstance(details.get("parse_review"), list):
        return False
    if details.get("resolved") and not allow_resolved:
        return False
    if details.get("verification_pairs"):
        return False
    fetched = details.get("fetch")
    if fetched and not allow_fetched:
        if not isinstance(fetched, Mapping):
            return False
        if any(
            fetched.get(key)
            for key in ("sources", "best_source", "tier", "attempts", "pending_tasks", "tasks")
        ):
            return False
        if fetched.get("current_text_availability") not in (None, "", "unknown"):
            return False
    return True


def _parse_only_plain(item: Any) -> str:
    if isinstance(item, Mapping):
        item = (
            item.get("name") or item.get("title") or item.get("value")
            or item.get("author") or item.get("family")
        )
    if isinstance(item, (list, tuple)):
        return "; ".join(
            part for part in (_parse_only_plain(entry) for entry in item) if part
        )
    return str(item).strip() if item not in (None, "") else ""


def next_steps_html(details: Mapping[str, Any], text: Mapping[str, str], *, accent: str) -> str:
    """What the reader can do about this source, each sentence once."""
    return "".join(
        f"<p><span style='color:{accent}; font-weight:600'>{escape(text['next_step_prefix'])}</span> "
        f"{escape(text['next_step_' + step])}</p>"
        for step in details.get("next_steps") or ()
    )


def _version_note_html(
    fetch_record: Mapping[str, Any], text: Mapping[str, str], read: set,
) -> str:
    """Say when a held text is not, or may not be, the published version."""
    keys = []
    for source in fetch_record.get("sources") or ():
        note = version_note(source) if source.get("available") else None
        if note:
            judged = source.get("sha256") in read
            suffix = "_official" if not note["provisional"] else "" if judged else "_unread"
            keys.append(f"version_note_{note['version']}{suffix}")
    return "".join(f"<p style='margin: 10px 0 0'>{escape(text[key])}</p>"
                   for key in dict.fromkeys(keys))


def _retrieved_text_section_html(
    fetch_record: Mapping[str, Any], fetch_state: str, text: Mapping[str, str],
    *, muted: str, accent: str, small: int, read: set = frozenset(),
) -> str:
    """Type and recorded origin of the retrieved text, from stored data only."""
    fetch_rows = [(
        "file", text["summary_fetch_type"],
        text[fetch_state if fetch_state == "abstract" else "fulltext"],
    )]
    best_source = fetch_record.get("best_source")
    origin = _best_source_label(best_source) if isinstance(best_source, Mapping) else ""
    if origin:
        fetch_rows.append(("link", text["summary_fetch_origin"], origin))
    return (
        f"<div class='card'><h2>{escape(text['summary_fetch_heading'])}</h2>"
        + _read_fields_table([
            _read_field_row(
                _inline_icon_html(icon_name, muted, small), label, escape(item),
            )
            for icon_name, label, item in fetch_rows
        ])
        + _version_note_html(fetch_record, text, read)
        + "<p style='margin: 10px 0 0'>"
        f"<a href='callimachus://source-text/view' style='color:{accent}; text-decoration: none'>"
        + _inline_icon_html("file-search", accent, small)
        + f"{escape(text['extracted_text_button'])}</a></p></div>"
    )


def _parse_only_source_summary_html(
    row: Mapping[str, Any], text: Mapping[str, str], details: Mapping[str, Any], *,
    dark: bool, font_size: int, include_title: bool, run_phase: str | None = None,
) -> str:
    """Render the phase-aware panel for a source that has not passed Parse.

    While the run is in Resolve or Fetch the chip shows the source's Resolve or
    Fetch state instead of the Parse one.
    """
    foreground, muted, border, accent = (
        ("#e6edf6", "#9faec4", "#34455b", "#7ab4ff") if dark
        else ("#11183c", "#66769c", "#d1def2", "#175fe6")
    )
    ready, warning = ("#5cc08a", "#e3a51c") if dark else ("#218447", "#9a6500")
    parsed = details.get("parsed") if isinstance(details.get("parsed"), Mapping) else {}
    tasks = [item for item in details["parse_review"] if isinstance(item, Mapping)]
    pending = bool(tasks)
    small = max(12, font_size - 3)

    def missing(key: str = "summary_read_missing") -> str:
        return f"<i style='color:{muted}'>{escape(text[key])}</i>"

    def plain(key: str) -> str:
        item = _parse_only_plain(parsed.get(key))
        return cited_authors_text(parsed, item) if key == "authors" else item

    def field(label_key: str, body: str) -> str:
        icon = _inline_icon_html(_READ_FIELD_ICONS[label_key], muted, small)
        return _read_field_row(icon, text[label_key], body)

    def text_field(label_key: str, key: str, *, plural: bool = False) -> str:
        item = plain(key)
        return field(label_key, escape(item) if item else missing(
            "summary_read_missing_plural" if plural else "summary_read_missing"
        ))

    resolve_record = details.get("resolved")
    resolve_state = None
    if run_phase == "resolve" and not pending:
        resolve_state = (
            "queued" if not resolve_record
            else "identified"
            if isinstance(resolve_record, Mapping) and resolve_record.get("status") == "resolved"
            else "not_identified"
        )

    doi_text = _parse_only_plain(parsed.get("doi"))
    doi_body = missing("summary_read_no_doi")
    if doi_text:
        doi_body = escape(doi_text)
        normalized = _normalized_doi(doi_text)
        if normalized:
            target = f"https://doi.org/{quote(normalized, safe='/().;:+-_')}"
            doi_body = (
                f"<a href='{escape(target, quote=True)}' style='color:{accent}'>"
                f"{escape(doi_text)}</a>"
            )
    volume, issue = plain("volume"), plain("issue")
    volume_issue = " · ".join(part for part in (volume, issue) if part)
    if resolve_state == "not_identified":
        # Unidentified: only what the citation itself states, plus the DOI line.
        # The title heads the panel, so its row appears only here.
        fields = _read_fields_table([
            text_field(label_key, key, plural=plural)
            for label_key, key, plural in (
                ("summary_read_title", "title", False),
                ("summary_read_authors", "authors", True),
                ("summary_read_journal", "journal", False),
                ("summary_read_year", "year", False),
                ("summary_read_pages", "pages", True),
            ) if plain(key)
        ] + (
            [field("summary_read_volume_issue", escape(volume_issue))]
            if volume_issue else []
        ) + [field("summary_read_doi", doi_body)])
    else:
        fields = _read_fields_table([
            text_field("summary_read_authors", "authors", plural=True),
            text_field("summary_read_journal", "journal"),
            text_field("summary_read_year", "year"),
            field("summary_read_volume_issue",
                  escape(volume_issue) if volume_issue else missing()),
            text_field("summary_read_pages", "pages", plural=True),
            field("summary_read_doi", doi_body),
        ])

    fetch_record = details.get("fetch") if isinstance(details.get("fetch"), Mapping) else {}
    fetch_state = (
        _fetch_text_state(
            fetch_record.get("tier"), bool(fetch_record.get("pending_tasks")),
            fetch_record.get("current_text_availability"),
        )
        if run_phase == "fetch" and not pending else None
    )
    if resolve_state == "identified" or fetch_state == "fulltext":
        chip_color, chip_background = ready, "#1f3a2e" if dark else "#e3f4ea"
    elif resolve_state == "not_identified" or fetch_state in {"to_provide", "none"}:
        chip_color, chip_background = warning, "#27323f" if dark else "#fff3d6"
    else:
        chip_color, chip_background = (
            # Dark mode: amber text on the neutral chip, not an olive tint.
            (warning, "#27323f" if dark else "#fff3d6") if pending
            else (muted, "#27323f" if dark else "#eef2f9")
        )
    chip_key = (
        f"summary_resolve_chip_{resolve_state}" if resolve_state
        else f"summary_fetch_chip_{fetch_state}" if fetch_state
        else "summary_parse_chip_pending" if pending else "summary_parse_chip_read"
    )
    chip_icon = (
        _inline_icon_html(_RESOLVE_STATE_ICONS[resolve_state], chip_color, small)
        if resolve_state
        else _inline_icon_html(_FETCH_STATE_ICONS[fetch_state], chip_color, small)
        if fetch_state else ""
    )
    chip = (
        f"<p><span style='color:{chip_color}; background-color:{chip_background}; "
        f"font-weight:600'>&nbsp;{chip_icon}{escape(text[chip_key])}&nbsp;</span></p>"
    )
    info_lines = ""
    seen_kinds = []
    for task in tasks:
        label_key = _PARSE_REVIEW_KIND_LABEL_KEYS.get(task.get("kind"))
        if label_key is None or label_key in seen_kinds:
            continue
        seen_kinds.append(label_key)
        info_lines += (
            "<table width='100%' cellspacing='0' cellpadding='0'><tr>"
            f"<td valign='top' width='22' style='color:{warning}'>&#9432;</td>"
            f"<td valign='top'>{escape(text['summary_parse_pending_line'].format(kind=text[label_key]))}</td>"
            "</tr></table>"
        )

    fetch_section = ""
    if fetch_state in {"fulltext", "abstract"}:
        fetch_section = _retrieved_text_section_html(
            fetch_record, fetch_state, text, muted=muted, accent=accent, small=small,
        )
    elif fetch_state == "to_provide":
        fetch_section = f"<p>{escape(text['summary_fetch_to_provide_line'])}</p>"

    raw_entry = parsed.get("raw_entry")
    raw_section = (
        f"<div class='card'><h2>{escape(text['summary_raw_citation'])}</h2>"
        f"<p class='raw-citation'>{escape(raw_entry.strip()).replace(chr(10), '<br>')}</p></div>"
        if isinstance(raw_entry, str) and raw_entry.strip() else ""
    )
    heading = f"<h1>{escape(_source_summary_title(row, text))}</h1>" if include_title else ""
    return f"""
        <html><head><style>
            body {{ color: {foreground}; font-family: 'Segoe UI', sans-serif; font-size: {font_size}px; margin: 0; }}
            h1 {{ font-size: {font_size+4}px; margin: 0 0 10px; }}
            h2 {{ font-size: {font_size}px; margin: 0 0 10px; font-weight: 600; }}
            p {{ margin: 0 0 10px; }}
            .read-label {{ color: {muted}; font-size: {small}px; }}
            .read-value {{ color: {foreground}; }}
            .raw-citation {{ color: {foreground}; }}
            .card {{ border: 0; border-top: 1px solid {border}; padding: 18px 0 0; margin: 26px 0 0; }}
        </style></head><body>
        {heading}
        {chip}
        {info_lines}
        {fetch_section}
        <div class='card'><h2>{escape(text['summary_read_heading'])}</h2>{fields}</div>
        {raw_section}
        </body></html>
    """
