#!/usr/bin/env python3
# core/parse/reference_classification.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reference-type classification and reader-based parse alignment."""

import re

if __package__:
    from .authoryear_boundaries import (
        _closed_colon_author_entry,
    )
    from .parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from .title_extraction import (
        _closed_quoted_proceedings_title, _extract_title,
    )
    from .title_extraction_comma_initial import (
        _closed_journal_title_extent,
    )
else:  # Existing direct-module execution path.
    from authoryear_boundaries import (
        _closed_colon_author_entry,
    )
    from parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from title_extraction import (
        _closed_quoted_proceedings_title, _extract_title,
    )
    from title_extraction_comma_initial import (
        _closed_journal_title_extent,
    )

try:
    from core.parse import reference_readers
except ImportError:  # direct execution fallback
    import reference_readers

try:
    from core.parse.citation_coordinates import (
        _has_source_spanned_title_bounded_terminal_scalar,
    )
except ImportError:  # direct execution fallback
    from citation_coordinates import (
        _has_source_spanned_title_bounded_terminal_scalar,
    )


_INDEXABILITY_RANK = {"low": 0, "medium": 1, "high": 2}


def apply_reference_readers(refs: list[dict]) -> list[dict]:
    """Apply classification carried by each entry's canonical field parse."""
    for ref in refs:
        parse = ref.get("bibliographic_parse")
        if parse is None:
            parse = reference_readers.parse_entry(ref.get("raw_entry") or "")
            ref["bibliographic_parse"] = parse
        else:
            if not reference_readers.validate_parse(parse, ref.get("raw_entry") or ""):
                raise ValueError("bibliographic Parse evidence is invalid")
            # Identifier/title enrichment can happen after _make_reference
            # (for example, completing a DOI from a PDF link annotation).
            # Retain only proofs that still agree with the projected value;
            # malformed spans remain a hard error below.
            _align_bibliographic_parse(ref)
            if not reference_readers.validate_parse(parse, ref.get("raw_entry") or ""):
                raise ValueError("bibliographic Parse evidence is invalid")
        classification = _classify_reference(
            ref.get("raw_entry") or "", doi=ref.get("doi"), pmid=ref.get("pmid"),
            isbn=ref.get("isbn"), url=ref.get("url"),
            bibliographic_parse=parse)
        ref.update({
            "source_type": classification["source_type"],
            "source_kind": classification["source_kind"],
            "source_type_confidence": classification["source_type_confidence"],
            "source_type_evidence": classification["source_type_evidence"],
            "indexability": classification["indexability"],
        })
    return refs


def _align_bibliographic_parse(reference: dict) -> None:
    """Keep raw-span proofs only for values still projected by the reference.

    Footnote/year and end-bibliography enrichment can legitimately update a
    projected value using evidence outside ``raw_entry``. Such a value must not
    retain a proof claiming it came from this entry.
    """
    record = reference.get("bibliographic_parse")
    if not isinstance(record, dict) or record.get("status") != "parsed":
        return
    fields = record.get("fields")
    if not isinstance(fields, dict):
        return
    for name, item in list(fields.items()):
        if name != "leading_authors" and isinstance(item, dict) and item.get("value") != reference.get(name):
            fields.pop(name, None)
    # The names before "et al." are not projected: they stand or fall with the
    # first author read from the same byline.
    if "first_author" not in fields:
        fields.pop("leading_authors", None)


def _classify_reference(raw: str, doi=None, pmid=None, isbn=None, url=None,
                        bibliographic_parse=None) -> dict:
    """The reference's type, from a reader that recognised its format where one
    does, and from raw-text heuristics otherwise.

    A reader outranks the heuristics on the TYPE: it identified the entry's format
    and read the anchor positionally, which is stronger evidence than "the text
    contains the word 'report'" or a publisher's name.  It does not outrank a
    strong identifier — a DOI or an ISBN settles the type and how findable the
    work is, which position cannot.

    It never LOWERS indexability.  A reporter anchor and the journal heuristic
    agree that a work is an article, but the heuristic additionally saw
    volume/issue/pages; the reader knowing less about findability is no reason to
    forget what the heuristic knew.
    """
    heuristic = _classify_by_text(raw, doi, pmid, isbn, url)
    if doi or pmid or isbn:
        return heuristic
    record = bibliographic_parse or reference_readers.parse_entry(raw, include_generic=False)
    reader = (record or {}).get("classification")
    if not reader:
        return heuristic
    evidence = list(heuristic.get("source_type_evidence") or [])
    fields = record.get("fields", {})
    anchor = (fields.get("title", {}).get("rule")
              or ("date" if fields.get("year", {}).get("rule") == "date:year" else "legal_instrument"))
    evidence.append(f"{record['reader']}_{anchor}_anchor")
    indexability = max(
        (reader["indexability"], heuristic["indexability"]),
        key=lambda level: _INDEXABILITY_RANK.get(level, 0))
    return {**reader, "indexability": indexability, "source_type_evidence": evidence}


# OUP reference-work DOI namespaces: Max Planck Encyclopedia of Public
# International Law (`law:epil`), Oxford Research Encyclopedias (`acref`,
# `acrefore`), Oxford DNB (`ref:odnb`).  These are encyclopedia entries, not
# journal articles, and are unevenly covered by Crossref, so they must not be
# read as high-index articles whose absence looks like fabrication.
_REFERENCE_WORK_DOI_RE = re.compile(r"10\.1093/(?:acref|law:epil|ref:)", re.IGNORECASE)


def _classify_by_text(raw: str, doi=None, pmid=None, isbn=None, url=None) -> dict:
    # Date-only publication markers are metadata, not publisher evidence.  In
    # particular, ``(in press)`` must not make an article citation book-like.
    classification_raw = re.sub(
        r"\(\s*(?:in\s+press|forthcoming|n\.\s*d\.)\s*\)", "", raw,
        flags=re.IGNORECASE,
    )
    # The PMLR host names the proceedings site, not a book publisher.
    classification_raw = re.sub(
        r"(https?://)proceedings\.mlr\.press/", r"\1", classification_raw, flags=re.IGNORECASE,
    )
    # These two labels are linked-page UI, not imprint evidence, when an
    # independently closed colon-author entry confirms the complete footer.
    # Keep the original raw text for every other classification heuristic.
    if _closed_colon_author_entry(raw):
        classification_raw = re.sub(
            r"\s*(?:[.,;:]\s*)?(?:PubMed Abstract\s*\|\s*)?Publisher Full Text\s*$",
            "", classification_raw, flags=re.IGNORECASE,
        )
    evidence = []
    has_accessed = bool(re.search(r"accessed|consultato|retrieved", raw, re.IGNORECASE))
    journal_like = bool(
        re.search(r"(?:19|20)\d{2}\s*;\s*\d+", raw)
        or re.search(r"\b\d+\s*\(\s*\d+\s*\)\s*[:,]\s*\d", raw)
        # ``volume, start-end``. The volume must not itself be a 19xx/20xx year,
        # otherwise a bare "2018, 345-678" in prose is misread as journal evidence.
        or re.search(r"\b(?!(?:19|20)\d{2}\b)\d{1,4}\s*,\s*\d{1,6}\s*[–—-]\s*\d+", raw)
        # PNAS and a few other journals use an electronic article locator in
        # place of pages: ``122, e2401231121 (2025)``.
        or re.search(r"\b\d{1,4}\s*,\s*e\d{6,}\b", raw, re.IGNORECASE)
        or re.search(r"\bvol\.\s*\d+", raw, re.IGNORECASE)
    )
    if journal_like:
        evidence.append("journal_volume_issue_pages")
    edition_like = bool(re.search(r"\(\s*\d+(?:st|nd|rd|th)\s+ed\.\s*\)", raw, re.IGNORECASE))
    if edition_like:
        evidence.append("edition_marker")
    pub_like = bool(re.search(
        r"\b(press|publish|publisher|editore|edizioni|wiley|springer|elsevier|"
        r"routledge|norton|basic books|mit press|sage|university press)\b",
        classification_raw, re.IGNORECASE))
    if pub_like:
        evidence.append("publisher_name")
    institution_like = bool(re.search(
        r"\b(ministry|department|organization|organisation|international|who|oecd|"
        r"unesco|world bank|transparency international|government|annual report|"
        r"technical report|report)\b",
        raw, re.IGNORECASE))
    if institution_like:
        evidence.append("institution_or_report_marker")
    chapter_like = bool(re.search(r"\bIn\s+.+\b(?:ed\.|eds\.|edited by)\b.+\bpp\.\s*\d+", raw, re.IGNORECASE))
    if chapter_like:
        evidence.append("chapter_marker")
    if doi and _REFERENCE_WORK_DOI_RE.search(str(doi)):
        # An OUP reference-work entry (encyclopedia), not a journal article.
        # Treat as a reference-work chapter with medium findability so a Crossref
        # miss is not read as a missing high-index article.
        evidence.append("reference_work_doi")
        return {"source_type": "book", "source_kind": "chapter_like",
                "source_type_confidence": "high", "source_type_evidence": evidence,
                "indexability": "medium"}
    if doi or pmid:
        evidence.append("strong_article_identifier")
        return {"source_type": "article", "source_kind": "article_like",
                "source_type_confidence": "high", "source_type_evidence": evidence,
                "indexability": "high"}
    if isbn:
        evidence.append("isbn")
        return {"source_type": "book", "source_kind": "book_like",
                "source_type_confidence": "high", "source_type_evidence": evidence,
                "indexability": "medium"}
    if chapter_like:
        return {"source_type": "book", "source_kind": "chapter_like",
                "source_type_confidence": "medium", "source_type_evidence": evidence,
                "indexability": "medium"}
    if _closed_quoted_proceedings_title(raw):
        evidence.append("closed_quoted_proceedings")
        return {"source_type": "article", "source_kind": "article_like",
                "source_type_confidence": "high", "source_type_evidence": evidence,
                "indexability": "high"}
    if institution_like and (has_accessed or url or not journal_like):
        return {"source_type": "webpage" if url else "unknown", "source_kind": "report_like",
                "source_type_confidence": "medium", "source_type_evidence": evidence,
                "indexability": "low" if not url else "medium"}
    if (edition_like or pub_like) and not journal_like:
        return {"source_type": "book", "source_kind": "book_like",
                "source_type_confidence": "medium", "source_type_evidence": evidence,
                "indexability": "low" if not isbn else "medium"}
    if url and (has_accessed or not journal_like):
        evidence.append("url")
        return {"source_type": "webpage", "source_kind": "webpage_like",
                "source_type_confidence": "medium", "source_type_evidence": evidence,
                "indexability": "medium"}
    if (
        not (isbn or url or chapter_like or institution_like or edition_like or pub_like)
        and re.search(r"\b(?!(?:19|20)\d{2}\b)\d{1,4}\s*,\s*\d{1,9}\.?\s*$", raw)
    ):
        title = _extract_title(raw)
        coordinates = _parsing_common().extract_cited_coordinates(raw, title)
        if _has_source_spanned_title_bounded_terminal_scalar(raw, title, coordinates):
            evidence.append("source_spanned_title_bounded_terminal_scalar")
            return {"source_type": "article", "source_kind": "article_like",
                    "source_type_confidence": "high", "source_type_evidence": evidence,
                    "indexability": "high"}
    if journal_like:
        return {"source_type": "article", "source_kind": "article_like",
                "source_type_confidence": "high", "source_type_evidence": evidence,
                "indexability": "high"}
    attached_tuple = re.search(
        r"(?<=[^\W\d_])\d{1,4}\s*,\s*\d+\s*[–—-]\s*\d+\s*"
        r"\(\s*(?P<year>(?:19|20)\d{2})\s*\)\s*[.]?\s*$",
        raw,
    )
    if attached_tuple is not None:
        title = _extract_title(raw)
        coordinates = _parsing_common().extract_cited_coordinates(raw, title)
        if (
            any(
                row.get("rule_id") == "attached_venue_volume_page_range_year"
                for row in coordinates
            )
            and _closed_journal_title_extent(
                raw, int(attached_tuple.group("year")), coordinates,
            ) is not None
        ):
            evidence.append("journal_volume_issue_pages")
            return {"source_type": "article", "source_kind": "article_like",
                    "source_type_confidence": "high", "source_type_evidence": evidence,
                    "indexability": "high"}
    return {"source_type": "unknown", "source_kind": "unknown",
            "source_type_confidence": "low", "source_type_evidence": evidence,
            "indexability": "low"}


def _extract_arxiv_doi(raw: str) -> str | None:
    """Extract an arXiv ID from the raw entry and return it as a DOI."""
    # A host-qualified identifier route remains literal evidence when PDF
    # extraction separates the identifier from its path separator.
    route = re.search(
        r'\barxiv\.org/(?:abs|pdf)/\s*(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?(?=\s|[),;]|$)',
        raw, re.IGNORECASE,
    )
    if route:
        return f"10.48550/arXiv.{route.group(1)}"
    # Standard arXiv: arXiv:XXXX.XXXXX or arXiv preprint arXiv:XXXX.XXXXX
    m = re.search(r"(?:arXiv preprint\s*)?arXiv[:\s]*(\d{4}\.\d{4,5}(?:v\d+)?)", raw, re.IGNORECASE)
    if m:
        aid = re.sub(r"v\d+$", "", m.group(1))
        return f"10.48550/arXiv.{aid}"
    # Legacy CoRR format: CoRR, abs/XXXX.XXXX (pre-2015 arXiv CS papers)
    m = re.search(r"CoRR,\s*abs/(\d{4}\.\d{4,5})", raw, re.IGNORECASE)
    if m:
        return f"10.48550/arXiv.{m.group(1)}"
    # Also match bare abs/XXXX.XXXX
    m = re.search(r"\babs/(\d{4}\.\d{4,5})\b", raw, re.IGNORECASE)
    if m:
        return f"10.48550/arXiv.{m.group(1)}"
    return None
