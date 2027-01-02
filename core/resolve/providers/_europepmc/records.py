# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Europe PMC record normalisation, projection and richness selection."""

from __future__ import annotations

import re
from core.selected_metadata_receipt import build_selected_metadata_receipt

from .constants import _ABSTRACT_ONLY_TYPES


def _normalize_pmcid(value: object) -> str | None:
    """Return the canonical PMC identifier, or ``None`` for an invalid one."""
    text = str(value or "").strip()
    if not text:
        return None
    match = re.fullmatch(
        r"(?:https?://(?:(?:www\.)?ncbi\.nlm\.nih\.gov/pmc|pmc\.ncbi\.nlm\.nih\.gov)/articles/)?"
        r"(?:PMC)?(\d+)(?:/)?",
        text,
        re.I,
    )
    if not match:
        return None
    return f"PMC{match.group(1)}"


def _publication_year(value: object) -> int | None:
    """Normalize Europe PMC's publication-year field without guessing."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        year = value
    elif isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"\d{4}", text) is None:
            return None
        year = int(text)
    else:
        return None
    return year if 1000 <= year <= 9999 else None


def _journal_abbreviation(journal_row: dict) -> tuple[str, str] | None:
    """Return (source field, value) of the journal abbreviation, ISO form first."""
    for key in ("isoabbreviation", "medlineAbbreviation"):
        value = journal_row.get(key)
        if isinstance(value, str) and value.strip():
            return f"journalInfo.journal.{key}", " ".join(value.split())
    return None


def _fulltext_metadata_shape_error(rec: dict) -> str | None:
    """Name a block of *rec* that ``_epmc_fulltext_meta`` cannot read, else ``None``.

    The reader skips what is absent or of a non-container type, but a publication
    type, full-text row list or link of another type is provider data it cannot
    interpret: the record is malformed, not read.
    """
    block = rec.get("pubTypeList")
    raw = block.get("pubType") if isinstance(block, dict) else None
    if raw and not isinstance(raw, (str, list)):
        return "pubTypeList.pubType"
    block = rec.get("fullTextUrlList")
    rows = block.get("fullTextUrl") if isinstance(block, dict) else None
    if rows and not isinstance(rows, (dict, list)):
        return "fullTextUrlList.fullTextUrl"
    for row in [rows] if isinstance(rows, dict) else rows or []:
        if isinstance(row, dict) and row.get("url") and not isinstance(row["url"], str):
            return "fullTextUrlList.fullTextUrl.url"
    return None


def _epmc_fulltext_meta(rec: dict) -> dict:
    """Interpret Europe PMC full-text metadata deterministically."""
    pub_type_list = rec.get("pubTypeList")
    pub_type_list = pub_type_list if isinstance(pub_type_list, dict) else {}
    raw_pub_types = pub_type_list.get("pubType") or []
    if isinstance(raw_pub_types, str):
        raw_pub_types = [raw_pub_types]
    pub_types = [pt.lower() for pt in raw_pub_types if isinstance(pt, str)]
    work_type = pub_types[0] if pub_types else None
    is_abstract_only = any(any(token in pt for token in _ABSTRACT_ONLY_TYPES) for pt in pub_types)

    url_list = rec.get("fullTextUrlList")
    url_list = url_list if isinstance(url_list, dict) else {}
    urls = url_list.get("fullTextUrl") or []
    if isinstance(urls, dict):
        urls = [urls]
    urls = [url for url in urls if isinstance(url, dict)]
    availabilities = {
        str(url.get("availability") or "").lower() for url in urls
    }
    out_links = []
    seen_urls = set()
    for item in urls:
        url = item.get("url")
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        out_links.append({
            "url": url,
            "content_type": item.get("documentStyle"),
            "availability": item.get("availability"),
            "site": item.get("site"),
        })
    in_epmc = rec.get("inEPMC") == "Y" or rec.get("inPMC") == "Y"
    is_oa = rec.get("isOpenAccess") == "Y"

    journal_info = rec.get("journalInfo")
    journal_info = journal_info if isinstance(journal_info, dict) else {}
    journal = rec.get("journalTitle")
    journal_row = journal_info.get("journal")
    journal_row = journal_row if isinstance(journal_row, dict) else {}
    if not journal:
        journal = journal_row.get("title")
    journal_abbrev = _journal_abbreviation(journal_row)
    volume = rec.get("journalVolume") or journal_info.get("volume")
    issue = rec.get("issue") or journal_info.get("issue")
    author_projection = _epmc_author_projection(rec)
    matched_authors = author_projection["matched_authors"]
    matched_author_records = author_projection["records"]

    matched_year = _publication_year(rec.get("pubYear"))

    def with_bibliography(payload: dict) -> dict:
        for key, value in (
            ("matched_authors", matched_authors or None),
            ("matched_author_records", matched_author_records or None),
            ("matched_year", matched_year),
            ("_library_venue", journal),
            ("matched_journal_abbrev", journal_abbrev[1] if journal_abbrev else None),
            ("matched_volume", volume),
            ("matched_issue", issue),
            ("matched_page", rec.get("pageInfo")),
            ("matched_publisher", rec.get("publisherName") or rec.get("publisher")),
            ("matched_url", rec.get("firstPublicationUrl")),
        ):
            if value not in (None, "", []):
                payload[key] = value
        publication_date = rec.get("firstPublicationDate")
        if isinstance(publication_date, str) and publication_date.strip():
            payload["publication_date"] = publication_date.strip()
        receipt = _epmc_selected_metadata_receipt(
            rec, journal, author_projection, matched_author_records,
            journal_abbrev=journal_abbrev,
        )
        if receipt is not None:
            payload["selected_metadata_receipt"] = receipt
        return payload

    if is_abstract_only:
        return with_bibliography({
            "fulltext_exists": False,
            "oa_status": "unknown",
            "work_type": work_type,
            "fulltext_links": out_links,
        })
    if is_oa or in_epmc or {"open access", "free"} & availabilities:
        return with_bibliography({
            "fulltext_exists": True,
            "oa_status": "open",
            "work_type": work_type,
            "fulltext_links": out_links,
        })
    if "subscription required" in availabilities:
        return with_bibliography({
            "fulltext_exists": True,
            "oa_status": "paywalled",
            "work_type": work_type,
            "fulltext_links": out_links,
        })
    return with_bibliography({
        "fulltext_exists": "unknown",
        "oa_status": "unknown",
        "work_type": work_type,
        "fulltext_links": out_links,
    })


def _epmc_author_projection(rec: dict) -> dict:
    author_list = rec.get("authorList")
    raw_authors = author_list.get("author") if isinstance(author_list, dict) else None
    if not isinstance(raw_authors, list):
        return {
            "source_array_present": False,
            "source_item_count": None,
            "retained_source_indexes": [],
            "matched_authors": [],
            "records": [],
        }
    matched_authors = []
    records = []
    retained_indexes = []
    for index, author in enumerate(raw_authors):
        if not isinstance(author, dict):
            continue
        family = str(author.get("lastName") or "").strip()
        given = str(author.get("firstName") or "").strip()
        literal = str(author.get("fullName") or author.get("authorString") or "").strip()
        name = f"{family}, {given}" if family and given else literal or family or given
        if not name:
            continue
        matched_authors.append(name)
        author_record = {"name": name}
        if given:
            author_record["given"] = given
        if family:
            author_record["family"] = family
        if not (given or family):
            author_record["literal"] = literal or name
        records.append(author_record)
        retained_indexes.append(index)
    return {
        "source_array_present": True,
        "source_item_count": len(raw_authors),
        "retained_source_indexes": retained_indexes,
        "matched_authors": matched_authors,
        "records": records,
    }


def _epmc_selected_metadata_receipt(
    rec: dict,
    journal: object,
    author_projection: dict,
    author_records: list[dict],
    *,
    journal_abbrev: tuple[str, str] | None = None,
) -> dict | None:
    identifiers = []
    pmid = str(rec.get("pmid") or "").strip()
    pmcid = _normalize_pmcid(rec.get("pmcid"))
    doi = str(rec.get("doi") or "").strip()
    if pmid:
        identifiers.append({"scheme": "pmid", "value": pmid})
    if pmcid:
        identifiers.append({"scheme": "pmcid", "value": pmcid})
    if doi:
        identifiers.append({"scheme": "doi", "value": doi})
    if not identifiers:
        return None
    selected_title = rec.get("title")
    if not isinstance(selected_title, str) or not selected_title.strip():
        selected_title = None
    record_identity = next(
        (item for item in identifiers if item["scheme"] in {"pmid", "pmcid", "doi"}),
        None,
    )
    venue_variants = []
    if isinstance(journal, str) and journal.strip():
        venue_variants.append({
            "metadata_field": "matched_venue",
            "source_field": (
                "journalTitle" if rec.get("journalTitle")
                else "journalInfo.journal.title"
            ),
            "value": journal,
        })
    if journal_abbrev:
        venue_variants.append({
            "metadata_field": "matched_journal_abbrev",
            "source_field": journal_abbrev[0],
            "value": journal_abbrev[1],
        })
    return build_selected_metadata_receipt(
        provider="europepmc",
        record_identity=record_identity,
        selected_title=selected_title,
        selected_identifiers=identifiers,
        author_source_field="authorList.author",
        author_source_array_present=author_projection["source_array_present"],
        author_source_item_count=author_projection["source_item_count"],
        retained_source_indexes=author_projection["retained_source_indexes"],
        matched_author_records=author_records,
        venue_variants=venue_variants,
    )


def _epmc_record_richness(rec: dict) -> int:
    """Rank a Europe PMC record by identifier / open-access strength."""
    score = 0
    if _normalize_pmcid(rec.get("pmcid")):
        score += 4
    if rec.get("isOpenAccess") == "Y" or rec.get("inEPMC") == "Y" or rec.get("inPMC") == "Y":
        score += 2
    if rec.get("doi"):
        score += 1
    return score


def _prefer_richest_epmc_record(
    results: list[dict], title: str | None, resolve_mod, *, year: int | str | None = None,
) -> dict | None:
    """Pick the strongest same-work record from a title search.

    Europe PMC federates several sources (MED, PMC, AGR, PPR, …) and can rank a
    bare bibliographic record (e.g. AGRICOLA — no DOI, no PMCID, no OA link) ahead
    of the open-access PMC record for the same paper. Exclude records with
    conflicting years before using exact title and then richness to rank them.
    Within a title match, prefer a confirmed cited year over an undated record.
    """
    if year is not None:
        compatible = []
        for record in results:
            raw_year = record.get("pubYear")
            matched_year = _publication_year(raw_year)
            if raw_year is None or (matched_year is not None and str(year) == str(matched_year)):
                compatible.append(record)
        results = compatible
    if not results:
        return None
    scorer = getattr(resolve_mod, "_title_match_score", lambda _a, _b: None)
    title_key = getattr(resolve_mod, "_title_key", None)
    if not callable(title_key):
        title_key = lambda value: " ".join(str(value or "").casefold().split())
    cited_key = title_key(title)
    exact = [
        record for record in results
        if cited_key and title_key(record.get("title")) == cited_key
    ]
    matching = exact or [
        record for record in results
        if (scorer(title, record.get("title")) or 0) >= 0.90
    ]
    return max(matching or results[:1], key=lambda record: (
        year is not None and record.get("pubYear") is not None,
        _epmc_record_richness(record),
    ))
