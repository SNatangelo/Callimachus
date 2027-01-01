# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PubMed efetch XML parsing into selected metadata."""

from __future__ import annotations

import re
from core.resolve.evidence.title_records import normalize_title_aliases
from core.resolve.retraction_signals import pubmed_retraction_basis
from core.selected_metadata_receipt import build_selected_metadata_receipt

from . import facade as _facade
from .records import _normalize_pmcid

# ArticleId types that name the record itself; a conflicting repeat is ambiguous.
_IDENTITY_ID_TYPES = frozenset({"doi", "pubmed", "pmc"})


def _xml_text(node) -> str | None:
    if node is None:
        return None
    text = " ".join(part.strip() for part in node.itertext() if part and part.strip())
    return text or None


def _xml_local_name(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _direct_children(node, name: str):
    return [child for child in node if _xml_local_name(child.tag) == name]


def _article_pmid(article) -> str | None:
    # Only the primary citation and primary PubmedData list establish the
    # record identity.  Corrections/references can legitimately name other
    # PMIDs and must never make this article ambiguous.
    medline = _direct_children(article, "MedlineCitation")
    pubmed_data = _direct_children(article, "PubmedData")
    if len(medline) != 1 or len(pubmed_data) != 1:
        return None
    id_lists = _direct_children(pubmed_data[0], "ArticleIdList")
    if len(id_lists) != 1:
        return None
    primary_pmids = _direct_children(medline[0], "PMID")
    if len(primary_pmids) != 1:
        return None
    primary_article_ids = [
        node for node in _direct_children(id_lists[0], "ArticleId")
        if (node.attrib.get("IdType") or "").strip().lower() == "pubmed"
    ]
    if len(primary_article_ids) > 1:
        return None
    medline_pmids = [
        (node.text or "").strip()
        for node in primary_pmids
    ]
    article_id_pmids = [
        (node.text or "").strip()
        for node in primary_article_ids
    ]
    if any(not value for value in medline_pmids + article_id_pmids):
        return None
    medline_pmid = medline_pmids[0]
    if article_id_pmids and article_id_pmids[0] != medline_pmid:
        return None
    return medline_pmid


def _pubmed_metadata_from_article(
    article, pmid: str, *, include_citation_fields: bool = False,
) -> dict | None:
    """Build scalar EFetch metadata using the same primary-record rules as batch."""
    return _pubmed_batch_metadata_from_article(
        article, pmid, include_citation_fields=include_citation_fields,
    )


def _pubmed_batch_metadata_from_article(
    article, pmid: str, *, include_citation_fields: bool = False,
) -> dict | None:
    """Build a namespace-aware payload only from the primary PubMed record."""
    if _article_pmid(article) != str(pmid):
        return None
    medline = _direct_children(article, "MedlineCitation")
    pubmed_data = _direct_children(article, "PubmedData")
    if len(medline) != 1 or len(pubmed_data) != 1:
        return None
    article_nodes = _direct_children(medline[0], "Article")
    id_lists = _direct_children(pubmed_data[0], "ArticleIdList")
    if len(article_nodes) != 1 or len(id_lists) != 1:
        return None
    title_nodes = _direct_children(article_nodes[0], "ArticleTitle")
    vernacular_nodes = _direct_children(article_nodes[0], "VernacularTitle")
    if len(title_nodes) > 1 or len(vernacular_nodes) > 1:
        return None
    title = _xml_text(title_nodes[0]) if title_nodes else None
    vernacular_title = _xml_text(vernacular_nodes[0]) if vernacular_nodes else None
    abstracts = _direct_children(article_nodes[0], "Abstract")
    if len(abstracts) > 1:
        return None
    abstract_parts = [
        _xml_text(node) for parent in abstracts
        for node in _direct_children(parent, "AbstractText")
    ]
    abstract = "\n".join(part for part in abstract_parts if part) or None
    publication_types = [
        text for parent in _direct_children(article_nodes[0], "PublicationTypeList")
        for node in _direct_children(parent, "PublicationType")
        for text in (_xml_text(node),) if text
    ]
    comment_ref_types = [
        (node.attrib.get("RefType") or "").strip()
        for parent in _direct_children(medline[0], "CommentsCorrectionsList")
        for node in _direct_children(parent, "CommentsCorrections")
    ]
    ids = {}
    for node in _direct_children(id_lists[0], "ArticleId"):
        id_type = (node.attrib.get("IdType") or "").strip().lower()
        value = (node.text or "").strip()
        if id_type and value:
            if id_type in ids:
                # A repeated non-identity type (e.g. a second pii) keeps the
                # first; a repeated identity type must agree with itself.
                if id_type in _IDENTITY_ID_TYPES and ids[id_type] != value:
                    return None
                continue
            ids[id_type] = value
    if not (title or abstract or ids):
        return None
    retraction_basis = pubmed_retraction_basis(
        publication_types, comment_ref_types, title=title,
        notice_lookup=_facade()._resolve_module()._rw.is_retraction_notice,
        dois=[ids["doi"]] if ids.get("doi") else (),
    )
    out = {
        "status": "resolved",
        "via": "pubmed",
        "matched_title": title,
        "abstract": abstract,
        "pmid": str(pmid),
        "article_ids": ids,
        "retracted": retraction_basis is not None,
        "retraction_basis": retraction_basis,
    }
    if (
        isinstance(title, str) and title.strip()
        and isinstance(vernacular_title, str) and vernacular_title.strip()
        and " ".join(title.split()).casefold()
        != " ".join(vernacular_title.split()).casefold()
    ):
        out["matched_title_aliases"] = normalize_title_aliases([{
            "title": vernacular_title,
            "provider": "pubmed",
            "provider_record_id": str(pmid),
            "identifier": {"scheme": "pmid", "value": str(pmid)},
            "source_field": "VernacularTitle",
        }])
    if not include_citation_fields:
        return out

    journal_nodes = _direct_children(article_nodes[0], "Journal")
    journal = journal_nodes[0] if len(journal_nodes) == 1 else None
    journal_title = None
    journal_abbreviation = None
    volume = issue = matched_year = None
    if journal is not None:
        titles = _direct_children(journal, "Title")
        abbreviations = _direct_children(journal, "ISOAbbreviation")
        journal_title = _xml_text(titles[0]) if len(titles) == 1 else None
        journal_abbreviation = _xml_text(abbreviations[0]) if len(abbreviations) == 1 else None
        if journal_title is None and len(abbreviations) == 1:
            journal_title = _xml_text(abbreviations[0])
        journal_issues = _direct_children(journal, "JournalIssue")
        if len(journal_issues) == 1:
            volumes = _direct_children(journal_issues[0], "Volume")
            issues = _direct_children(journal_issues[0], "Issue")
            volume = _xml_text(volumes[0]) if len(volumes) == 1 else None
            issue = _xml_text(issues[0]) if len(issues) == 1 else None
            pub_dates = _direct_children(journal_issues[0], "PubDate")
            if len(pub_dates) == 1:
                years = _direct_children(pub_dates[0], "Year")
                matched_year = _xml_text(years[0]) if len(years) == 1 else None
                if matched_year is None:
                    medline_dates = _direct_children(pub_dates[0], "MedlineDate")
                    medline_date = _xml_text(medline_dates[0]) if len(medline_dates) == 1 else None
                    year_match = re.search(r"\b(?:18|19|20)\d{2}\b", medline_date or "")
                    matched_year = year_match.group(0) if year_match else None
    pagination = _direct_children(article_nodes[0], "Pagination")
    pages = _direct_children(pagination[0], "MedlinePgn") if len(pagination) == 1 else []
    page = _xml_text(pages[0]) if len(pages) == 1 else None
    author_lists = _direct_children(article_nodes[0], "AuthorList")
    matched_authors: list[str] = []
    if len(author_lists) == 1:
        for author in _direct_children(author_lists[0], "Author"):
            last_names = _direct_children(author, "LastName")
            collectives = _direct_children(author, "CollectiveName")
            name = (
                _xml_text(last_names[0]) if len(last_names) == 1
                else _xml_text(collectives[0]) if len(collectives) == 1
                else None
            )
            if name:
                matched_authors.append(name)
    for key, value in {
        "matched_authors": matched_authors or None,
        "matched_year": matched_year,
        "matched_venue": journal_title,
        "matched_volume": volume,
        "matched_issue": issue,
        "matched_page": page,
    }.items():
        if value is not None:
            out[key] = value
    if journal_abbreviation:
        out["matched_journal_abbrev"] = journal_abbreviation
    author_list_nodes = _direct_children(article_nodes[0], "AuthorList")
    author_array = (
        _direct_children(author_list_nodes[0], "Author")
        if len(author_list_nodes) == 1 else None
    )
    selected_identifiers = [{"scheme": "pmid", "value": str(pmid)}]
    for source_id, scheme in (("doi", "doi"), ("pmc", "pmcid"), ("pmcid", "pmcid")):
        value = ids.get(source_id)
        if scheme == "pmcid":
            value = _normalize_pmcid(value)
        elif isinstance(value, str):
            value = value.strip()
        if value and not any(item["scheme"] == scheme for item in selected_identifiers):
            selected_identifiers.append({"scheme": scheme, "value": value})
    record_identity = {"scheme": "pmid", "value": str(pmid)}
    venue_variants = []
    if journal_title:
        title_is_abbreviation_fallback = journal_title == journal_abbreviation
        venue_variants.append({
            "metadata_field": "matched_venue",
            "source_field": (
                "PubmedArticle.MedlineCitation.Article.Journal.ISOAbbreviation"
                if title_is_abbreviation_fallback
                else "PubmedArticle.MedlineCitation.Article.Journal.Title"
            ),
            "value": journal_title,
        })
    if journal_abbreviation:
        venue_variants.append({
            "metadata_field": "matched_journal_abbrev",
            "source_field": "PubmedArticle.MedlineCitation.Article.Journal.ISOAbbreviation",
            "value": journal_abbreviation,
        })
    out["selected_metadata_receipt"] = build_selected_metadata_receipt(
        provider="pubmed",
        record_identity=record_identity,
        selected_title=title if isinstance(title, str) and title.strip() else None,
        selected_identifiers=selected_identifiers,
        author_source_field="PubmedArticle.MedlineCitation.Article.AuthorList.Author",
        author_source_array_present=author_array is not None,
        author_source_item_count=len(author_array) if author_array is not None else None,
        retained_source_indexes=[],
        matched_author_records=[],
        venue_variants=venue_variants,
    )
    return out
