# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Venue, publication-year, published-edition and proceedings cards of the source summary."""
from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any
from urllib.parse import quote
import re

from core.gui.sources.summary_text import _normalized_doi, _registered_doi_url


_DBLP_VENUE_REASONS = {
    "venue_dblp_confirmed", "venue_dblp_other_edition", "venue_dblp_other_venue",
    "venue_dblp_sibling_track", "venue_dblp_corr_only", "venue_dblp_absent_from_complete_index",
}


def _dblp_venue_html(venue: Mapping[str, Any], parsed: Mapping[str, Any], text: Mapping[str, str]) -> str:
    """Render a DBLP venue proof only while it still describes the current cited venue."""
    provenance = venue.get("provenance")
    cited, observed = venue.get("cited"), venue.get("observed")
    current = next(
        (" ".join(v.split()) for k in ("booktitle", "journal")
         if isinstance(v := parsed.get(k), str) and v.strip()), None,
    )
    if (venue.get("reason") not in _DBLP_VENUE_REASONS
            or not isinstance(provenance, Mapping) or provenance.get("provider") != "dblp"
            or not isinstance(cited, str) or current is None or " ".join(cited.split()) != current):
        return ""
    shown = ""
    if isinstance(observed, str) and observed.strip():
        shown = (f"<p><strong>{escape(text['summary_venue_dblp_observed'])}:</strong> "
                 f"{escape(observed.strip())}</p>")
    return (
        "<div class='venue-integrity-observation'>"
        f"<p><strong>{escape(text['summary_venue_integrity_cited'])}:</strong> {escape(current)}</p>"
        f"{shown}<p>{escape(text['summary_venue_dblp_' + venue['reason'][len('venue_dblp_'):]])}</p>"
        "</div>"
    )


def _series_difference_html(venue: Mapping[str, Any], parsed: Mapping[str, Any], text: Mapping[str, str]) -> str:
    """Render a cited-versus-registered series difference for the current cited venue only."""
    cited, observed = venue.get("cited"), venue.get("observed")
    current = next(
        (" ".join(v.split()) for k in ("booktitle", "journal")
         if isinstance(v := parsed.get(k), str) and v.strip()), None,
    )
    if (venue.get("status") != "unverified" or not isinstance(cited, str) or current is None
            or " ".join(cited.split()) != current
            or not isinstance(observed, str) or not observed.strip()):
        return ""
    return (
        "<div class='venue-integrity-observation'>"
        f"<p><strong>{escape(text['summary_venue_integrity_cited'])}:</strong> {escape(current)}</p>"
        f"<p><strong>{escape(text['summary_venue_integrity_observed'])}:</strong> "
        f"{escape(observed.strip())}</p>"
        f"<p>{escape(text['summary_venue_registered_series_differs'])}</p>"
        "</div>"
    )


def _venue_integrity_html(
    row: Mapping[str, Any], parsed: Mapping[str, Any], resolved: Mapping[str, Any],
    text: Mapping[str, str],
) -> str:
    integrity = resolved.get("bibliographic_integrity")
    integrity = integrity if isinstance(integrity, Mapping) else {}
    fields = integrity.get("fields")
    fields = fields if isinstance(fields, Mapping) else {}
    venue = fields.get("venue")
    if isinstance(venue, Mapping) and str(venue.get("reason") or "").startswith("venue_dblp_"):
        return _dblp_venue_html(venue, parsed, text)
    if isinstance(venue, Mapping) and venue.get("reason") == "venue_registered_series_differs":
        return _series_difference_html(venue, parsed, text)
    if not isinstance(venue, Mapping) or (
        venue.get("status") != "unverified"
        or venue.get("reason") != "registered_doi_venue_name_differs"
    ):
        return ""

    cited, observed = venue.get("cited"), venue.get("observed")
    provenance = venue.get("provenance")
    if (not isinstance(cited, str) or not cited.strip()
            or not isinstance(observed, str) or not observed.strip()
            or not isinstance(provenance, Mapping)
            or provenance.get("provider") != "crossref"
            or provenance.get("record_scheme") != "doi"
            or provenance.get("metadata_field") != "container-title[0]"):
        return ""

    record_doi = _normalized_doi(provenance.get("record_value"))
    if record_doi is None:
        return ""
    from core.resolve.evidence.doi_venue_observation import recorded_venue_citation_matches

    if not recorded_venue_citation_matches(dict(parsed), dict(resolved), dict(venue)):
        return ""
    persisted_dois = [
        _normalized_doi(value) for value in (
            parsed.get("doi"), row.get("doi"),
            (resolved.get("identifiers") or {}).get("doi")
            if isinstance(resolved.get("identifiers"), Mapping) else None,
            (resolved.get("resolved_identifier") or {}).get("value")
            if isinstance(resolved.get("resolved_identifier"), Mapping)
            and (resolved.get("resolved_identifier") or {}).get("type") == "doi"
            else None,
        ) if value not in (None, "")
    ]
    if resolved.get("via") == "crossref_metadata":
        # The citation has no DOI on this qualified discovery path. Its
        # validated selected-record receipt supplies the record anchor instead.
        receipt = resolved.get("selected_metadata_receipt") or {}
        identity = receipt.get("record_identity") or {}
        if identity.get("scheme") == "doi":
            persisted_dois.append(_normalized_doi(identity.get("value")))
    if (not persisted_dois or any(value != record_doi for value in persisted_dois)
            or (not _normalized_doi(parsed.get("doi")) and len(persisted_dois) < 2)):
        return ""

    doi_url = f"https://doi.org/{quote(record_doi, safe='/().;:+-_')}"
    if _registered_doi_url(doi_url) is None:
        return ""
    return (
        "<div class='venue-integrity-observation'>"
        f"<p><strong>{escape(text['summary_venue_integrity_cited'])}:</strong> "
        f"{escape(cited.strip())}</p>"
        f"<p><strong>{escape(text['summary_venue_integrity_observed'])}:</strong> "
        f"{escape(observed.strip())}</p>"
        f"<p>{escape(text['summary_venue_integrity_unverified'])}</p>"
        f"<p><a href='{escape(doi_url, quote=True)}'>{escape(text['summary_venue_integrity_doi_link'])}</a></p>"
        "</div>"
    )


def _publication_year_integrity_html(
    row: Mapping[str, Any], parsed: Mapping[str, Any], resolved: Mapping[str, Any],
    text: Mapping[str, str],
) -> str:
    integrity = resolved.get("bibliographic_integrity")
    fields = integrity.get("fields") if isinstance(integrity, Mapping) else None
    year = fields.get("year") if isinstance(fields, Mapping) else None
    if (
        isinstance(year, Mapping) and year.get("status") == "unverified"
        and year.get("reason") == "year_in_future" and year.get("cited") is not None
    ):
        return (
            "<div class='publication-year-integrity-observation'>"
            f"<p>{escape(text['summary_year_in_future'])}</p>"
            f"<p><strong>{escape(text['summary_cited_publication_year'])}:</strong> "
            f"{escape(str(year['cited']))}</p>"
            + (
                f"<p><strong>{escape(text['summary_record_publication_year'])}:</strong> "
                f"{escape(str(year['observed']))}</p>"
                if year.get("observed") is not None else ""
            )
            + "</div>"
        )
    if not isinstance(year, Mapping) or (
        year.get("status") != "unverified"
        or year.get("reason") != "registered_doi_publication_year_differs"
    ):
        return ""
    from core.resolve.evidence.doi_venue_observation import recorded_publication_year_citation_matches

    if not recorded_publication_year_citation_matches(dict(parsed), dict(resolved), dict(year)):
        return ""
    provenance = year.get("provenance")
    record_doi = _normalized_doi(provenance.get("record_value")) if isinstance(provenance, Mapping) else None
    if record_doi is None:
        return ""
    identifiers = resolved.get("identifiers")
    resolved_identifier = resolved.get("resolved_identifier")
    persisted_dois = [
        _normalized_doi(value) for value in (
            parsed.get("doi"), row.get("doi"),
            identifiers.get("doi") if isinstance(identifiers, Mapping) else None,
            resolved_identifier.get("value") if isinstance(resolved_identifier, Mapping)
            and resolved_identifier.get("type") == "doi" else None,
        ) if value not in (None, "")
    ]
    if not persisted_dois or any(value != record_doi for value in persisted_dois):
        return ""
    doi_url = f"https://doi.org/{quote(record_doi, safe='/().;:+-_')}"
    if _registered_doi_url(doi_url) is None:
        return ""
    return (
        "<div class='publication-year-integrity-observation'>"
        f"<p>{escape(text['summary_registered_publication_year_differs'])}</p>"
        f"<p><strong>{escape(text['summary_cited_publication_year'])}:</strong> "
        f"{escape(str(year['cited']))}</p>"
        f"<p><strong>{escape(text['summary_registered_publication_year'])}:</strong> "
        f"{escape(str(year['observed']))}</p>"
        f"<p><a href='{escape(doi_url, quote=True)}'>{escape(text['summary_venue_integrity_doi_link'])}</a></p>"
        "</div>"
    )


def _published_edition_html(parsed: Mapping[str, Any], resolved: Mapping[str, Any], text: Mapping[str, str]) -> str:
    from core.resolve.evidence.published_edition import edition_data_differ, observation_matches_context

    observation = resolved.get("published_edition_observation")
    if not observation_matches_context(dict(parsed), dict(resolved), observation):
        return ""
    contrast = edition_data_differ(observation)
    publication, cited = observation["publication"], observation["cited"]
    registration = observation["sources"][0]
    heading_key = "summary_published_edition_contrast" if contrast else "summary_published_edition"
    scope_key = "summary_published_edition_contrast_scope" if contrast else "summary_published_edition_scope"
    coordinates = ""
    if publication["volume"] is not None and publication["pages"] is not None:
        series = "PMLR" if publication["url"].startswith("https://proceedings.mlr.press/") else "NeurIPS"
        coordinates = f" · {series} {publication['volume']}:{escape(publication['pages'])}"
    return (
        "<div class='published-edition-observation'>"
        f"<p><strong>{escape(text[heading_key])}</strong></p>"
        f"<p>{escape(text[scope_key])}</p>"
        f"<p>{escape(text['summary_citation'])}: {escape(cited['venue'])} {cited['year']}</p>"
        f"<p><a href='{escape(publication['url'], quote=True)}'>"
        f"{escape(publication['venue'])} {publication['year']}</a>{coordinates}</p>"
        f"<p><a href='{escape(registration['request_url'], quote=True)}'>"
        f"{escape(text['summary_preprint_registration'])}</a></p></div>"
    )


def _proceedings_venue_html(resolved: Mapping[str, Any], text: Mapping[str, str]) -> str:
    from core.infra.db.venue_notice_storage import validate

    try:
        notice = validate(resolved.get("venue_notice"))
    except ValueError:
        return ""
    if notice is None:
        return ""
    consulted = notice["consulted_catalog"]
    documented = notice["documented_publication"]
    return (
        "<div class='venue-integrity-observation'>"
        f"<p>{escape(text['summary_proceedings_no_match'])}</p>"
        f"<p><strong>{escape(text['summary_proceedings_consulted'])}:</strong> "
        f"<a href='{escape(consulted['url'], quote=True)}'>"
        f"{escape(consulted['venue'])} {consulted['year']}</a></p>"
        f"<p><strong>{escape(text['summary_proceedings_documented'])}:</strong> "
        f"<a href='{escape(documented['url'], quote=True)}'>"
        f"{escape(documented['venue'])} {documented['year']}</a></p>"
        "</div>"
    )


def _cited_venue_unverified(
    parsed: Mapping[str, Any], resolved: Mapping[str, Any],
) -> str | None:
    """Return only source-grounded venue text for a matching arXiv preprint."""
    if resolved.get("status") != "resolved" or resolved.get("via") != "arxiv_search":
        return None
    from core.resolve.providers.arxiv import _arxiv_id_from_doi
    from core.resolve.bibliographic_adjudication import _is_repository_citation_label
    from core.parse.reference_readers import literal_bibtex_cited_venue

    record_id = _arxiv_id_from_doi(_normalized_doi(parsed.get("doi")))
    if not record_id:
        return None
    cited_title = parsed.get("title")
    matched_title = resolved.get("matched_title")
    if not isinstance(cited_title, str) or not cited_title.strip() or not isinstance(matched_title, str):
        return None
    if re.sub(r"\s+", " ", cited_title).strip() != re.sub(r"\s+", " ", matched_title).strip():
        return None

    integrity = resolved.get("bibliographic_integrity")
    identity = resolved.get("identity")
    if isinstance(identity, Mapping):
        if (
            identity.get("is_strong") is not True
            or identity.get("scheme") != "arxiv_id"
            or str(identity.get("value") or "").casefold() != record_id
        ):
            return None
    else:
        # Reopened runs expose this identity through the saved assessment and
        # the bound arXiv attempt, rather than a standalone arXiv identity DTO.
        if (
            not isinstance(integrity, Mapping)
            or integrity.get("source_identity") not in {"identified", "identified_with_errors"}
            or integrity.get("source_identity_state") not in {
                "resolved_strong_declared", "resolved_strong_discovered",
            }
        ):
            return None
        from core.resolve.evidence.same_edition_title import _arxiv_attempt_is_bound

        if not _arxiv_attempt_is_bound(resolved, record_id):
            return None

    fields = integrity.get("fields") if isinstance(integrity, Mapping) else None
    venue_integrity = fields.get("venue") if isinstance(fields, Mapping) else None
    profile = resolved.get("evidence_profile")
    metadata_match = profile.get("metadata_match") if isinstance(profile, Mapping) else None
    if (
        resolved.get("matched_venue") not in (None, "")
        or (isinstance(venue_integrity, Mapping) and venue_integrity.get("observed") not in (None, ""))
        or (isinstance(metadata_match, Mapping) and metadata_match.get("matched_venue") not in (None, ""))
    ):
        return None

    raw_entry = parsed.get("raw_entry") or parsed.get("normalized_raw_entry")
    if not isinstance(raw_entry, str):
        return None
    venue = literal_bibtex_cited_venue(parsed.get("bibliographic_parse"), raw_entry)
    if venue is None or _is_repository_citation_label(venue):
        return None
    label, _, locator = " ".join(venue.split()).rpartition(" ")
    label = re.sub(r"\s+(?:arxiv:|abs/)$", "", label, flags=re.I)
    locator = re.sub(r"^(?:arxiv:|abs/)", "", locator, flags=re.I)
    if _is_repository_citation_label(label) and _arxiv_id_from_doi(f"10.48550/arxiv.{locator}"):
        return None
    return venue
