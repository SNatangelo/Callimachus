# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Qualify a display-only title difference within a bound selected edition."""

from __future__ import annotations

from datetime import datetime
import hashlib
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree

from core.resolve.matching.coordinates import _coordinate_comparison_value
from core.resolve.matching.titles import _titles_exactly_match
from core.selected_metadata_receipt import selected_metadata_receipt_matches


REASON = "title_differs_in_confirmed_edition"
_ATOM = "http://www.w3.org/2005/Atom"
_ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?/\d{7})v[1-9]\d*$", re.I)
_SHA256 = re.compile(r"[a-f0-9]{64}\Z")
_SOURCE_FIELDS = {"title", "year", "doi", "journal", "booktitle"}


def _doi_key(value: object) -> str | None:
    if type(value) is not str:
        return None
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.strip(), flags=re.I)
    return value.casefold() if re.fullmatch(r"10\.\d{4,9}/[^\s<>\x00-\x1f]+", value, re.I) else None


def _same_byline(cited: object, recorded: object) -> bool:
    from core.resolve.bibliographic_reconciliation import _authors_status

    return _authors_status(
        cited, recorded, allow_omitted_middle_initial=False,
    ) == ("match", "authors_declared_lists_match")


def _crossref_byline(cited: object, recorded: object) -> bool:
    """Allow only the normal uniquely paired middle-initial omission rule."""
    from core.resolve.bibliographic_reconciliation import _authors_status

    status, reason = _authors_status(cited, recorded)
    return status == "match" and reason in {
        "authors_declared_lists_match", "authors_middle_initial_omission_match",
    }


def _source_citation(ref: dict, *, compact_projection: bool = False) -> dict | None:
    """Bind the selected title comparison to a closed raw citation and Parse DTO."""
    from core.resolve.evidence import proceedings_venue

    raw = ref.get("raw_entry")
    if not isinstance(raw, str):
        return None
    if (
        ref.get("cited_coordinates")
        or any(ref.get(key) for key in ("url", "pmid", "pmcid", "isbn", "issue", "volume", "pages", "edition"))
    ):
        return None

    bibtex = proceedings_venue._BIBTEX_TYPE.match(raw)
    if bibtex:
        fields = proceedings_venue._read_closed_bibtex_fields(raw)
        if (
            not fields or fields.keys() - (_SOURCE_FIELDS | {"author"})
            or not {"title", "author", "year", "doi"} <= fields.keys()
        ):
            return None
        title = proceedings_venue._literal(fields, "title")
        byline = proceedings_venue._literal(fields, "author")
        year_text = proceedings_venue._literal(fields, "year")
        doi = proceedings_venue._literal(fields, "doi")
        authors = proceedings_venue._bibtex_authors(byline) if byline else None
        if authors is None and byline and not proceedings_venue._AUTHOR_PLACEHOLDER.search(byline):
            authors = byline.split(" and ")
        journal = proceedings_venue._literal(fields, "journal", required=False)
        booktitle = proceedings_venue._literal(fields, "booktitle", required=False)
        if ("journal" in fields and not journal) or ("booktitle" in fields and not booktitle):
            return None
        entry_type = bibtex.group(1).casefold()
        if bool(journal) == bool(booktitle):
            if journal or booktitle:
                return None
            source_field = None
        else:
            source_field = "journal" if journal else "booktitle"
        venue = journal or booktitle
        if not re.fullmatch(r"(?:19|20)\d{2}", year_text or ""):
            return None
        year = int(year_text)
    else:
        parsed = proceedings_venue._verified_native_parse(ref, raw)
        if not parsed or parsed.get("status") != "parsed":
            return None
        fields = parsed.get("fields")
        if not isinstance(fields, dict) or fields.keys() - (_SOURCE_FIELDS | {"authors"}):
            return None
        title = (fields.get("title") or {}).get("value")
        authors = (fields.get("authors") or {}).get("value")
        year = (fields.get("year") or {}).get("value")
        doi = (fields.get("doi") or {}).get("value")
        journal = (fields.get("journal") or {}).get("value")
        booktitle = (fields.get("booktitle") or {}).get("value")
        if bool(journal) == bool(booktitle):
            if journal or booktitle:
                return None
            source_field = None
        else:
            source_field = "journal" if journal else "booktitle"
        venue = journal or booktitle
        entry_type = "article" if journal else "inproceedings" if booktitle else "article"

    source_doi = _doi_key(doi)
    ref_doi = _doi_key(ref.get("doi"))
    cited_title = ref.get("title")
    ref_authors = ref.get("authors")
    if (
        type(year) is not int or not 1000 <= year <= 9999 or ref.get("year") != year
        or not isinstance(title, str) or not isinstance(cited_title, str)
        or not _titles_exactly_match(title, cited_title, allow_joined=False)
        or not isinstance(authors, (list, tuple)) or not authors
        or not ((compact_projection and ref_authors is None) or _same_byline(authors, ref_authors))
        or not source_doi or source_doi != ref_doi
        or not isinstance(venue, (str, type(None)))
    ):
        return None
    venue_key = _coordinate_comparison_value("container", venue) if venue else None
    for key in ("venue", "journal", "booktitle"):
        claimed_venue = ref.get(key)
        if claimed_venue and (
            not isinstance(claimed_venue, str)
            or not venue_key
            or _coordinate_comparison_value("container", claimed_venue) != venue_key
        ):
            return None
    if venue is None and any(ref.get(key) for key in ("venue", "journal", "booktitle")):
        return None
    try:
        from core.resolve.bibliographic_adjudication import _source_doi_consistent

        if _source_doi_consistent(ref) is not True:
            return None
    except (ImportError, TypeError, ValueError):
        return None
    return {
        "title": cited_title,
        "year": year,
        "doi": source_doi,
        "authors": list(authors),
        "entry_type": entry_type,
        "venue": venue,
        "container_field": source_field,
    }


def recorded_title_citation_matches(reference: dict, fields: dict) -> bool:
    """Recheck the effective citation, including fields omitted by the compact Sources DTO."""
    source = _source_citation(reference, compact_projection=True)
    if source is None:
        return False
    authors = fields.get("authors", {}).get("cited")
    year = fields.get("year", {}).get("cited")
    venue = fields.get("venue", {}).get("cited")
    return (
        isinstance(authors, str) and _same_byline(source["authors"], authors.split("; "))
        and str(source["year"]) == year
        and _coordinate_comparison_value("container", source["venue"] or "")
        == _coordinate_comparison_value("container", venue or "")
    )


def _adjudication_is_identified(selected: dict) -> bool:
    profile = selected.get("evidence_profile")
    adjudication = profile.get("bibliographic_adjudication") if isinstance(profile, dict) else None
    identity = selected.get("identity")
    return bool(
        selected.get("status") == "resolved"
        and selected.get("identity_state") in {"resolved_strong_declared", "resolved_strong_discovered"}
        and isinstance(identity, dict) and identity.get("is_strong") is True
        and isinstance(adjudication, dict)
        and adjudication.get("identity_status") == "identified"
        and not adjudication.get("refutations")
    )


def _has_title_alias_or_translation(ref: dict, selected: dict, cited_title: str) -> bool:
    if _titles_exactly_match(cited_title, selected.get("matched_title")):
        return True
    try:
        from core.resolve.evidence.title_records import selected_title_aliases

        if any(
            _titles_exactly_match(cited_title, item.get("title"))
            for item in selected_title_aliases(ref, selected)
        ):
            return True
    except (TypeError, ValueError):
        return True
    discrepancy = selected.get("title_discrepancy")
    if isinstance(discrepancy, dict) and discrepancy.get("kind") in {
        "probable_translation", "language_undetermined",
    }:
        return True
    return False


def _crossref_edition_kind_matches(source: dict, kind: object, containers: list[str]) -> bool:
    if source["entry_type"] in {"inproceedings", "conference"}:
        serial = any(
            re.match(r"^Proceedings of\b.*\b(?:Conference|Congress|Symposium|Workshop)\b", value, re.I)
            for value in containers
        )
        return source["container_field"] == "booktitle" and (kind == "proceedings-article" or serial)
    return source["entry_type"] == "article" and source["container_field"] == "journal" and kind == "journal-article"


def _crossref_venue_is_bound(source: dict, work: dict, selected: dict) -> bool:
    containers = work.get("container-title")
    short_names = work.get("short-container-title") or []
    if (
        not isinstance(containers, list) or not containers
        or not all(isinstance(value, str) and value.strip() for value in containers)
        or not isinstance(short_names, list)
        or not all(isinstance(value, str) and value.strip() for value in short_names)
    ):
        return False
    normalized = lambda value: _coordinate_comparison_value("container", value) if isinstance(value, str) else None
    if not any(normalized(selected.get("matched_venue")) == normalized(value) for value in containers):
        return False
    kind = work.get("type")
    if not _crossref_edition_kind_matches(source, kind, containers):
        return False
    declared = [*containers, *short_names]
    if kind == "proceedings-article":
        declared.extend(
            match.group(1) for value in containers if isinstance(value, str)
            if (match := re.search(r"\(([A-Z][A-Z0-9/-]+)\)$", value))
        )
    source_venue = normalized(source.get("venue"))
    return bool(source_venue and source_venue in {normalized(value) for value in declared})


def _crossref_observation(ref: dict, selected: dict, context: object, source: dict) -> dict | None:
    if not isinstance(context, dict):
        return None
    from core.resolve.providers._crossref.coverage import _candidate_years
    from core.resolve.providers.crossref_metadata import (
        _crossref_author_record, _crossref_complete_title, _crossref_primary_title,
    )

    identity = selected.get("identity") or {}
    doi = source["doi"]
    work = context.get("work")
    receipt = selected_metadata_receipt_matches(selected)
    if (
        selected.get("via") not in {"crossref", "crossref+doi.org"}
        or selected.get("identity_state") != "resolved_strong_declared"
        or selected.get("resolution_basis") != "doi"
        or identity.get("scheme") != "doi" or _doi_key(identity.get("value")) != doi
        or context.get("record_id") != doi or _doi_key(work.get("DOI") if isinstance(work, dict) else None) != doi
        or not isinstance(context.get("response_sha256"), str)
        or not _SHA256.fullmatch(context["response_sha256"])
        or not receipt or receipt["provider"] != "crossref"
        or receipt["record_identity"] != {"scheme": "doi", "value": doi}
        or receipt["selected_title"] != selected.get("matched_title")
        or selected.get("matched_year") != source["year"]
        or not isinstance(work, dict)
    ):
        return None
    title = _crossref_complete_title(work)
    primary_title = _crossref_primary_title(work)
    authors = [_crossref_author_record(author) for author in work.get("author") or ()]
    projection = receipt["author_projection"]
    if (
        not title or title != selected.get("matched_title")
        or _titles_exactly_match(source["title"], primary_title)
        or work.get("type") not in {"journal-article", "proceedings-article"}
        or work.get("type") != selected.get("work_type")
        or not isinstance(work.get("publisher"), str) or not work["publisher"].strip()
        or work["publisher"] != selected.get("matched_publisher")
        or _candidate_years(work) != {source["year"]}
        or not _crossref_venue_is_bound(source, work, selected)
        or projection["source_field"] != "author" or not projection["projection_lossless"]
        or not projection["order_preserved"] or not projection["source_array_present"]
        or not authors or any(author is None for author in authors)
        or authors != projection["records"]
        or not _crossref_byline(source["authors"], authors)
    ):
        return None
    return {
        "cited": source["title"], "observed": title, "status": "mismatch", "reason": REASON,
        "provenance": {
            "provider": "crossref", "record_scheme": "doi",
            "record_value": doi,
            "metadata_field": "title[0]" if title == primary_title else "title[0]+subtitle[0]",
        },
    }


def exact_arxiv_entry_context(response_body: bytes | str, *, requested_version: str) -> dict | None:
    """Return one hashed, version-bound entry from the exact arXiv id_list response."""
    if type(requested_version) is not str or not _ARXIV_ID.fullmatch(requested_version):
        return None
    try:
        root = ElementTree.fromstring(response_body)
    except (ElementTree.ParseError, TypeError, ValueError):
        return None
    if root.tag != "{" + _ATOM + "}feed":
        return None
    entries = root.findall(f"{{{_ATOM}}}entry")
    if len(entries) != 1:
        return None
    entry = entries[0]
    nodes = {name: entry.findall(f"{{{_ATOM}}}{name}") for name in ("id", "title", "published")}
    if any(len(values) != 1 or len(values[0]) != 0 for values in nodes.values()):
        return None
    entry_id = nodes["id"][0].text
    if not isinstance(entry_id, str):
        return None
    try:
        parsed_id = urlsplit(entry_id)
    except ValueError:
        return None
    if (
        parsed_id.scheme.casefold() not in {"http", "https"}
        or parsed_id.netloc.casefold() not in {"arxiv.org", "export.arxiv.org"}
        or parsed_id.query or parsed_id.fragment
        or parsed_id.path.casefold() != f"/abs/{requested_version}".casefold()
    ):
        return None
    title = nodes["title"][0].text
    published = nodes["published"][0].text
    if not isinstance(title, str) or not title.strip() or "\x00" in title:
        return None
    if not isinstance(published, str):
        return None
    try:
        published_date = datetime.fromisoformat(published[:-1] + "+00:00" if published.endswith("Z") else published)
    except ValueError:
        return None
    if published_date.tzinfo is None:
        return None
    authors = []
    from core.resolve.providers.arxiv import _complete_author_name

    for author in entry.findall(f"{{{_ATOM}}}author"):
        names = author.findall(f"{{{_ATOM}}}name")
        if len(names) != 1 or len(names[0]) != 0 or not _complete_author_name(names[0].text):
            return None
        authors.append(names[0].text.strip())
    if not authors:
        return None
    raw = response_body if isinstance(response_body, bytes) else response_body.encode("utf-8")
    return {
        "record_id": requested_version, "entry_id": entry_id,
        "title": re.sub(r"\s+", " ", title.strip()), "published": published,
        "authors": authors, "entry_count": 1, "response_sha256": hashlib.sha256(raw).hexdigest(),
    }


def _arxiv_attempt_is_bound(
    selected: dict, record_id: str, *, expected_year: int | None = None,
) -> bool:
    attempts = [
        attempt for attempt in selected.get("attempts") or ()
        if isinstance(attempt, dict) and attempt.get("via") == "arxiv_search"
        and attempt.get("status") == "resolved"
        and attempt.get("matched_title") == selected.get("matched_title")
    ]
    if len(attempts) != 1:
        return False
    if expected_year is not None:
        attempt = attempts[0]
        metadata = attempt.get("metadata_match")
        observed_year = (
            metadata.get("matched_year") if isinstance(metadata, dict)
            else attempt.get("matched_year")
        )
        if observed_year is not None and observed_year != expected_year:
            return False
    exact_links = {
        f"https://arxiv.org/{path}" for path in (
            f"pdf/{record_id}.pdf", f"abs/{record_id}", f"html/{record_id}",
        )
    }
    result_links = {item.get("url") for item in selected.get("fulltext_links") or () if isinstance(item, dict)}
    attempt_links = {item.get("url") for item in attempts[0].get("fulltext_links") or () if isinstance(item, dict)}
    return bool(exact_links & result_links & attempt_links)


def _arxiv_entry_id_is_bound(entry_id: object, record_id: str) -> bool:
    if type(entry_id) is not str:
        return False
    try:
        parsed = urlsplit(entry_id)
    except ValueError:
        return False
    return bool(
        parsed.scheme.casefold() in {"http", "https"}
        and parsed.netloc.casefold() in {"arxiv.org", "export.arxiv.org"}
        and parsed.path.casefold() == f"/abs/{record_id}".casefold()
        and not parsed.query and not parsed.fragment
    )


def _arxiv_observation(ref: dict, selected: dict, context: object, source: dict) -> dict | None:
    if not isinstance(context, dict) or source["entry_type"] != "article" or source["venue"] is not None:
        return None
    from core.resolve.providers.arxiv import _arxiv_id_from_doi

    identity = selected.get("identity") or {}
    record_id = identity.get("value")
    if (
        selected.get("via") != "arxiv_search" or selected.get("resolution_basis") != "metadata_search"
        or identity.get("scheme") != "arxiv_id" or type(record_id) is not str
        or not _ARXIV_ID.fullmatch(record_id)
        or _arxiv_id_from_doi(source["doi"]) != record_id
        or source["doi"] != f"10.48550/arxiv.{record_id}".casefold()
        or context.get("record_id") != record_id or context.get("entry_count") != 1
        or not _arxiv_entry_id_is_bound(context.get("entry_id"), record_id)
        or context.get("title") != selected.get("matched_title")
        or not isinstance(context.get("response_sha256"), str)
        or not _SHA256.fullmatch(context["response_sha256"])
        or not _arxiv_attempt_is_bound(selected, record_id, expected_year=source["year"])
    ):
        return None
    from core.resolve.providers.arxiv import _complete_author_name

    try:
        published = datetime.fromisoformat(
            context["published"][:-1] + "+00:00"
            if context["published"].endswith("Z") else context["published"]
        )
    except (AttributeError, TypeError, ValueError):
        return None
    authors = context.get("authors")
    if (
        published.tzinfo is None or published.year != source["year"]
        or not isinstance(authors, list) or not authors
        or any(not _complete_author_name(name) for name in authors)
        or not _same_byline(source["authors"], authors)
    ):
        return None
    return {
        "cited": source["title"], "observed": context["title"], "status": "mismatch", "reason": REASON,
        "provenance": {
            "provider": "arxiv", "record_scheme": "arxiv_id",
            "record_value": record_id, "metadata_field": "atom:title",
        },
    }


def certified_same_edition_title_observation(
    reference: dict, selected_resolution: dict, context: object,
) -> dict | None:
    """Return a title mismatch advisory only for the bound direct edition evidence."""
    if not isinstance(reference, dict) or not isinstance(selected_resolution, dict):
        return None
    if not _adjudication_is_identified(selected_resolution):
        return None
    source = _source_citation(reference)
    if source is None or _has_title_alias_or_translation(reference, selected_resolution, source["title"]):
        return None
    if selected_resolution.get("via") in {"crossref", "crossref+doi.org"}:
        return _crossref_observation(reference, selected_resolution, context, source)
    if selected_resolution.get("via") == "arxiv_search":
        return _arxiv_observation(reference, selected_resolution, context, source)
    return None


def retained_same_edition_title_observation(
    reference: dict, selected_resolution: dict, previous_field: object,
) -> dict | None:
    """Retain a persisted advisory only while its citation and selected identity still bind."""
    if not isinstance(previous_field, dict) or set(previous_field) != {
        "cited", "observed", "status", "reason", "provenance",
    }:
        return None
    provenance = previous_field.get("provenance")
    if (
        previous_field.get("status") != "mismatch" or previous_field.get("reason") != REASON
        or not isinstance(provenance, dict) or set(provenance) != {
            "provider", "record_scheme", "record_value", "metadata_field",
        }
    ):
        return None
    if not _adjudication_is_identified(selected_resolution):
        return None
    source = _source_citation(reference)
    if source is None or _has_title_alias_or_translation(reference, selected_resolution, source["title"]):
        return None
    if (
        previous_field.get("cited") != source["title"]
        or previous_field.get("observed") != selected_resolution.get("matched_title")
    ):
        return None
    provider = provenance.get("provider")
    identity = selected_resolution.get("identity") or {}
    if provider == "crossref":
        if selected_resolution.get("identity_state") != "resolved_strong_declared":
            return None
        receipt = selected_metadata_receipt_matches(selected_resolution)
        doi = source["doi"]
        if (
            provenance.get("record_scheme") != "doi" or provenance.get("record_value") != doi
            or provenance.get("metadata_field") not in {"title[0]", "title[0]+subtitle[0]"}
            or selected_resolution.get("via") not in {"crossref", "crossref+doi.org"}
            or selected_resolution.get("resolution_basis") != "doi"
            or identity.get("scheme") != "doi" or _doi_key(identity.get("value")) != doi
            or not receipt or receipt["provider"] != "crossref"
            or receipt["record_identity"] != {"scheme": "doi", "value": doi}
            or receipt["selected_title"] != selected_resolution.get("matched_title")
            or selected_resolution.get("matched_year") != source["year"]
            or selected_resolution.get("work_type") not in {"journal-article", "proceedings-article"}
            or not selected_resolution.get("matched_publisher")
            or not isinstance(selected_resolution.get("matched_venue"), str)
            or not selected_resolution["matched_venue"].strip()
            or not _crossref_edition_kind_matches(
                source, selected_resolution["work_type"], [selected_resolution["matched_venue"]],
            )
        ):
            return None
    elif provider == "arxiv":
        record_id = identity.get("value")
        if (
            provenance != {
                "provider": "arxiv", "record_scheme": "arxiv_id", "record_value": record_id,
                "metadata_field": "atom:title",
            }
            or selected_resolution.get("via") != "arxiv_search"
            or selected_resolution.get("resolution_basis") != "metadata_search"
            or selected_resolution.get("identity_state") not in {
                "resolved_strong_declared", "resolved_strong_discovered",
            }
            or identity.get("scheme") != "arxiv_id" or type(record_id) is not str
            or not _ARXIV_ID.fullmatch(record_id)
            or _doi_key(source["doi"]) != f"10.48550/arxiv.{record_id}".casefold()
            or source["entry_type"] != "article" or source["venue"] is not None
            or not _arxiv_attempt_is_bound(
                selected_resolution, record_id, expected_year=source["year"],
            )
        ):
            return None
    else:
        return None
    return previous_field


def attach_same_edition_title_observation(reference: dict, selected_resolution: dict, context: object) -> None:
    observation = certified_same_edition_title_observation(reference, selected_resolution, context)
    if observation is None:
        return
    from core.resolve.bibliographic_reconciliation import (
        _replace_integrity_field,
        reconcile_bibliographic_metadata,
    )

    report = selected_resolution.get("bibliographic_integrity")
    if not isinstance(report, dict):
        report = reconcile_bibliographic_metadata(reference, selected_resolution)
    selected_resolution["bibliographic_integrity"] = _replace_integrity_field(report, "title", observation)
