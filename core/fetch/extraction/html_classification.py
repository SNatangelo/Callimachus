# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic classification of recovered HTML, without transport orchestration."""
from __future__ import annotations

import re
import urllib.parse

from core.fetch.extraction import fetch_html as _fetch_html
from core.fetch.extraction.fetch_html import (
    first_meta as _first_meta,
    extract_links as _extract_links,
    meta_map as _meta_map,
)
from core.fetch.extraction.html_access_gate import access_gate_reason
from core.fetch.extraction.validate import _html_fulltext_ok
from core.fetch.hosts import _trusted_host_config
from core.fetch.refdata import _host, _looks_pdf_url
from core.resolve import provider_config as _provider_config
from core.shared.url_text import parse_url, split_url


HTML_METADATA_SHELL_MARKERS = (
    "export citation",
    "copy citation",
    "bibtex",
    "mods xml",
    "endnote",
    "refworks",
    "cc0 version of this metadata",
    "publication status:",
    "bibliographic details",
    "copy apa style",
    "copy mla style",
    "copy chicago style",
    "source identifiers:",
    "local pid:",
    "copy to clipboard",
    "download as file",
    "correct metadata",
    "create github issue",
    "fix data",
    "anthology id:",
    "cite (acl):",
)
HTML_DISCOVERY_WRAPPER_MARKERS = (
    "search results",
    "research work",
    "research output",
    "similar works",
    "related works",
    "download statistics",
    "view full record",
    "view full item",
    "institutional repository",
)
HTML_METADATA_DISCOVERY_MARKERS = (
    "the wayback machine",
    "captures",
    "about this capture",
    "collection:",
    "timestamps",
    "documents",
    "authors",
    "tables",
    "log in",
    "hosted content",
    "collections",
    "basic edition",
    "add to library",
    "readers",
    "citation style",
    "register to see more suggestions",
    "index terms",
    "comments",
    "review history",
)
HTML_ARTICLE_BODY_SECTION_MARKERS = (
    "introduction",
    "background",
    "methods",
    "materials and methods",
    "results",
    "discussion",
    "conclusion",
    "conclusions",
    "experiments",
    "evaluation",
    "references",
)

# ---------------------------------------------------------------------------
# HTML classification helpers
# ---------------------------------------------------------------------------


def _normalized_space(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _html_has_pdf_link(base_url: str, html_text: str, meta: dict[str, list[str]]) -> bool:
    pdf_meta = _first_meta(meta, "citation_pdf_url", "pdf_url", "dc.identifier.pdf")
    if pdf_meta and _looks_pdf_url(pdf_meta):
        return True
    for link in _extract_links(base_url, html_text)[:128]:
        if _looks_pdf_url(link):
            return True
    return False


def _html_paragraph_lengths(html_text: str) -> list[int]:
    lengths = []
    for match in re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", html_text or ""):
        text = re.sub(r"\s+", " ", _fetch_html.strip_tags(match)).strip()
        if text:
            lengths.append(len(text))
    return lengths


def _html_article_paragraph_lengths(html_text: str) -> list[int]:
    article_html = " ".join(
        re.findall(r"(?is)<article\b[^>]*>(.*?)</article>", html_text or "")
    )
    return _html_paragraph_lengths(article_html)


def _marker_hits(normalized_text: str, markers: tuple[str, ...]) -> list[str]:
    return [marker for marker in markers if marker in normalized_text]


def _body_section_hits(normalized_text: str) -> list[str]:
    return [
        marker
        for marker in HTML_ARTICLE_BODY_SECTION_MARKERS
        if re.search(rf"\b{re.escape(marker)}\b", normalized_text)
    ]


def _metadata_shell_profile(
    base_url: str,
    html_text: str,
    page_text: str,
    abstract_text: str | None,
    meta: dict[str, list[str]],
) -> dict:
    effective_url = _fetch_html.wayback_original_url(base_url) or base_url
    parsed_effective_url = parse_url(effective_url)
    host = _host(effective_url)
    path = (parsed_effective_url.path or "").lower()
    normalized_text = _normalized_space(page_text).lower()
    trusted_config = _trusted_host_config()
    repository_markers = trusted_config.get("host_markers") or ()
    repository_tlds = trusted_config.get("host_tlds") or ()
    acl_hosts = _provider_config.acl_canonical_hosts()
    jmlr_hosts = trusted_config.get("jmlr_hosts") or ()
    markers = [marker for marker in HTML_METADATA_SHELL_MARKERS if marker in normalized_text]
    wrapper_markers = [
        marker for marker in HTML_DISCOVERY_WRAPPER_MARKERS if marker in normalized_text
    ]
    discovery_markers = _marker_hits(normalized_text, HTML_METADATA_DISCOVERY_MARKERS)
    body_section_markers = _body_section_hits(normalized_text)
    cinii_shell = _fetch_html.is_cinii_metadata_shell(effective_url, page_text, html_text)
    paragraph_lengths = _html_paragraph_lengths(html_text)
    long_paragraphs_200 = sum(1 for length in paragraph_lengths if length >= 200)
    long_paragraphs_400 = sum(1 for length in paragraph_lengths if length >= 400)
    article_paragraph_lengths = _html_article_paragraph_lengths(html_text)
    semantic_article_with_prose = bool(
        len(article_paragraph_lengths) >= 2
        and sum(1 for length in article_paragraph_lengths if length >= 200) >= 2
        and any(length >= 400 for length in article_paragraph_lengths)
    )
    has_pdf_link = _html_has_pdf_link(base_url, html_text, meta)
    page_chars = len(page_text or "")
    abstract_chars = len(abstract_text or "")
    repository_host = any(marker in host for marker in repository_markers) or any(
        host.endswith(tld) for tld in repository_tlds
    )
    acl_shell = (
        any(host == acl_host or host.endswith(f".{acl_host}") for acl_host in acl_hosts)
        and has_pdf_link
        and ("anthology id:" in normalized_text or "cite (acl):" in normalized_text)
    )
    generic_shell = (
        has_pdf_link
        and len(markers) >= 3
        and page_chars < 12000
        and (not abstract_chars or page_chars <= max(abstract_chars * 12, 8000))
    )
    dominant_wrapper_abstract = (
        len(wrapper_markers) >= 2
        and page_chars >= 1500
        and abstract_chars >= 1000
        and abstract_chars / max(page_chars, 1) >= 0.75
        and (
            repository_host
            or ("research work" in wrapper_markers or "research output" in wrapper_markers)
        )
    )
    discovery_wrapper = (
        len(wrapper_markers) >= 2
        and (
            page_chars < 16000
            or dominant_wrapper_abstract
        )
        and (
            has_pdf_link
            or repository_host
            or ("research work" in wrapper_markers or "research output" in wrapper_markers)
        )
        and (
            dominant_wrapper_abstract
            or (not abstract_chars or page_chars <= max(abstract_chars * 14, 10000))
        )
    )
    metadata_record_kind = _fetch_html.metadata_record_kind(effective_url)
    arxiv_abs_landing = metadata_record_kind == "arxiv abstract page"
    pubmed_record_landing = metadata_record_kind == "pubmed metadata record"
    ssrn_record_landing = metadata_record_kind == "ssrn metadata record"
    jmlr_article_landing = (
        any(host == suffix or host.endswith(f".{suffix}") for suffix in jmlr_hosts)
        and "/papers/" in path
        and path.endswith(".html")
        and has_pdf_link
        and (
            (
                abstract_chars >= 300
                and page_chars <= max(abstract_chars * 10, 18000)
            )
            or (
                page_chars >= 1200
                and page_chars <= 8000
                and "abstract" in normalized_text
            )
        )
    )
    all_shell_markers = markers + [
        marker for marker in wrapper_markers + discovery_markers if marker not in markers
    ]
    strong_metadata_chrome = (
        len(all_shell_markers) >= 5
        or (
            "the wayback machine" in normalized_text
            and ("captures" in normalized_text or "about this capture" in normalized_text)
        )
    )
    weak_article_body = (
        page_chars < 8000
        and long_paragraphs_400 <= 2
        and len(body_section_markers) <= 2
    )
    metadata_page_without_prose = (
        strong_metadata_chrome
        and long_paragraphs_400 <= 2
        and long_paragraphs_200 <= 4
        and page_chars < 30000
    )
    abstract_dominant_landing = (
        abstract_chars >= 300
        and page_chars < 8000
        and abstract_chars / max(page_chars, 1) >= 0.20
    )
    thin_linked_article_landing = (
        has_pdf_link
        and page_chars < 4000
        and long_paragraphs_400 <= 2
        and "abstract" in normalized_text
    )
    # Keep the terminal recovery probe out of classification.  A semantic
    # article body protects generic routes and shell cues; DOI-specific abstract
    # routes remain authoritative about their abstract-only scope.
    no_structured_article_prose = not semantic_article_with_prose
    doi_abstract_route = bool(
        re.search(r"/doi/abs/[^/]+", path)
        or re.search(r"/abstract/10\.\d{4,9}(?:/|%2f)", path)
    )
    explicit_abstract_route = doi_abstract_route or (
        no_structured_article_prose
        and bool(re.search(r"/abstract/[^/]+", path))
    )
    export_formats = (
        "apa",
        "bibtex",
        "endnote",
        "harvard",
        "mods",
        "refworks",
        "ris",
        "vancouver",
    )
    export_count = sum(
        bool(re.search(rf"\b{re.escape(token)}\b", normalized_text))
        for token in export_formats
    )
    export_cues = (
        "export citation",
        "cite this",
        "@article{",
        "ty -",
        "title =",
        "further data",
    )
    export_only_record = (
        no_structured_article_prose
        and export_count >= 3
        and any(cue in normalized_text for cue in export_cues)
    )
    explicit_fulltext_unavailable = no_structured_article_prose and (
        bool(re.search(r"full text not (?:currently )?available", normalized_text))
        or bool(re.search(r"document.{0,80}not available here", normalized_text))
    )
    abstract_access_purchase_shell = no_structured_article_prose and all(
        marker in normalized_text
        for marker in ("abstract", "get access", "article purchase")
    )
    record_fields = (
        "authors",
        "document type",
        "publication date",
        "date deposited",
        "item type",
        "departments",
        "centres",
        "research units",
        "downloads",
        "included in",
        "disciplines",
    )
    record_field_count = sum(label in normalized_text for label in record_fields)
    repository_catalogue_record = (
        no_structured_article_prose
        and bool(re.search(r"\b(?:recommended )?citation\b|\bcite this\b", normalized_text))
        and record_field_count >= 2
    )
    repository_upload_placeholder = (
        no_structured_article_prose
        and "upload full text" in normalized_text
        and bool(
            re.search(
                r"upload a file.{0,120}processing by (?:the )?repository team",
                normalized_text,
            )
        )
    )
    multiple_resolution_chooser = (
        no_structured_article_prose
        and "multiple resolution" in normalized_text
        and bool(
            re.search(
                r"available from (?:the )?following locations",
                normalized_text,
            )
        )
    )
    deferred_fulltext_placeholder = (
        no_structured_article_prose
        and "full text loading" in normalized_text
        and bool(
            re.search(
                r"/(?:deliver/fulltext|delivery|download)/",
                html_text,
                re.IGNORECASE,
            )
        )
    )
    link_labels = [
        _normalized_space(_fetch_html.strip_tags(label)).lower()
        for label in re.findall(r"(?is)<a\b[^>]*>(.*?)</a>", html_text)
    ]
    chapter_links = sum(
        "chapter" in label or "pdf" in label for label in link_labels
    )
    book_toc_landing = (
        no_structured_article_prose
        and "table of contents" in normalized_text
        and chapter_links >= 2
    )
    metadata_discovery_shell = (
        metadata_page_without_prose
        or (strong_metadata_chrome and (weak_article_body or abstract_dominant_landing))
        or thin_linked_article_landing
    )
    reason = None
    if arxiv_abs_landing:
        reason = "arXiv abstract page exposes only the abstract; follow the linked PDF for article text"
    elif pubmed_record_landing:
        reason = "PubMed record page exposes bibliographic metadata, not the article body"
    elif ssrn_record_landing:
        reason = "SSRN record page exposes metadata or abstract, not the paper body"
    elif cinii_shell:
        reason = "CiNii record page exposes bibliographic metadata, not the article body"
    elif jmlr_article_landing:
        reason = "JMLR article page exposes abstract/metadata and a linked PDF, not the article body"
    elif acl_shell:
        reason = "ACL Anthology landing page with citation-export metadata and linked PDF"
    elif metadata_discovery_shell:
        reason = "metadata/discovery page exposes metadata or abstract, not the article body"
    elif generic_shell:
        reason = "metadata landing page with citation-export controls and linked PDF"
    elif discovery_wrapper:
        reason = "repository/search wrapper page with discovery controls, not article body"
    elif explicit_abstract_route:
        reason = "explicit abstract route without sustained source body"
    elif export_only_record:
        reason = "citation-export record without sustained source body"
    elif explicit_fulltext_unavailable:
        reason = "page explicitly states full text is not available"
    elif abstract_access_purchase_shell:
        reason = "abstract page exposes access and article-purchase controls without source body"
    elif repository_catalogue_record:
        reason = "citation catalogue record without sustained source body"
    elif repository_upload_placeholder:
        reason = "repository record requests a file upload because no full text is deposited"
    elif multiple_resolution_chooser:
        reason = "multiple-resolution chooser without source body"
    elif deferred_fulltext_placeholder:
        reason = "deferred full-text loading placeholder"
    elif book_toc_landing:
        reason = "book table-of-contents landing without source body"
    shell_markers = all_shell_markers
    if arxiv_abs_landing:
        shell_markers.append("arxiv abstract page")
    if pubmed_record_landing:
        shell_markers.append("pubmed metadata record")
    if ssrn_record_landing:
        shell_markers.append("ssrn metadata record")
    if jmlr_article_landing:
        shell_markers.append("jmlr article page")
    if metadata_discovery_shell:
        shell_markers.append("metadata/discovery shell")
    if cinii_shell:
        shell_markers.append("CiNii metadata shell")
    new_shell_markers = (
        (explicit_abstract_route, "explicit abstract route"),
        (export_only_record, "export-only record"),
        (explicit_fulltext_unavailable, "fulltext unavailable"),
        (abstract_access_purchase_shell, "abstract/access/purchase shell"),
        (repository_catalogue_record, "catalogue record"),
        (repository_upload_placeholder, "repository upload placeholder"),
        (multiple_resolution_chooser, "multiple-resolution chooser"),
        (deferred_fulltext_placeholder, "deferred-fulltext placeholder"),
        (book_toc_landing, "book toc landing"),
    )
    shell_markers.extend(marker for active, marker in new_shell_markers if active)
    return {
        "is_metadata_shell": (
            arxiv_abs_landing
            or pubmed_record_landing
            or ssrn_record_landing
            or jmlr_article_landing
            or metadata_discovery_shell
            or cinii_shell
            or acl_shell
            or generic_shell
            or discovery_wrapper
            or explicit_abstract_route
            or export_only_record
            or explicit_fulltext_unavailable
            or abstract_access_purchase_shell
            or repository_catalogue_record
            or repository_upload_placeholder
            or multiple_resolution_chooser
            or deferred_fulltext_placeholder
            or book_toc_landing
        ),
        "shell_reason": reason,
        "shell_markers": shell_markers,
        "has_pdf_link": has_pdf_link,
        "page_chars": page_chars,
        "abstract_chars": abstract_chars,
        "long_paragraphs_200": long_paragraphs_200,
        "long_paragraphs_400": long_paragraphs_400,
        "body_section_markers": body_section_markers,
        "force_metadata_shell": (
            dominant_wrapper_abstract
            or cinii_shell
            or repository_upload_placeholder
        ),
    }


def classify_html_content(
    base_url: str,
    html_text: str,
    meta: dict[str, list[str]] | None = None,
) -> dict:
    meta = meta or _meta_map(html_text)
    page_text = _extract_page_text(html_text)
    abstract_text, abstract_source = _fetch_html.extract_abstract_with_source(html_text, meta)
    shell = _metadata_shell_profile(base_url, html_text, page_text, abstract_text, meta)
    # These pages can contain enough navigation/help copy to clear the generic
    # prose threshold, but they are never source full text. Keep this separate
    # from paywall/challenge detection: a login or search response is neither.
    normalized_page = re.sub(r"\s+", " ", page_text).strip().lower()
    effective_url = _fetch_html.wayback_original_url(base_url) or base_url
    parsed_url = split_url(effective_url)
    path = (parsed_url.path or "").lower()
    auth_marker_count = sum(
        normalized_page.count(marker) for marker in ("sign in", "log in", "login")
    )
    login_or_search_shell = bool(
        re.search(r"/(?:login|sign[-_]?in|auth|search)(?:/|$)", path)
        or "no results found" in normalized_page
        or (auth_marker_count >= 2 and len(normalized_page) < 4000)
    )
    if login_or_search_shell:
        shell["is_metadata_shell"] = True
        shell["force_metadata_shell"] = True
        shell["shell_markers"] = list(shell["shell_markers"]) + ["login/search shell"]
        shell["shell_reason"] = "login or search page did not expose source text"
    access_gated = None
    if _html_fulltext_ok(page_text) and not shell["is_metadata_shell"]:
        access_gated = access_gate_reason(html_text, page_text, abstract_text)
    if access_gated:
        # Long enough for the size floor, but a preview, an abstract page or a
        # record without the body: never the cited article's full text.
        shell["shell_markers"] = list(shell["shell_markers"]) + [f"access gate: {access_gated}"]
        shell["shell_reason"] = f"page did not carry the article body ({access_gated})"
        content_kind = "abstract_html" if abstract_text else "landing_page"
    elif _html_fulltext_ok(page_text) and not shell["is_metadata_shell"]:
        content_kind = "fulltext_html"
    elif shell.get("force_metadata_shell"):
        content_kind = "metadata_shell"
    elif shell["is_metadata_shell"]:
        # Metadata/discovery shells may expose an abstract, but visible page
        # sections are often catalogue summaries. Only explicit abstract
        # metadata is safe to promote from this kind of landing.
        content_kind = "abstract_html" if abstract_source == "metadata" else "metadata_shell"
    elif abstract_text:
        content_kind = "abstract_html"
    else:
        content_kind = "landing_page"
    return {
        "content_kind": content_kind,
        "access_gated": access_gated,
        "page_text": page_text,
        "abstract_text": abstract_text,
        "abstract_source": abstract_source,
        "has_pdf_link": shell["has_pdf_link"],
        "shell_reason": shell["shell_reason"],
        "shell_markers": shell["shell_markers"],
        "page_chars": shell["page_chars"],
        "abstract_chars": shell["abstract_chars"],
        "long_paragraphs_200": shell.get("long_paragraphs_200"),
        "long_paragraphs_400": shell.get("long_paragraphs_400"),
        "body_section_markers": shell.get("body_section_markers"),
        "force_metadata_shell": shell.get("force_metadata_shell"),
    }



def _extract_page_text(html_text: str) -> str:
    # Use the same structural HTML converter as the manuscript parser.  Unlike a
    # manuscript, a fetched source does not need citation markers or its reference
    # list, so this returns only readable article prose for identity/verify.
    try:
        from core.parse import html_text as _canonical_html
        result = _canonical_html.to_canonical_text(html_text, preserve_markers=False)
        if result.get("outcome") in {"ok", "abstract_only"} and result.get("text"):
            return result["text"]
    except Exception:
        pass
    return _fetch_html.extract_page_text(html_text)
