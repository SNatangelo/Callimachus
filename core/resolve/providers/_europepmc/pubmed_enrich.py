# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PubMed enrichment of a resolved reference."""

from __future__ import annotations

from core.resolve.evidence.title_records import normalize_title_aliases

from . import facade as _facade
from .pubmed_batch import _PMC_IDCONV_BATCH_LOCAL, _PUBMED_BATCH_LOCAL
from .pubmed_xml import _pubmed_batch_metadata_from_article


def _pubmed_enrich(ref: dict) -> dict | None:
    pmid = str(ref.get("pmid") or "").strip() or None
    doi = ref.get("doi")
    looked_up_by_doi = False
    if not pmid:
        if not doi:
            return None
        pmid, search_status = _facade()._pubmed_search_pmid_with_status(doi)
        looked_up_by_doi = True
        if search_status == "not_found":
            return {
                "status": "not_found",
                "via": "pubmed",
                "reason": "no PMID found for DOI",
            }
        if search_status == "unresolved":
            return {
                "status": "unresolved",
                "via": "pubmed",
                "reason": "PMID lookup unavailable",
            }
    if not pmid:
        return None
    batch_note = None
    batch = getattr(_PUBMED_BATCH_LOCAL, "session", None)
    if batch is not None and _facade().pubmed_batch_enabled():
        article, outcome = batch.lookup(
            pmid,
            get_fn=_facade()._resolve_module()._get,
            ncbi_url=_facade()._resolve_module()._ncbi_url,
            ref_id=ref.get("id"),
        )
        if article is not None:
            meta = _pubmed_batch_metadata_from_article(article, pmid)
            if meta is not None:
                meta["reason"] = "PubMed EFetch batch matched declared PMID"
            else:
                batch_note = "batch unavailable; scalar fallback"
        else:
            meta = None
            if outcome == "omitted":
                batch_note = "batch omitted declared PMID; scalar fallback"
            elif outcome == "unavailable":
                batch_note = "batch unavailable; scalar fallback"
    else:
        meta = None
    if meta is None:
        ref_id = ref.get("id")
        if ref_id:
            from core.resolve import transport_telemetry

            predecessor = (
                batch.predecessor_operation_id(pmid) if batch_note else None
            )
            with transport_telemetry.operation(
                provider="pubmed",
                operation="efetch",
                mode="scalar",
                ref_ids=[ref_id],
                predecessor_operation_id=predecessor,
            ):
                meta = _facade()._pubmed_fetch_metadata(pmid)
        else:
            meta = _facade()._pubmed_fetch_metadata(pmid)
    if meta is None:
        reason = "PubMed metadata unavailable"
        if batch_note:
            reason = f"{reason}; {batch_note}"
        return {
            "status": "unresolved",
            "via": "pubmed",
            "reason": reason,
        }
    if meta.get("status") == "unresolved":
        return meta
    if looked_up_by_doi:
        normalize_doi = _facade()._resolve_module()._normalize_doi_value
        queried_doi = normalize_doi(doi)
        returned_doi = normalize_doi((meta.get("article_ids") or {}).get("doi"))
        if not queried_doi or returned_doi != queried_doi:
            return {
                "status": "unresolved",
                "via": "pubmed",
                "reason": "PubMed metadata DOI does not confirm queried DOI",
            }
    if batch_note:
        reason = str(meta.get("reason") or "").strip()
        meta["reason"] = f"{reason}; {batch_note}" if reason else batch_note
    pmc_batch = getattr(_PMC_IDCONV_BATCH_LOCAL, "session", None)
    if pmc_batch is not None:
        pmcid, _pmc_outcome = pmc_batch.lookup(
            pmid,
            get_fn=_facade()._resolve_module()._get,
            ncbi_url=_facade()._resolve_module()._ncbi_url,
            ref_id=ref.get("id"),
        )
        links = [
            {
                "url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
                "content_type": "text/html",
                "site": "pmc",
            },
            {
                "url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/pdf/",
                "content_type": "application/pdf",
                "site": "pmc",
            },
        ] if pmcid else []
    else:
        links = _facade()._pmc_links_from_ids(pmid=pmid)
    if links:
        meta["fulltext_links"] = links
        meta["fulltext_exists"] = True
        meta["oa_status"] = "open"
        meta["work_type"] = "journal-article"
        meta["fulltext_exists_refined_by"] = "pubmed_pmc"
    normalize_doi = _facade()._resolve_module()._normalize_doi_value
    selected_identifier = None
    if doi:
        selected_doi = normalize_doi(doi)
        record_doi = normalize_doi((meta.get("article_ids") or {}).get("doi"))
        if selected_doi and record_doi == selected_doi:
            selected_identifier = {"scheme": "doi", "value": selected_doi}
    elif ref.get("pmid") and str(ref.get("pmid")).strip() == str(pmid):
        selected_identifier = {"scheme": "pmid", "value": str(pmid)}
    if selected_identifier is not None:
        resolve_mod = _facade()._resolve_module()
        primary_title = meta.get("matched_title")
        comparison_title_key = resolve_mod._title_key(ref.get("title"))
        rows = []
        if (
            isinstance(primary_title, str) and primary_title.strip()
            and comparison_title_key
            and resolve_mod._title_key(primary_title)
            != comparison_title_key
        ):
            rows.append({
                "title": primary_title.strip(),
                "provider": "pubmed",
                "provider_record_id": str(pmid),
                "identifier": selected_identifier,
                "source_field": "ArticleTitle",
            })
        for alias in meta.get("matched_title_aliases") or ():
            if not isinstance(alias, dict):
                continue
            if resolve_mod._title_key(alias.get("title")) in {
                resolve_mod._title_key(ref.get("title")),
                resolve_mod._title_key(primary_title),
            }:
                continue
            rows.append({**alias, "identifier": selected_identifier})
        if rows:
            meta["matched_title_aliases"] = normalize_title_aliases(rows)
        else:
            meta.pop("matched_title_aliases", None)
    return meta
