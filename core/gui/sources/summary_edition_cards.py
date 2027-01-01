# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Title and selected-record comparison cards of the source summary."""
from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any
from urllib.parse import quote
import re

from core.gui.sources.summary_text import _normalized_doi, _registered_doi_url, cited_authors_text


def _title_discrepancy_html(
    parsed: Mapping[str, Any], resolved: Mapping[str, Any], text: Mapping[str, str],
) -> str:
    """Render only a current, statically valid selected title advisory."""
    value = resolved.get("title_discrepancy")
    if value is None:
        return ""
    try:
        from core.resolve.evidence.title_language import (
            normalize_title_discrepancy,
            title_discrepancy_matches,
        )

        advisory = normalize_title_discrepancy(value)
        if not title_discrepancy_matches(advisory, parsed, resolved):
            return ""
    except (TypeError, ValueError):
        return ""

    label_key = {
        "probable_translation": "summary_title_probable_translation",
        "same_language_discrepancy": "summary_title_same_language_discrepancy",
        "language_undetermined": "summary_title_language_undetermined",
    }.get(advisory["kind"])
    if label_key is None or label_key not in text:
        return ""

    def language(code: Any) -> str:
        if code is None:
            return text["summary_title_language_unknown"]
        return text.get(f"summary_title_language_{code}", text["summary_title_language_unknown"])

    rows = [(text["summary_title_cited_language"], language(advisory["cited"]["language"]))]
    rows.extend(
        (
            f"{text['summary_title_record_language']}: {record['title']}",
            language(record["language"]),
        )
        for record in advisory["records"]
    )
    rendered_rows = "".join(
        "<tr>"
        f"<td class='metadata-label' valign='top' width='110'>{escape(label)}</td>"
        f"<td class='metadata-value' valign='top'>{escape(value)}</td>"
        "</tr>"
        for label, value in rows
    )
    return (
        f"<p class='title-discrepancy'>{escape(text[label_key])}</p>"
        "<table class='metadata' width='100%' cellspacing='0' cellpadding='0'>"
        f"<tbody>{rendered_rows}</tbody></table>"
    )


def _same_edition_title_html(
    parsed: Mapping[str, Any], resolved: Mapping[str, Any], text: Mapping[str, str],
) -> str:
    integrity = resolved.get("bibliographic_integrity")
    fields = integrity.get("fields") if isinstance(integrity, Mapping) else None
    title = fields.get("title") if isinstance(fields, Mapping) else None
    profile = resolved.get("evidence_profile")
    adjudication = profile.get("bibliographic_adjudication") if isinstance(profile, Mapping) else None
    if (
        not isinstance(title, Mapping)
        or title.get("status") != "mismatch"
        or title.get("reason") != "title_differs_in_confirmed_edition"
        or resolved.get("status") != "resolved"
        or not isinstance(adjudication, Mapping)
        or adjudication.get("identity_status") != "identified"
        or adjudication.get("refutations")
    ):
        return ""
    cited, observed = title.get("cited"), title.get("observed")
    provenance = title.get("provenance")
    if (
        not isinstance(cited, str) or not cited.strip() or cited != parsed.get("title")
        or not isinstance(observed, str) or not observed.strip() or observed != resolved.get("matched_title")
        or not isinstance(provenance, Mapping)
        or integrity.get("source_identity") != "identified"
        or integrity.get("source_identity_state") not in {"resolved_strong_declared", "resolved_strong_discovered"}
    ):
        return ""
    from core.resolve.evidence.same_edition_title import recorded_title_citation_matches

    if not recorded_title_citation_matches(dict(parsed), dict(fields)):
        return ""
    record = provenance.get("record_value")
    source_doi = _normalized_doi(parsed.get("doi"))
    identifier = resolved.get("resolved_identifier")
    if isinstance(identifier, Mapping) and identifier.get("type") == "doi":
        if not source_doi or _normalized_doi(identifier.get("value")) != source_doi:
            return ""
    identifiers = resolved.get("identifiers")
    if isinstance(identifiers, Mapping) and identifiers.get("doi") is not None:
        if not source_doi or _normalized_doi(identifiers["doi"]) != source_doi:
            return ""
    identity = resolved.get("identity")
    if isinstance(identity, Mapping) and (
        identity.get("is_strong") is not True
        or identity.get("scheme") != provenance.get("record_scheme")
        or identity.get("value") != record
    ):
        return ""
    if (
        provenance.get("provider") == "crossref" and provenance.get("record_scheme") == "doi"
        and provenance.get("metadata_field") in {"title[0]", "title[0]+subtitle[0]"}
        and resolved.get("via") in {"crossref", "crossref+doi.org"}
        and source_doi and source_doi == _normalized_doi(record)
        and all(part not in {"", ".", ".."} for part in source_doi.split("/"))
    ):
        receipt = resolved.get("selected_metadata_receipt")
        if (
            not isinstance(receipt, Mapping) or receipt.get("provider") != "crossref"
            or receipt.get("record_identity") != {"scheme": "doi", "value": record}
            or receipt.get("selected_title") != observed
        ):
            return ""
        url = f"https://doi.org/{quote(source_doi, safe='/().;:+-_')}"
    elif (
        provenance.get("provider") == "arxiv" and provenance.get("record_scheme") == "arxiv_id"
        and provenance.get("metadata_field") == "atom:title"
        and resolved.get("via") == "arxiv_search" and isinstance(record, str)
        and re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?/\d{7})v[1-9]\d*", record, re.I)
        and source_doi == f"10.48550/arxiv.{record.casefold()}"
    ):
        from core.resolve.evidence.same_edition_title import _arxiv_attempt_is_bound

        if not _arxiv_attempt_is_bound(resolved, record, expected_year=parsed.get("year")):
            return ""
        url = f"https://arxiv.org/abs/{record}"
    else:
        return ""
    return (
        "<div class='same-edition-title-observation'>"
        f"<p><strong>{escape(text['summary_same_edition_title'])}</strong></p>"
        f"<p>{escape(text['summary_same_edition_cited_title'])} {escape(cited)}</p>"
        f"<p>{escape(text['summary_same_edition_record_title'])} {escape(observed)}</p>"
        f"<p><a href='{escape(url, quote=True)}'>{escape(text['summary_same_edition_title_link'])}</a></p>"
        "</div>"
    )


def _selected_record_comparison_html(
    parsed: Mapping[str, Any], resolved: Mapping[str, Any], text: Mapping[str, str],
) -> str:
    """Display a selected Crossref record only while its saved binding is current."""
    from core.selected_metadata_receipt import validate_selected_metadata_receipt

    try:
        receipt = validate_selected_metadata_receipt(resolved.get("selected_metadata_receipt"))
    except (TypeError, ValueError):
        return ""
    if (
        not isinstance(receipt, Mapping)
        or receipt.get("provider") != "crossref"
        or resolved.get("status") != "resolved"
        or resolved.get("via") not in {"crossref", "crossref+doi.org", "crossref_metadata"}
    ):
        return ""
    identity = receipt.get("record_identity")
    doi = _normalized_doi(identity.get("value")) if isinstance(identity, Mapping) and identity.get("scheme") == "doi" else None
    current = resolved.get("resolved_identifier")
    if (
        not doi or not isinstance(current, Mapping) or current.get("type") != "doi"
        or _normalized_doi(current.get("value")) != doi
        or not isinstance(receipt.get("selected_title"), str)
        or not receipt["selected_title"].strip()
        or resolved.get("matched_title") != receipt["selected_title"]
    ):
        return ""
    identifiers = resolved.get("identifiers")
    if isinstance(identifiers, Mapping):
        for key in ("doi", "identity"):
            value = identifiers.get(key)
            if value not in (None, ""):
                if isinstance(value, Mapping):
                    value = value.get("value")
                if _normalized_doi(value) != doi:
                    return ""
    current_identity = resolved.get("identity")
    if isinstance(current_identity, Mapping) and current_identity.get("value") not in (None, ""):
        if current_identity.get("scheme") != "doi" or _normalized_doi(current_identity.get("value")) != doi:
            return ""
    metadata = resolved.get("evidence_profile")
    metadata = metadata.get("metadata_match") if isinstance(metadata, Mapping) else None
    variants = receipt.get("venue_variants")
    selected_venue = next((v.get("value") for v in variants if isinstance(v, Mapping) and v.get("source_field") == "container-title[0]"), None) if isinstance(variants, list) else None
    author_projection = receipt.get("author_projection")
    if (not isinstance(author_projection, Mapping)
            or author_projection.get("projection_lossless") is not True
            or author_projection.get("order_preserved") is not True):
        return ""
    if isinstance(metadata, Mapping) and metadata.get("matched_venue") not in (None, "", selected_venue):
        return ""
    if resolved.get("matched_venue") not in (None, "", selected_venue):
        return ""

    records = author_projection.get("records")
    if not isinstance(records, list) or not records or any(not isinstance(item, Mapping) for item in records):
        return ""
    record_authors = [str(item.get("name") or "").strip() for item in records]
    if any(not author for author in record_authors):
        return ""
    record_families = [str(item.get("family") or "").strip() for item in records]
    current_author_records = resolved.get("matched_author_records")
    if current_author_records is not None:
        if not isinstance(current_author_records, list) or current_author_records != records:
            return ""
    if isinstance(resolved.get("matched_authors"), list) and resolved["matched_authors"] not in (record_authors, record_families):
        return ""

    observed_year = None
    matching_years = []
    contradictory_exact_attempt = False
    for attempt in resolved.get("attempts", []) if isinstance(resolved.get("attempts"), list) else []:
        if not isinstance(attempt, Mapping) or attempt.get("via") != "identifier_validation:crossref" or attempt.get("status") != "resolved":
            continue
        valid_author_vectors = [record_authors]
        if all(record_families):
            valid_author_vectors.append(record_families)
        if (attempt.get("identifier_type") != "doi" or _normalized_doi(attempt.get("identifier_value")) != doi
                or attempt.get("matched_title") != receipt["selected_title"]
                or attempt.get("matched_authors") not in valid_author_vectors):
            continue
        year = attempt.get("matched_year")
        attempt_metadata = attempt.get("metadata_match")
        attempt_metadata = attempt_metadata if isinstance(attempt_metadata, Mapping) else None
        profile_attempt_year = attempt_metadata.get("matched_year") if attempt_metadata is not None else None
        flat_venue = attempt.get("matched_venue")
        profile_venue = attempt_metadata.get("matched_venue") if attempt_metadata is not None else None
        if (
            (profile_attempt_year is not None and year is not None and profile_attempt_year != year)
            or (flat_venue not in (None, "") and flat_venue != selected_venue)
            or (profile_venue not in (None, "") and profile_venue != selected_venue)
        ):
            contradictory_exact_attempt = True
        elif type(year) is int and 1000 <= year <= 9999:
            matching_years.append(year)
    profile_year = metadata.get("matched_year") if isinstance(metadata, Mapping) else None
    native_year = resolved.get("matched_year")
    if (not contradictory_exact_attempt and matching_years and len(set(matching_years)) == 1
            and profile_year in (None, matching_years[0])
            and native_year in (None, matching_years[0])):
        observed_year = matching_years[0]

    def display(value: Any) -> str:
        if isinstance(value, (list, tuple)):
            return "; ".join(str(part).strip() for part in value if part not in (None, ""))
        return str(value).strip() if value not in (None, "") else ""

    cited_title = display(parsed.get("title"))
    cited_authors = display(parsed.get("authors"))
    cited_venue = display(parsed.get("venue") or parsed.get("booktitle") or parsed.get("journal"))
    bibliographic_parse = parsed.get("bibliographic_parse")
    raw_entry = parsed.get("raw_entry") or parsed.get("normalized_raw_entry")
    if not cited_authors:
        from core.resolve.bibliographic_reconciliation import _cited_full_authors

        cited_authors = display(_cited_full_authors({**parsed, "raw_entry": raw_entry}))
    cited_authors = cited_authors_text(parsed, cited_authors)
    if not cited_venue and isinstance(bibliographic_parse, dict) and isinstance(raw_entry, str):
        from core.parse.reference_readers import validate_parse

        if (bibliographic_parse.get("status") == "parsed"
                and not bibliographic_parse.get("conflicts")
                and validate_parse(bibliographic_parse, raw_entry)):
            fields = bibliographic_parse.get("fields", {})
            for field_name in ("booktitle", "journal"):
                field = fields.get(field_name) if isinstance(fields, Mapping) else None
                spans = field.get("spans") if isinstance(field, Mapping) else None
                value = field.get("value") if isinstance(field, Mapping) else None
                expected_rule = f"bibtex-literal-{field_name}"
                if (isinstance(value, str) and value.strip() and isinstance(spans, list) and len(spans) == 1
                        and field.get("rule") == expected_rule and isinstance(spans[0], Mapping)
                        and spans[0].get("raw_value") == value
                        and raw_entry[spans[0].get("start", -1):spans[0].get("end", -1)] == value):
                    cited_venue = value
                    break
    cited_year = display(parsed.get("year"))
    # Raw citation text is shown only when the parsed citation fields are absent.
    if not any((cited_title, cited_authors, cited_venue, cited_year)):
        cited_title = display(parsed.get("raw_entry") or parsed.get("normalized_raw_entry"))
    observed_venue = display(selected_venue)
    doi_url = f"https://doi.org/{quote(doi, safe='/().;:+-_')}"
    if _registered_doi_url(doi_url) is None:
        return ""
    rows = [
        (text["summary_selected_record_title"], cited_title, receipt["selected_title"]),
        (text["summary_selected_record_authors"], cited_authors, "; ".join(record_authors)),
        (text["summary_selected_record_venue"], cited_venue, observed_venue),
    ]
    if observed_year is not None:
        rows.append((text["summary_selected_record_year"], cited_year, str(observed_year)))
    body = "".join(
        "<tr>"
        f"<td class='metadata-label' valign='top'>{escape(label)}</td>"
        f"<td class='metadata-value' valign='top'>{escape(cited) or escape(text['summary_not_recorded'])}</td>"
        f"<td class='metadata-value' valign='top'>{escape(observed) or escape(text['summary_not_recorded'])}</td>"
        "</tr>"
        for label, cited, observed in rows
    )
    header = (
        "<tr><th></th>"
        f"<th>{escape(text['summary_selected_record_citation'])}</th>"
        f"<th>{escape(text['summary_selected_record_heading'])}</th></tr>"
    )
    return (
        "<div class='selected-record-comparison'>"
        f"<p><strong>{escape(text['summary_selected_record_heading'])}</strong></p>"
        "<table class='metadata' width='100%' cellspacing='0' cellpadding='0'>"
        f"<thead>{header}</thead><tbody>{body}</tbody></table>"
        f"<p>{escape(text['summary_selected_record_disclaimer'])}</p>"
        f"<p><a href='{escape(doi_url, quote=True)}'>{escape(text['summary_selected_record_link'])}</a></p>"
        "</div>"
    )
