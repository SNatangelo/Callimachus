# core/resolve/result_metadata.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure projections for resolved metadata and its provenance."""


def _meta_subset(d: dict) -> dict:
    out = {
        "matched_title": d.get("matched_title"),
        "matched_authors": d.get("matched_authors"),   # books only (OpenLibrary)
        "abstract": d.get("abstract"),
        "retracted": bool(d.get("retracted", False)),
        "fulltext_exists": d.get("fulltext_exists", "unknown"),
        "oa_status": d.get("oa_status", "unknown"),
        "work_type": d.get("work_type"),
        "fulltext_links": d.get("fulltext_links") or [],
        "fulltext_availability": d.get("fulltext_availability"),
    }
    if d.get("matched_title_aliases"):
        out["matched_title_aliases"] = d["matched_title_aliases"]
    if d.get("coordinate_identity_proof") is not None:
        out["coordinate_identity_proof"] = d["coordinate_identity_proof"]
    # Optional metadata: carried through only when present, so existing consumers and
    # fixtures that don't set them are unaffected.
    for k in (
        "book_availability",
        "availability_note",
        "fulltext_exists_refined_by",
        "fulltext_availability",
        "auxiliary_fulltext_links",
    ):
        if d.get(k) is not None:
            out[k] = d[k]
    if d.get("oa_declared_status") not in (None, "unknown"):
        out["oa_declared_status"] = d["oa_declared_status"]
    if d.get("oa_license_urls"):
        out["oa_license_urls"] = d["oa_license_urls"]
    if d.get("abstract_via") is not None:
        out["abstract_via"] = d.get("abstract_via")
    if d.get("selected_metadata_receipt") is not None:
        out["selected_metadata_receipt"] = d["selected_metadata_receipt"]
    profile = d.get("metadata_match")
    profile = profile if isinstance(profile, dict) else {}
    # Resolver adapters already normalize different source formats to these
    # matched_* names. Project them as recovered metadata without replacing the
    # citation's parsed fields; the library retains both records separately.
    for key in (
        "matched_authors", "matched_author_records", "matched_year", "matched_venue", "matched_volume",
        "matched_issue", "matched_page", "matched_publisher", "matched_url",
        "matched_journal_abbrev", "matched_booktitle", "matched_page_start",
        "matched_page_end", "matched_article_number", "matched_website",
        "matched_site_name", "matched_access_date", "matched_language",
        "matched_note", "matched_edition", "matched_series", "matched_chapter",
        "matched_publisher_place", "matched_issn", "publication_date",
    ):
        value = d.get("_library_venue") if key == "matched_venue" else d.get(key)
        if value is None and key == "matched_venue":
            value = d.get(key)
        if value is None and key in profile and key not in {
            "matched_authors", "matched_author_records", "matched_venue",
            "matched_journal_abbrev", "matched_booktitle",
        }:
            value = profile.get(key)
        if value is not None:
            out[key] = value
    return out


def _resolution_provenance(ref: dict, result: dict) -> dict:
    if result.get("resolution_basis"):
        return {
            "resolution_basis": result.get("resolution_basis"),
            "existence_confidence": result.get("existence_confidence", "medium"),
        }
    via = result.get("via")
    if ref.get("doi") and via in ("crossref", "doi.org", "crossref+doi.org"):
        return {"resolution_basis": "doi", "existence_confidence": "high"}
    if ref.get("pmid") and via in ("europepmc", "pubmed"):
        return {"resolution_basis": "pmid", "existence_confidence": "high"}
    if ref.get("isbn") and via in ("openlibrary", "googlebooks", "openlibrary+googlebooks"):
        return {"resolution_basis": "isbn", "existence_confidence": "high"}
    if via in ("openlibrary", "googlebooks", "openlibrary+googlebooks"):
        return {"resolution_basis": "book_title_search", "existence_confidence": "low"}
    if via == "crossref_metadata":
        return {"resolution_basis": "metadata_search", "existence_confidence": "medium"}
    if ref.get("url"):
        return {"resolution_basis": "url", "existence_confidence": "low"}
    return {"resolution_basis": "none", "existence_confidence": "unknown"}


def _withhold_unadmitted_content(meta: dict, *, withhold_retraction: bool) -> None:
    """Keep a record whose identity did not pass admission out of the evidence.

    The candidate stays in attempts/evidence, but no content is projected from
    it.  Nor is its retraction status when Resolve withholds it
    (``_withhold_unadmitted_retraction``): the record is not shown to be the
    cited work, so its flag (or its absence) says nothing about that work.
    """
    meta["abstract"] = None
    meta.pop("abstract_via", None)
    meta["fulltext_links"] = []
    meta.pop("auxiliary_fulltext_links", None)
    meta["fulltext_exists"] = "unknown"
    meta["oa_status"] = "unknown"
    meta.pop("fulltext_availability", None)
    if withhold_retraction:
        meta["retracted"] = False
