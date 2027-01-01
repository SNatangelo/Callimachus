# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Section builders of the Sources detail page: identity, resolution, fetch, technical."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape
from typing import Any

from core.report.human.projection_overview import source_text_was_looked_for
from core.gui.sources.summary_text import (  # noqa: F401
    _normalized_doi, _source_summary_title, cited_authors_text,
)
from core.gui.sources.summary_icons import _READ_FIELD_ICONS, _inline_icon_html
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


def _looked_for_text(window: Any) -> bool:
    """The same condition as the report, from the run the window is showing."""
    return source_text_was_looked_for(
        getattr(window, "_atlas_current_phase", None),
        getattr(window, "_display_references_only", None),
    )


def _not_started_label(
    pair: Mapping[str, Any], text: Mapping[str, str], looked_for_text: bool,
) -> str:
    """A pair without source text cannot start; only the others are still to do."""
    if looked_for_text and pair.get("current_text_availability") == "absent":
        return text["claim_status_source_text_unavailable"]
    return text["claim_status_not_started"]


def _value(item: Any, text: Mapping[str, str]) -> str:
    return escape(str(item).strip()).replace("\n", "<br>") if item not in (None, "") else escape(text["summary_not_recorded"])


def _sequence_value(item: Any) -> str:
    if isinstance(item, Mapping):
        item = (
            item.get("name") or item.get("title") or item.get("value")
            or item.get("author") or item.get("family")
        )
    if isinstance(item, (list, tuple)):
        parts = []
        for entry in item:
            if isinstance(entry, Mapping):
                entry = (
                    entry.get("name") or entry.get("family")
                    or entry.get("author") or entry.get("given")
                )
            if entry not in (None, ""):
                parts.append(str(entry).strip())
        return "; ".join(part for part in parts if part)
    return str(item).strip() if item not in (None, "") else ""


def _metadata_table(
    rows: Sequence[tuple[str, Any]], text: Mapping[str, str], *, compact_metadata: bool,
    label_icons: Mapping[str, str] | None = None,
) -> str:
    rendered = []
    for label, item in rows:
        if item in (None, ""):
            continue
        label_html = (label_icons or {}).get(label, "") + escape(label)
        if compact_metadata:
            rendered.append(
                "<tr><td colspan='2' valign='top'>"
                f"<p class='metadata-label'>{label_html}</p>"
                f"<p class='metadata-value'>{_value(item, text)}</p></td></tr>"
            )
        else:
            rendered.append(
                "<tr>"
                f"<td class='metadata-label' valign='top' width='110'>{label_html}</td>"
                f"<td class='metadata-value' valign='top'>{_value(item, text)}</td>"
                "</tr>"
            )
    return (
        "<table class='metadata' width='100%' cellspacing='0' cellpadding='0'>"
        f"<tbody>{''.join(rendered)}</tbody></table>"
    )


def _section(title: str, body: str, *, heading_level: int = 2) -> str:
    heading_tag = "h3" if heading_level == 3 else "h2"
    return (
        f"<div class='card'><{heading_tag}>{escape(title)}</{heading_tag}>"
        f"{body}</div>"
    )


# Identity-card label key -> read-field label key whose icon it shares.
_IDENTITY_FIELD_ICON_KEYS = {
    "summary_authors": "summary_read_authors",
    "summary_publication": "summary_read_journal",
    "summary_year": "summary_read_year",
    "summary_volume": "summary_read_volume_issue",
    "summary_issue": "summary_read_volume_issue",
    "summary_pages": "summary_read_pages",
}


def _identity_rows(
    row: Mapping[str, Any], parsed: Mapping[str, Any], resolved: Mapping[str, Any],
    text: Mapping[str, str], *, title: str,
) -> list[tuple[str, Any]]:
    identity_rows = []
    received_title = _sequence_value(row.get("title"))
    raw_entry = parsed.get("raw_entry") or parsed.get("normalized_raw_entry")
    if received_title and received_title != title:
        identity_rows.append((
            text["summary_citation"]
            if raw_entry and received_title == raw_entry
            else text["summary_received_title"],
            received_title,
        ))
    matched_title = _sequence_value(resolved.get("matched_title"))
    if matched_title and matched_title != title:
        identity_rows.append((text["summary_match"], matched_title))
    cited_venue = _cited_venue_unverified(parsed, resolved)
    if cited_venue:
        identity_rows.append((text["summary_cited_venue_unverified"], cited_venue))
    if raw_entry and raw_entry not in (title, received_title):
        identity_rows.append((text["summary_citation"], raw_entry))
    for key, label_key in (
        ("authors", "summary_authors"),
        ("journal", "summary_publication"),
        ("year", "summary_year"),
        ("volume", "summary_volume"),
        ("issue", "summary_issue"),
        ("pages", "summary_pages"),
    ):
        item = _sequence_value(parsed.get(key) or row.get(key))
        if key == "authors":
            item = cited_authors_text(parsed, item)
        if item:
            identity_rows.append((text[label_key], item))
    identifiers = [
        f"{label}: {parsed[key]}"
        for key, label in (("doi", "DOI"), ("pmid", "PMID"), ("isbn", "ISBN"))
        if parsed.get(key) not in (None, "")
    ]
    if identifiers:
        identity_rows.append((text["summary_identifier"], "; ".join(identifiers)))
    if not identity_rows:
        identity_rows.append((text["summary_identity"], text["summary_not_recorded"]))
    return identity_rows


def _single_character_typo_corroborated(
    parsed: Mapping[str, Any], resolved: Mapping[str, Any], byline: Mapping[str, Any],
    fields: Mapping[str, Any], selected_record_comparison: str, text: Mapping[str, str],
) -> bool:
    from core.resolve.bibliographic_reconciliation import (
        _cited_full_authors, _titles_exactly_match, _year_number,
    )

    receipt = resolved.get("selected_metadata_receipt")
    receipt = receipt if isinstance(receipt, Mapping) else {}
    projection = receipt.get("author_projection")
    projection = projection if isinstance(projection, Mapping) else {}
    provenance = byline.get("provenance")
    provenance = provenance if isinstance(provenance, Mapping) else {}
    record = receipt.get("record_identity")
    record = record if isinstance(record, Mapping) else {}
    profile = resolved.get("evidence_profile")
    profile = profile if isinstance(profile, Mapping) else {}
    adjudication = profile.get("bibliographic_adjudication")
    adjudication = adjudication if isinstance(adjudication, Mapping) else {}
    metadata_match = profile.get("metadata_match")
    metadata_match = metadata_match if isinstance(metadata_match, Mapping) else {}
    saved_year = fields.get("year")
    saved_year = saved_year if isinstance(saved_year, Mapping) else {}
    cited_year = _year_number(parsed.get("year"))
    year_current = bool(
        cited_year and _year_number(saved_year.get("cited")) == cited_year
        and saved_year.get("status") not in {"mismatch", "identity_conflict", "version_difference"}
        and metadata_match.get("year_match") is not False
        and metadata_match.get("year_mismatch_plausible") is not True
        and all(
            value is None or _year_number(value) == cited_year
            for value in (
                resolved.get("matched_year"), resolved.get("publication_date"),
                metadata_match.get("matched_year"),
            )
        )
    )
    current_comparison = selected_record_comparison
    identity = resolved.get("identity")
    if (
        not current_comparison and resolved.get("resolved_identifier") is None
        and isinstance(identity, Mapping) and identity.get("is_strong") is True
        and identity.get("scheme") == "doi"
    ):
        current_comparison = _selected_record_comparison_html(parsed, {
            **resolved, "resolved_identifier": {
                "type": "doi", "value": identity.get("value"),
            },
        }, text)
    return bool(
        current_comparison
        and year_current
        and adjudication.get("identity_status") == "identified"
        and adjudication.get("outcome") == "identified"
        and adjudication.get("check_status") == "complete"
        and adjudication.get("refutations") == []
        and bool(parsed.get("title")) and bool(receipt.get("selected_title"))
        and _titles_exactly_match(parsed["title"], receipt["selected_title"])
        and not any(parsed.get(key) for key in ("version", "edition", "arxiv_version", "cited_version"))
        and _normalized_doi(parsed.get("doi")) == _normalized_doi(record.get("value"))
        and provenance.get("provider") == receipt.get("provider")
        and provenance.get("record_scheme") == record.get("scheme")
        and _normalized_doi(provenance.get("record_value")) == _normalized_doi(record.get("value"))
        and _sequence_value(_cited_full_authors(dict(parsed))) == byline.get("cited")
        and _sequence_value(projection.get("records")) == byline.get("observed")
    )


def _author_integrity_html(
    parsed: Mapping[str, Any], resolved: Mapping[str, Any], text: Mapping[str, str],
    selected_record_comparison: str, *, compact_metadata: bool,
) -> str:
    integrity = resolved.get("bibliographic_integrity")
    fields = integrity.get("fields") if isinstance(integrity, Mapping) else None
    byline = fields.get("authors") if isinstance(fields, Mapping) else None
    author_integrity = ""
    notice_text = None
    if isinstance(byline, Mapping):
        from core.report.render import _corroborated_edition_link

        finding = byline.get("status"), byline.get("reason")
        if finding == ("mismatch", "authors_internal_omission_corroborated_edition"):
            notice_text = text["summary_internal_author_omission"]
        elif (finding == ("mismatch", "authors_terminal_omission_corroborated_edition")
              and _corroborated_edition_link(byline) is not None):
            notice_text = text["summary_terminal_author_omission"]
        elif finding == ("unverified", "author_list_shorter_than_corroborated_edition"):
            notice_text = text["summary_shorter_cited_byline"]
        elif finding == ("mismatch", "authors_disjoint_on_declared_doi"):
            notice_text = text["summary_authors_disjoint_on_declared_doi"]
        elif finding == ("unverified", "authors_possible_single_character_typo"):
            if _single_character_typo_corroborated(
                parsed, resolved, byline, fields, selected_record_comparison, text,
            ):
                notice_text = text["summary_authors_possible_single_character_typo"]
    if notice_text:
        link = _corroborated_edition_link(dict(byline))
        if link or finding[1] != "authors_disjoint_on_declared_doi":
            author_integrity = (
                f"<p>{escape(notice_text)}</p>"
                + _metadata_table([
                    (text["summary_cited_authors"], byline.get("cited")),
                    (text["summary_published_authors"], byline.get("observed")),
                ], text, compact_metadata=compact_metadata)
            )
        if link:
            author_integrity += (
                f"<p><a href='{escape(link[1], quote=True)}'>"
                f"{escape(text['summary_proceedings_documented'])}</a></p>"
            )
    return author_integrity


def _identity_section_html(
    row: Mapping[str, Any], parsed: Mapping[str, Any], resolved: Mapping[str, Any],
    text: Mapping[str, str], *, title: str, compact_metadata: bool,
    icon_color: str, icon_size: int,
) -> str:
    identity_rows = _identity_rows(row, parsed, resolved, text, title=title)
    label_icons = {
        text[label_key]: _inline_icon_html(_READ_FIELD_ICONS[read_key], icon_color, icon_size)
        for label_key, read_key in _IDENTITY_FIELD_ICON_KEYS.items()
        if label_key in text
    }
    title_discrepancy = _title_discrepancy_html(parsed, resolved, text)
    same_edition_title = _same_edition_title_html(parsed, resolved, text)
    selected_record_comparison = _selected_record_comparison_html(parsed, resolved, text)
    venue_integrity = _venue_integrity_html(row, parsed, resolved, text)
    publication_year_integrity = _publication_year_integrity_html(row, parsed, resolved, text)
    proceedings_venue = _proceedings_venue_html(resolved, text)
    published_edition = _published_edition_html(parsed, resolved, text)
    author_integrity = _author_integrity_html(
        parsed, resolved, text, selected_record_comparison,
        compact_metadata=compact_metadata,
    )
    return _section(
        text['summary_identity'],
        _metadata_table(
            identity_rows, text, compact_metadata=compact_metadata, label_icons=label_icons,
        )
        + title_discrepancy + same_edition_title + selected_record_comparison
        + venue_integrity + publication_year_integrity + proceedings_venue
        + published_edition + author_integrity,
    )


def _resolution_rows(
    resolved: Mapping[str, Any], text: Mapping[str, str],
) -> list[tuple[str, Any]]:
    resolution_rows = []
    if resolved:
        lookup_status = str(resolved.get("status") or "").casefold()
        lookup_explanation = text.get(f"summary_lookup_{lookup_status}")
        if lookup_explanation:
            resolution_rows.append((text["summary_resolution"], lookup_explanation))
        resolution_rows.append((
            text["summary_resolution_status"],
            text.get(f"summary_lookup_label_{lookup_status}", resolved.get("status")),
        ))
        for key, label_key in (
            ("via", "summary_method"),
            ("reason", "summary_reason"),
        ):
            if resolved.get(key):
                resolution_rows.append((text[label_key], resolved[key]))
    else:
        resolution_rows.append((text["summary_resolution"], text["summary_resolution_pending"]))
    return resolution_rows


def _source_identity_confirmation_label(
    source: Mapping[str, Any], text: Mapping[str, str],
) -> str | None:
    confirmation = source.get("identity_confirmation")
    confirmation = confirmation if isinstance(confirmation, Mapping) else {}
    if confirmation.get("status") == "confirmed":
        if confirmation.get("basis") == "controlled_source_provision":
            return text["guided_fetch_identity_confirmed_when_provided"]
        return text["guided_fetch_identity_confirmed"]
    if confirmation.get("status") == "unverified":
        return text["guided_fetch_identity_kept_unverified"]
    if (
        source.get("supplied_by") == "user"
        or str(source.get("supplied_via") or "").startswith("controlled_task_answer:")
    ):
        return text["guided_fetch_identity_provided_unconfirmed"]
    return None


def _fetch_rows(
    fetched: Mapping[str, Any], text: Mapping[str, str],
) -> list[tuple[str, Any]]:
    fetch_rows = []
    if fetched:
        tier = str(fetched.get("tier") or "").casefold()
        tasks = fetched.get("pending_tasks") or ()
        fetch_message_key = (
            f"summary_acquired_{tier}" if tier in {"fulltext", "abstract"}
            else "summary_awaiting_manual" if tasks
            else "summary_no_usable_text"
        )
        fetch_rows.append((text["summary_fetch"], text[fetch_message_key]))
        fetch_rows.append((
            text["summary_text"],
            {
                "fulltext": text["fulltext"],
                "abstract": text["abstract"],
            }.get(tier, text["no_text"]),
        ))
        if isinstance(tasks, (list, tuple)) and tasks:
            fetch_rows.append((text["summary_manual_tasks"], len(tasks)))
        best_source = fetched.get("best_source")
        if isinstance(best_source, Mapping):
            source_label = best_source.get("url")
            if not source_label and str(best_source.get("source_ref") or "").startswith(("https://", "http://")):
                source_label = best_source["source_ref"]
            if not source_label and best_source.get("path"):
                source_label = str(best_source["path"]).replace("\\", "/").rsplit("/", 1)[-1]
            if source_label:
                fetch_rows.append((text["summary_best_source"], source_label))
            confirmation_label = _source_identity_confirmation_label(best_source, text)
            if confirmation_label:
                fetch_rows.append((text["summary_identity_confirmation"], confirmation_label))
        # Same reason the report gives for a text the Library does not hold.
        skipped = dict.fromkeys(
            text[f"summary_library_skip_{source['library_skip_reason']}"].format(
                tier=text[{"web": "summary_library_tier_web"}.get(
                    source.get("tier"), source.get("tier"))])
            for source in fetched.get("sources") or ()
            if source.get("library_skip_reason")
        )
        if skipped:
            fetch_rows.append((text["summary_library"], " ".join(skipped)))
    else:
        fetch_rows.append((text["summary_fetch"], text["summary_fetch_pending"]))
    return fetch_rows


def _technical_details_html(
    row: Mapping[str, Any], text: Mapping[str, str],
    resolution_rows: Sequence[tuple[str, Any]], fetch_rows: Sequence[tuple[str, Any]],
    technical_pair_rows: Sequence[tuple[str, str, Any, Mapping[str, Any]]],
    *, compact_metadata: bool,
) -> str:
    technical_expanded = bool(row.get("_summary_technical_details_expanded"))
    technical_toggle_label = text[
        "summary_technical_collapse" if technical_expanded
        else "summary_technical_expand"
    ]
    technical_toggle = (
        "<p class='technical-toggle-row'>"
        "<a class='technical-toggle' href='callimachus://source-details/technical' "
        f"aria-expanded='{str(technical_expanded).lower()}'>"
        f"{escape(technical_toggle_label)} "
        f"<span>{'&#9650;' if technical_expanded else '&#9660;'}</span></a></p>"
    )
    technical_content = ""
    if technical_expanded:
        technical_sections = [
            f"<div class='technical-group'><h3>{escape(text['summary_resolution'])}</h3>"
            f"{_metadata_table(resolution_rows, text, compact_metadata=compact_metadata)}</div>",
            f"<div class='technical-group'><h3>{escape(text['summary_fetch'])}</h3>"
            f"{_metadata_table(fetch_rows, text, compact_metadata=compact_metadata)}</div>",
        ]
        for claim_label, outcome_label, cause, pair in technical_pair_rows:
            rows = [(text["summary_verification"], outcome_label)]
            status = pair.get("status")
            status_label = (
                text.get("claim_status_running" if pair.get("in_progress") else "claim_status_waiting")
                if status == "open"
                else text.get(f"claim_status_{status}", str(status).replace("_", " ").capitalize())
                if status else _not_started_label(
                    pair, text, bool(row.get("_summary_text_looked_for")))
            )
            rows.append((text["claim_verification_status"], status_label))
            if pair.get("current_text_availability"):
                rows.append((
                    text["claim_current_text"],
                    text.get(
                        f"claim_text_{pair['current_text_availability']}",
                        str(pair["current_text_availability"]).replace("_", " "),
                    ),
                ))
            if pair.get("verification_basis"):
                rows.append((
                    text["claim_verification_basis"],
                    text.get(
                        f"claim_basis_{pair['verification_basis']}",
                        str(pair["verification_basis"]).replace("_", " "),
                    ),
                ))
            if cause:
                rows.append((text["claim_operational_cause"], str(cause).replace("_", " ")))
            technical_sections.append(
                f"<div class='technical-group'><h3>{escape(claim_label)}</h3>"
                f"{_metadata_table(rows, text, compact_metadata=compact_metadata)}</div>"
            )
        technical_content = (
            f"<div class='technical-disclosure'>{''.join(technical_sections)}</div>"
        )
    return technical_toggle + technical_content
