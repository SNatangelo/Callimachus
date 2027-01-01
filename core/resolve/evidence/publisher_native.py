#!/usr/bin/env python3
# core/resolve/evidence/publisher_native.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Publisher-native corroboration and proof validation."""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Callable

try:
    from .publisher_uri import (
        _PUBLISHER_NATIVE_HTML_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
        _audit_url,
        _public_http_host,
        _publisher_literal_article_uri,
    )
    from .. import retraction_watch as _rw
    from ..retraction_basis import registry_flag
    from ..matching.profiles import (
        _metadata_candidate_rejection_reason,
        _metadata_match_profile,
    )
    from ..matching.titles import _title_key
except ImportError:  # direct execution fallback
    from resolve.evidence.publisher_uri import (
        _PUBLISHER_NATIVE_HTML_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
        _audit_url,
        _public_http_host,
        _publisher_literal_article_uri,
    )
    from resolve import retraction_watch as _rw
    from resolve.retraction_basis import registry_flag
    from resolve.matching.profiles import (
        _metadata_candidate_rejection_reason,
        _metadata_match_profile,
    )
    from resolve.matching.titles import _title_key


def _publisher_resource_url(message: dict) -> str | None:
    """Choose one URL expressly returned by Crossref for its publication page."""
    resource = message.get("resource")
    if resource is not None:
        if not isinstance(resource, dict):
            return None
        primary = resource.get("primary")
        if not isinstance(primary, dict):
            return None
        url = primary.get("URL")
        return url if isinstance(url, str) and url.strip() else None

    links = message.get("link")
    if not isinstance(links, list):
        return None
    candidates = []
    for link in links:
        if not isinstance(link, dict):
            continue
        content_type = str(link.get("content-type") or "").split(";", 1)[0].strip().lower()
        url = link.get("URL")
        if (
            content_type in {"text/html", "application/xhtml+xml"}
            and isinstance(url, str)
            and url.strip()
        ):
            candidates.append(url.strip())
    unique = list(dict.fromkeys(candidates))
    return unique[0] if len(unique) == 1 else None


def _publisher_native_doi_candidate(
    ref: dict,
    doi: str,
    *,
    get: Callable[..., tuple[int, object]],
    get_with_final_url: Callable[..., tuple[int, object, object]],
    get_crossref: Callable[[], object],
    normalize_doi: Callable[..., str | None],
) -> dict:
    """Corroborate one weak Crossref DOI lead with its returned publisher page."""
    crossref = get_crossref()
    requested_doi = normalize_doi(doi)
    query_contract = _PUBLISHER_NATIVE_HTML_QUERY_CONTRACT
    request_url = None
    crossref_digest = None
    publisher_url = None
    final_url = None
    html_digest = None
    native_profile = None

    def failed(
        reason: str,
        *,
        outcome: str = "inconclusive",
        completion: str = "incomplete",
        status: str = "unresolved",
        matched_title: str | None = None,
        metadata_match: dict | None = None,
    ) -> dict:
        provenance = []
        if request_url:
            provenance.append(f"query_url={request_url}")
        if publisher_url:
            provenance.append(f"publisher_url={_audit_url(publisher_url)}")
        if final_url:
            provenance.append(f"final_url={_audit_url(final_url)}")
        if html_digest:
            provenance.append(f"decoded_response_sha256={html_digest}")
        if crossref_digest:
            provenance.append(f"crossref_decoded_response_sha256={crossref_digest}")
        result = {
            "status": status,
            "via": "publisher_native_metadata",
            "reason": "; ".join([reason, *provenance]),
            "candidate_identifiers": {"doi": requested_doi} if requested_doi else {},
            "identity_search": {
                "resolver": "crossref",
                "query_contract": query_contract,
                "completion": completion,
                "outcome": outcome,
            },
        }
        if matched_title:
            result["matched_title"] = matched_title
        if metadata_match is not None:
            result["metadata_match"] = metadata_match
        return result

    if ref.get("doi"):
        return failed(
            "publisher corroboration applies only to citations without a declared DOI",
            completion="not_run", status="unverified",
        )
    if not requested_doi:
        return failed("Crossref discovery supplied no usable DOI", completion="not_run")

    request_url = (
        "https://api.crossref.org/works/"
        + urllib.parse.quote(requested_doi, safe="")
    )
    try:
        crossref_status, crossref_body = get(request_url)
    except Exception as exc:
        return failed(f"Crossref direct candidate lookup network: {type(exc).__name__}")
    if isinstance(crossref_body, bytes):
        try:
            crossref_text = crossref_body.decode("utf-8")
        except UnicodeDecodeError:
            return failed("Crossref direct candidate body was not valid UTF-8")
    elif isinstance(crossref_body, str):
        crossref_text = crossref_body
    else:
        return failed("Crossref direct candidate returned no decodable response body")
    crossref_digest = hashlib.sha256(crossref_text.encode("utf-8")).hexdigest()
    if crossref_status != 200:
        return failed(f"Crossref direct candidate lookup HTTP {crossref_status}")
    try:
        crossref_payload = json.loads(crossref_text)
    except (TypeError, ValueError):
        return failed("Crossref direct candidate returned malformed JSON")
    message = crossref_payload.get("message") if isinstance(crossref_payload, dict) else None
    if not isinstance(message, dict):
        return failed("Crossref direct candidate response is malformed")
    direct_doi = normalize_doi(message.get("DOI"))
    if not direct_doi or direct_doi.casefold() != requested_doi.casefold():
        return failed(
            "Crossref direct record did not confirm the selected DOI",
            outcome="candidate_incompatible", completion="complete", status="unverified",
        )
    if str(message.get("type") or "").strip().casefold() != "journal-article":
        return failed(
            "Crossref direct record is not a journal article",
            outcome="candidate_incompatible", completion="complete", status="unverified",
        )
    direct_title = getattr(crossref, "_crossref_complete_title", lambda _msg: None)(message)
    if not isinstance(direct_title, str) or not direct_title.strip():
        return failed(
            "Crossref direct record has no title to validate",
            outcome="candidate_incompatible", completion="complete", status="unverified",
        )
    direct_profile = crossref._crossref_metadata_match_profile(ref, message)
    if (
        direct_profile.get("author_match") is not True
        or direct_profile.get("year_match") is not True
        or direct_profile.get("ordinal_conflict") is True
        or direct_profile.get("metadata_conflict") is True
        or _metadata_candidate_rejection_reason(
            ref, direct_title, direct_profile, candidate_type="journal-article",
        ) is not None
    ):
        return failed(
            "Crossref direct metadata does not support the selected author, year, and article unit",
            outcome="candidate_incompatible", completion="complete", status="unverified",
            matched_title=direct_title, metadata_match=direct_profile,
        )

    publisher_url = _publisher_resource_url(message)
    requested_host = _public_http_host(publisher_url)
    if publisher_url is None or requested_host is None:
        return failed(
            "Crossref direct record has no single safe public publisher HTML URL",
            outcome="inconclusive", completion="incomplete", status="unverified",
            matched_title=direct_title, metadata_match=direct_profile,
        )
    try:
        html_status, html_body, final_url = get_with_final_url(
            publisher_url,
            accept="text/html,application/xhtml+xml",
        )
    except Exception as exc:
        return failed(
            f"publisher HTML lookup network: {type(exc).__name__}",
            matched_title=direct_title, metadata_match=direct_profile,
        )
    final_host = _public_http_host(final_url)
    if final_host is None or final_host != requested_host:
        return failed(
            "publisher HTML response used an unsafe or foreign redirect target",
            outcome="inconclusive", completion="incomplete", status="unverified",
            matched_title=direct_title, metadata_match=direct_profile,
        )
    if isinstance(html_body, bytes):
        try:
            html_text = html_body.decode("utf-8")
        except UnicodeDecodeError:
            return failed("publisher HTML body was not valid UTF-8", matched_title=direct_title)
    elif isinstance(html_body, str):
        html_text = html_body
    else:
        return failed("publisher HTML response had no decodable body", matched_title=direct_title)
    html_digest = hashlib.sha256(html_text.encode("utf-8")).hexdigest()
    if html_status != 200:
        return failed(
            f"publisher HTML lookup HTTP {html_status}",
            outcome="inconclusive", completion="incomplete", status="unverified",
            matched_title=direct_title, metadata_match=direct_profile,
        )

    try:
        from .. import user_sources as user_sources_module
    except ImportError:  # direct execution fallback
        from resolve import user_sources as user_sources_module
    native = user_sources_module._publisher_citation_metadata(html_text)

    def one(name: str, *, optional: bool = False) -> str | None:
        values = native.get(name)
        if values is None:
            return None if optional else ""
        if not isinstance(values, list):
            return ""
        clean = [value.strip() for value in values if isinstance(value, str) and value.strip()]
        if not clean:
            return None if optional else ""
        if len(set(clean)) != 1:
            return ""
        return clean[0]

    native_doi = normalize_doi(one("citation_doi"))
    native_title = one("citation_title")
    native_journal = one("citation_journal_title")
    native_volume = one("citation_volume")
    native_issue = one("citation_issue", optional=True)
    native_first = one("citation_firstpage")
    native_last = one("citation_lastpage")
    native_date = one("citation_publication_date")
    native_type = one("citation_article_type")
    raw_authors = native.get("citation_author")
    authors: list[dict[str, str]] = []
    matched_authors: list[str] = []
    if isinstance(raw_authors, list):
        for raw_author in raw_authors:
            if not isinstance(raw_author, str) or raw_author.count(",") != 1:
                authors = []
                break
            family, given = (part.strip() for part in raw_author.split(",", 1))
            if not family or not given or any(ord(char) < 32 for char in family + given):
                authors = []
                break
            authors.append({"family": family, "given": given})
            matched_authors.append(f"{given} {family}")
    year_match = re.fullmatch(
        r"((?:18|19|20)\d{2})(?:[-/]\d{1,2}(?:[-/]\d{1,2})?)?",
        native_date or "",
    )
    if (
        not native_doi
        or native_doi.casefold() != requested_doi.casefold()
        or not native_title
        or not native_journal
        or not native_volume
        or re.fullmatch(r"[A-Za-z0-9]+", native_volume) is None
        or native_issue == ""
        or (
            native_issue is not None
            and any(ord(char) < 32 for char in native_issue)
        )
        or not native_first
        or re.fullmatch(r"[A-Za-z0-9]+", native_first) is None
        or not native_last
        or re.fullmatch(r"[A-Za-z0-9]+", native_last) is None
        or not native_type
        or native_type.strip().casefold() != "article"
        or not authors
        or year_match is None
    ):
        return failed(
            "publisher native citation metadata is incomplete, ambiguous, or not a journal article",
            outcome="inconclusive", completion="incomplete", status="unverified",
            matched_title=native_title or direct_title,
            metadata_match=direct_profile,
        )
    native_year = int(year_match.group(1))
    native_page = (
        native_first if native_first == native_last
        else f"{native_first}-{native_last}"
    )
    native_record = {
        "DOI": native_doi,
        "type": "journal-article",
        "title": [native_title],
        "author": authors,
        "published-print": {"date-parts": [[native_year]]},
        "container-title": [native_journal],
        "volume": native_volume,
        "issue": native_issue,
        "page": native_page,
    }
    native_profile = _metadata_match_profile(ref, native_record, native_title)
    if (
        native_profile.get("title_overlap") is None
        or native_profile.get("title_overlap") < 0.90
        or native_profile.get("author_match") is not True
        or native_profile.get("year_match") is not True
        or native_profile.get("ordinal_conflict") is True
        or native_profile.get("metadata_conflict") is True
    ):
        return failed(
            "publisher native metadata does not meet unchanged title, author, and year gates",
            outcome="candidate_incompatible", completion="complete", status="unverified",
            matched_title=native_title, metadata_match=native_profile,
        )
    rejection_reason = _metadata_candidate_rejection_reason(
        ref, native_title, native_profile, candidate_type="journal-article",
    )
    if rejection_reason:
        return failed(
            rejection_reason,
            outcome="candidate_incompatible", completion="complete", status="unverified",
            matched_title=native_title, metadata_match=native_profile,
        )

    safe_final_url = _audit_url(final_url)
    reason = (
        "Crossref-selected DOI corroborated by publisher native citation metadata; "
        "direct Crossref validation required"
        f"; query_url={request_url}"
        f"; final_url={safe_final_url}"
        f"; decoded_response_sha256={html_digest}"
        f"; crossref_decoded_response_sha256={crossref_digest}"
    )
    return {
        "status": "resolved",
        "via": "publisher_native_metadata",
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "doi": native_doi,
        "matched_title": native_title,
        "matched_authors": matched_authors,
        "matched_year": native_year,
        "work_type": "journal-article",
        "metadata_match": native_profile,
        **registry_flag(_rw.is_retracted(native_doi)),
        "reason": reason,
        "identity_search": {
            "resolver": "crossref",
            "query_contract": query_contract,
            "completion": "complete",
            "outcome": "compatible_identity",
        },
    }


def _publisher_declared_elsevier_xml_url(message: dict) -> str | None:
    content_domain = message.get("content-domain")
    if not isinstance(content_domain, dict):
        return None
    domains = content_domain.get("domain")
    if isinstance(domains, str):
        domains = [domains]
    if not isinstance(domains, list):
        return None
    normalized_domains = {
        item.strip().casefold().rstrip(".")
        for item in domains
        if isinstance(item, str) and item.strip()
    }
    if "elsevier.com" not in normalized_domains:
        return None
    links = message.get("link")
    if not isinstance(links, list):
        return None
    xml_links = []
    for link in links:
        if not isinstance(link, dict):
            continue
        content_type = str(link.get("content-type") or "").split(";", 1)[0]
        if content_type.strip().casefold() == "text/xml":
            xml_links.append(link)
    if len(xml_links) != 1:
        return None
    link = xml_links[0]
    url = link.get("URL")
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    except ValueError:
        return None
    if (
        parsed.scheme.casefold() != "https"
        or _public_http_host(url) != "api.elsevier.com"
        or parsed.netloc.casefold() != "api.elsevier.com"
        or re.fullmatch(r"/content/article/PII:[^/]+", parsed.path) is None
        or query != [("httpAccept", "text/xml")]
        or link.get("intended-application") != "text-mining"
    ):
        return None
    return url


def _publisher_native_pii_uri_candidate(
    ref: dict,
    doi: str,
    *,
    get: Callable[..., tuple[int, object]],
    get_with_final_url: Callable[..., tuple[int, object, object]],
    get_crossref: Callable[[], object],
    normalize_doi: Callable[..., str | None],
) -> dict:
    """Corroborate one selected DOI through a Crossref-declared Elsevier PII URI."""
    crossref = get_crossref()
    requested_doi = normalize_doi(doi)
    source_uri_info = _publisher_literal_article_uri(ref)
    source_uri = source_uri_info[0] if source_uri_info else None
    source_host = _public_http_host(source_uri) if source_uri else None
    source_pii = source_uri_info[2] if source_uri_info else None
    if source_host is None:
        source_uri_info = None
        source_uri = None
        source_pii = None
    direct_request_url = None
    xml_request_url = None
    final_url = None
    crossref_digest = None
    xml_digest = None
    direct_profile = None
    direct_title = None

    def failed(
        reason: str,
        *,
        outcome: str = "inconclusive",
        completion: str = "incomplete",
        matched_title: str | None = None,
        metadata_match: dict | None = None,
    ) -> dict:
        provenance = []
        if direct_request_url:
            provenance.append(f"crossref_query_url={_audit_url(direct_request_url)}")
        if xml_request_url:
            # This route accepts a fixed, noncredentialed XML query only.
            provenance.append(f"query_url={xml_request_url}")
        if source_uri:
            provenance.append(f"source_uri={_audit_url(source_uri)}")
        if source_pii:
            provenance.append(f"source_pii={source_pii}")
        if final_url:
            provenance.append(f"final_url={_audit_url(final_url)}")
        if xml_digest:
            provenance.append(f"decoded_response_sha256={xml_digest}")
        if crossref_digest:
            provenance.append(f"crossref_decoded_response_sha256={crossref_digest}")
        attempt = {
            "status": "unverified",
            "via": "publisher_native_uri_metadata",
            "reason": "; ".join([reason, *provenance]),
            "candidate_identifiers": {"doi": requested_doi} if requested_doi else {},
            "identity_search": {
                "resolver": "crossref",
                "query_contract": _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
                "completion": completion,
                "outcome": outcome,
            },
        }
        if matched_title:
            attempt["matched_title"] = matched_title
        if metadata_match is not None:
            attempt["metadata_match"] = metadata_match
        return attempt

    if ref.get("doi"):
        return failed(
            "publisher URI corroboration applies only to citations without a declared DOI",
            completion="not_run",
        )
    if not requested_doi:
        return failed("Crossref discovery supplied no usable DOI", completion="not_run")
    if source_uri_info is None:
        return failed(
            "citation has no single literal article URI with a source PII path segment",
            outcome="candidate_incompatible",
            completion="complete",
        )
    raw_entry = ref.get("raw_entry")
    if not isinstance(raw_entry, str):
        return failed("citation source entry is unavailable for proof binding")
    try:
        source_entry_sha256 = hashlib.sha256(raw_entry.encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        return failed("citation source entry is not valid UTF-8")

    direct_request_url = (
        "https://api.crossref.org/works/"
        + urllib.parse.quote(requested_doi, safe="")
    )
    try:
        direct_status, direct_body = get(direct_request_url)
    except Exception as exc:
        return failed(f"Crossref direct candidate lookup network: {type(exc).__name__}")
    if isinstance(direct_body, bytes):
        try:
            direct_text = direct_body.decode("utf-8")
        except UnicodeDecodeError:
            return failed("Crossref direct candidate body was not valid UTF-8")
    elif isinstance(direct_body, str):
        direct_text = direct_body
    else:
        return failed("Crossref direct candidate returned no decodable response body")
    crossref_digest = hashlib.sha256(direct_text.encode("utf-8")).hexdigest()
    if direct_status != 200:
        return failed(f"Crossref direct candidate lookup HTTP {direct_status}")
    try:
        direct_payload = json.loads(direct_text)
    except (TypeError, ValueError):
        return failed("Crossref direct candidate returned malformed JSON")
    message = direct_payload.get("message") if isinstance(direct_payload, dict) else None
    if not isinstance(message, dict):
        return failed("Crossref direct candidate response is malformed")
    direct_doi = normalize_doi(message.get("DOI"))
    if not direct_doi or direct_doi.casefold() != requested_doi.casefold():
        return failed(
            "Crossref direct record did not confirm the selected DOI",
            outcome="candidate_incompatible",
            completion="complete",
        )
    if str(message.get("type") or "").strip().casefold() != "journal-article":
        return failed(
            "Crossref direct record is not a journal article",
            outcome="candidate_incompatible",
            completion="complete",
        )
    direct_title = getattr(crossref, "_crossref_complete_title", lambda _msg: None)(message)
    if not isinstance(direct_title, str) or not direct_title.strip():
        return failed(
            "Crossref direct record has no title to validate",
            outcome="candidate_incompatible",
            completion="complete",
        )
    direct_profile = crossref._crossref_metadata_match_profile(ref, message)
    if (
        direct_profile.get("author_match") is not True
        or direct_profile.get("year_match") is not True
        or direct_profile.get("ordinal_conflict") is True
        or direct_profile.get("metadata_conflict") is True
        or _metadata_candidate_rejection_reason(
            ref, direct_title, direct_profile, candidate_type="journal-article",
        ) is not None
    ):
        return failed(
            "Crossref direct metadata does not support the cited author, year, and article unit",
            outcome="candidate_incompatible",
            completion="complete",
            matched_title=direct_title,
            metadata_match=direct_profile,
        )
    content_domain = message.get("content-domain")
    domains = content_domain.get("domain") if isinstance(content_domain, dict) else None
    if isinstance(domains, str):
        domains = [domains]
    declared_domains = {
        item.strip().casefold().rstrip(".")
        for item in domains or ()
        if isinstance(item, str) and item.strip()
    }
    if source_host not in declared_domains and not any(
        source_host == f"www.{domain}" for domain in declared_domains
    ):
        return failed(
            "citation URI host is not owned by the direct Crossref content-domain",
            outcome="candidate_incompatible",
            completion="complete",
            matched_title=direct_title,
            metadata_match=direct_profile,
        )
    xml_request_url = _publisher_declared_elsevier_xml_url(message)
    if xml_request_url is None:
        return failed(
            "direct Crossref record has no unique supported Elsevier article XML link",
            matched_title=direct_title,
            metadata_match=direct_profile,
        )

    try:
        xml_status, xml_body, final_url = get_with_final_url(
            xml_request_url,
            accept="application/xml,text/xml",
        )
    except Exception as exc:
        return failed(
            f"publisher native XML lookup network: {type(exc).__name__}",
            matched_title=direct_title,
            metadata_match=direct_profile,
        )
    if _public_http_host(final_url) != "api.elsevier.com":
        return failed(
            "publisher XML response used an unsafe or foreign redirect target",
            matched_title=direct_title,
            metadata_match=direct_profile,
        )
    if isinstance(xml_body, bytes):
        try:
            xml_text = xml_body.decode("utf-8")
        except UnicodeDecodeError:
            return failed("publisher native XML body was not valid UTF-8", matched_title=direct_title)
    elif isinstance(xml_body, str):
        xml_text = xml_body
    else:
        return failed("publisher native XML response had no decodable body", matched_title=direct_title)
    xml_digest = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
    if xml_status != 200:
        return failed(
            f"publisher native XML lookup HTTP {xml_status}",
            matched_title=direct_title,
            metadata_match=direct_profile,
        )
    if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
        return failed("publisher native XML declarations are unsupported", matched_title=direct_title)
    try:
        root = ET.fromstring(xml_text)
    except (ET.ParseError, ValueError):
        return failed("publisher native XML response was malformed", matched_title=direct_title)

    def local_name(element) -> str:
        return element.tag.rsplit("}", 1)[-1].casefold() if isinstance(element.tag, str) else ""

    if local_name(root) not in {"full-text-retrieval-response", "fulltextresponse"}:
        return failed("publisher native XML has an unsupported root element", matched_title=direct_title)
    coredata_nodes = [element for element in root.iter() if local_name(element) == "coredata"]
    if len(coredata_nodes) != 1:
        return failed("publisher native XML has no unique coredata record", matched_title=direct_title)
    coredata = coredata_nodes[0]

    def one_xml_text(name: str) -> str | None:
        values = [
            (element.text or "").strip()
            for element in coredata.iter()
            if local_name(element) == name.casefold()
        ]
        if len(values) != 1 or not values[0]:
            return None
        return values[0]

    native_doi = normalize_doi(one_xml_text("doi"))
    native_identifier = one_xml_text("identifier")
    native_pii = one_xml_text("pii")
    native_title = one_xml_text("title")
    native_container = one_xml_text("publicationName")
    native_date = one_xml_text("coverDate")
    identifier_parts = [part.strip() for part in (native_identifier or "").split(";")]
    doi_identifiers = [
        part[len("doi:"):].strip()
        for part in identifier_parts
        if part.casefold().startswith("doi:")
    ]
    pii_identifiers = [
        part[len("pii:"):].strip()
        for part in identifier_parts
        if part.casefold().startswith("pii:")
    ]
    native_year_match = re.match(r"^((?:18|19|20)\d{2})(?:[-/].*)?$", native_date or "")
    direct_containers = message.get("container-title")
    if isinstance(direct_containers, str):
        direct_containers = [direct_containers]
    direct_container = next((
        item.strip() for item in direct_containers or ()
        if isinstance(item, str) and item.strip()
    ), None)
    direct_year = direct_profile.get("matched_year")
    native_container_key = re.sub(r"\s+", " ", native_container or "").casefold()
    direct_container_key = re.sub(r"\s+", " ", direct_container or "").casefold()
    if (
        not native_doi
        or native_doi.casefold() != requested_doi.casefold()
        or len(doi_identifiers) != 1
        or normalize_doi(doi_identifiers[0]).casefold() != requested_doi.casefold()
        or not native_pii
        or native_pii != source_pii
        or (
            pii_identifiers
            and (len(pii_identifiers) != 1 or pii_identifiers[0] != source_pii)
        )
        or not native_title
        or native_year_match is None
        or not isinstance(direct_year, int)
        or int(native_year_match.group(1)) != direct_year
        or not native_container_key
        or native_container_key != direct_container_key
    ):
        return failed(
            "publisher native PII, DOI, year, or container disagrees with the source and direct record",
            outcome="candidate_incompatible",
            completion="complete",
            matched_title=direct_title,
            metadata_match=direct_profile,
        )

    crossref_authors = getattr(crossref, "_matched_authors", lambda _msg: [])(message)
    proof = {
        "version": 1,
        "selected_doi": requested_doi,
        "source_uri": _audit_url(source_uri),
        "source_pii": source_pii,
        "source_entry_sha256": source_entry_sha256,
        "crossref_request_url": _audit_url(direct_request_url),
        "crossref_http_status": direct_status,
        "crossref_response_body": direct_text,
        "crossref_response_sha256": crossref_digest,
        "publisher_request_url": xml_request_url,
        "publisher_final_url": _audit_url(final_url),
        "publisher_http_status": xml_status,
        "publisher_response_body": xml_text,
        "publisher_response_sha256": xml_digest,
    }
    certified_profile = dict(direct_profile)
    certified_profile["_publisher_native_uri_proof"] = proof
    reason = (
        "Crossref-selected DOI corroborated by exact publisher PII-to-DOI metadata; "
        "direct Crossref validation required"
        f"; crossref_query_url={_audit_url(direct_request_url)}"
        f"; query_url={xml_request_url}"
        f"; source_uri={_audit_url(source_uri)}"
        f"; source_pii={source_pii}"
        f"; source_uri_sha256={hashlib.sha256(source_uri.encode('utf-8')).hexdigest()}"
        f"; source_pii_sha256={hashlib.sha256(source_pii.encode('utf-8')).hexdigest()}"
        f"; final_url={_audit_url(final_url)}"
        f"; decoded_response_sha256={xml_digest}"
        f"; crossref_decoded_response_sha256={crossref_digest}"
    )
    return {
        "status": "resolved",
        "via": "publisher_native_uri_metadata",
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "doi": requested_doi,
        "matched_title": direct_title,
        "matched_authors": crossref_authors,
        "matched_year": direct_year,
        "work_type": "journal-article",
        "metadata_match": certified_profile,
        **registry_flag(_rw.is_retracted(requested_doi)),
        "reason": reason,
        "identity_search": {
            "resolver": "crossref",
            "query_contract": _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
            "completion": "complete",
            "outcome": "compatible_identity",
        },
    }


def _publisher_native_uri_proof_is_valid(
    ref: dict,
    result: dict,
    attempt: dict,
    selected_doi: str,
    selected_metadata_match: dict | None,
    *,
    get_crossref: Callable[[], object],
    normalize_doi: Callable[..., str | None],
) -> bool:
    """Recompute a retained publisher PII proof from its stored response bodies."""
    proof_key = "_publisher_native_uri_proof"
    proof_fields = {
        "version", "selected_doi", "source_uri", "source_pii",
        "source_entry_sha256",
        "crossref_request_url", "crossref_http_status",
        "crossref_response_body", "crossref_response_sha256",
        "publisher_request_url", "publisher_final_url", "publisher_http_status",
        "publisher_response_body", "publisher_response_sha256",
    }
    try:
        proof = (attempt.get("metadata_match") or {}).get(proof_key)
        if type(proof) is not dict or set(proof) != proof_fields:
            return False
        if type(proof["version"]) is not int or proof["version"] != 1:
            return False
        source_entry_sha256 = proof["source_entry_sha256"]
        if (
            type(source_entry_sha256) is not str
            or re.fullmatch(r"[0-9a-f]{64}", source_entry_sha256) is None
        ):
            return False
        if (
            type(proof["crossref_http_status"]) is not int
            or proof["crossref_http_status"] != 200
            or type(proof["publisher_http_status"]) is not int
            or proof["publisher_http_status"] != 200
        ):
            return False
        for body_key, digest_key in (
            ("crossref_response_body", "crossref_response_sha256"),
            ("publisher_response_body", "publisher_response_sha256"),
        ):
            body = proof[body_key]
            digest = proof[digest_key]
            if (
                type(body) is not str
                or not body
                or type(digest) is not str
                or re.fullmatch(r"[0-9a-f]{64}", digest) is None
                or hashlib.sha256(body.encode("utf-8")).hexdigest() != digest
            ):
                return False

        source_uri_info = _publisher_literal_article_uri(ref)
        if source_uri_info is None:
            return False
        source_uri, source_host, source_pii = source_uri_info
        raw_entry = ref.get("raw_entry")
        if (
            not isinstance(raw_entry, str)
            or hashlib.sha256(raw_entry.encode("utf-8")).hexdigest()
            != source_entry_sha256
        ):
            return False
        if (
            proof["source_uri"] != _audit_url(source_uri)
            or proof["source_pii"] != source_pii
        ):
            return False

        doi = normalize_doi(selected_doi)
        if (
            not doi
            or normalize_doi(proof["selected_doi"]).casefold() != doi.casefold()
            or normalize_doi(attempt.get("doi")).casefold() != doi.casefold()
        ):
            return False
        expected_crossref_url = (
            "https://api.crossref.org/works/"
            + urllib.parse.quote(doi, safe="")
        )
        if proof["crossref_request_url"] != expected_crossref_url:
            return False

        direct_payload = json.loads(proof["crossref_response_body"])
        message = direct_payload.get("message") if isinstance(direct_payload, dict) else None
        if not isinstance(message, dict):
            return False
        crossref = get_crossref()
        direct_doi = normalize_doi(message.get("DOI"))
        if (
            not direct_doi
            or direct_doi.casefold() != doi.casefold()
            or str(message.get("type") or "").strip().casefold() != "journal-article"
        ):
            return False
        direct_title = getattr(crossref, "_crossref_complete_title", lambda _msg: None)(message)
        if not isinstance(direct_title, str) or not direct_title.strip():
            return False

        content_domain = message.get("content-domain")
        domains = content_domain.get("domain") if isinstance(content_domain, dict) else None
        if isinstance(domains, str):
            domains = [domains]
        declared_domains = {
            item.strip().casefold().rstrip(".")
            for item in domains or ()
            if isinstance(item, str) and item.strip()
        }
        if source_host not in declared_domains and not any(
            source_host == f"www.{domain}" for domain in declared_domains
        ):
            return False
        publisher_request_url = _publisher_declared_elsevier_xml_url(message)
        if (
            publisher_request_url is None
            or proof["publisher_request_url"] != publisher_request_url
            or not isinstance(proof["publisher_final_url"], str)
            or _audit_url(proof["publisher_final_url"]) != proof["publisher_final_url"]
            or _public_http_host(proof["publisher_final_url"]) != "api.elsevier.com"
        ):
            return False

        direct_profile = crossref._crossref_metadata_match_profile(ref, message)
        if (
            direct_profile.get("author_match") is not True
            or direct_profile.get("year_match") is not True
            or direct_profile.get("ordinal_conflict") is True
            or direct_profile.get("metadata_conflict") is True
            or _metadata_candidate_rejection_reason(
                ref, direct_title, direct_profile, candidate_type="journal-article",
            ) is not None
        ):
            return False
        attempt_profile = attempt.get("metadata_match")
        if not isinstance(attempt_profile, dict) or {
            key: value for key, value in attempt_profile.items() if key != proof_key
        } != direct_profile:
            return False
        if isinstance(selected_metadata_match, dict):
            selected_profile = {
                key: value for key, value in selected_metadata_match.items()
                if key != proof_key
            }
            if selected_profile != direct_profile:
                return False

        direct_year = direct_profile.get("matched_year")
        if (
            type(direct_year) is not int
            or attempt.get("matched_title") != direct_title
            or attempt.get("matched_year") != direct_year
            or attempt.get("work_type") != "journal-article"
            or attempt.get("matched_authors")
            != getattr(crossref, "_matched_authors", lambda _msg: [])(message)
            or result.get("status") != "resolved"
            or result.get("via") != "publisher_native_uri_metadata"
            or result.get("resolution_basis") != "metadata_search"
            or result.get("matched_title") != direct_title
            or result.get("work_type") != "journal-article"
            or (
                result.get("matched_year") is not None
                and result.get("matched_year") != direct_year
            )
        ):
            return False

        xml_text = proof["publisher_response_body"]
        if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
            return False
        try:
            root = ET.fromstring(xml_text)
        except (ET.ParseError, ValueError):
            return False

        def local_name(element) -> str:
            return element.tag.rsplit("}", 1)[-1].casefold() if isinstance(element.tag, str) else ""

        if local_name(root) not in {"full-text-retrieval-response", "fulltextresponse"}:
            return False
        coredata_nodes = [element for element in root.iter() if local_name(element) == "coredata"]
        if len(coredata_nodes) != 1:
            return False
        coredata = coredata_nodes[0]

        def one_xml_text(name: str) -> str | None:
            values = [
                (element.text or "").strip()
                for element in coredata.iter()
                if local_name(element) == name.casefold()
            ]
            if len(values) != 1 or not values[0]:
                return None
            return values[0]

        native_doi = normalize_doi(one_xml_text("doi"))
        native_identifier = one_xml_text("identifier")
        native_pii = one_xml_text("pii")
        native_title = one_xml_text("title")
        native_container = one_xml_text("publicationName")
        native_date = one_xml_text("coverDate")
        identifier_parts = [part.strip() for part in (native_identifier or "").split(";")]
        doi_identifiers = [
            part[len("doi:"):].strip()
            for part in identifier_parts
            if part.casefold().startswith("doi:")
        ]
        pii_identifiers = [
            part[len("pii:"):].strip()
            for part in identifier_parts
            if part.casefold().startswith("pii:")
        ]
        native_year_match = re.match(r"^((?:18|19|20)\d{2})(?:[-/].*)?$", native_date or "")
        direct_containers = message.get("container-title")
        if isinstance(direct_containers, str):
            direct_containers = [direct_containers]
        direct_container = next((
            item.strip() for item in direct_containers or ()
            if isinstance(item, str) and item.strip()
        ), None)
        normalized_native_container = re.sub(r"\s+", " ", native_container or "").casefold()
        normalized_direct_container = re.sub(r"\s+", " ", direct_container or "").casefold()
        return bool(
            native_doi
            and native_doi.casefold() == doi.casefold()
            and len(doi_identifiers) == 1
            and normalize_doi(doi_identifiers[0]).casefold() == doi.casefold()
            and native_pii == source_pii
            and (
                not pii_identifiers
                or (len(pii_identifiers) == 1 and pii_identifiers[0] == source_pii)
            )
            and native_title
            and _title_key(native_title) == _title_key(direct_title)
            and native_year_match is not None
            and int(native_year_match.group(1)) == direct_year
            and normalized_native_container
            and normalized_native_container == normalized_direct_container
        )
    except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return False



def _strip_untrusted_publisher_uri_marker(result: dict | None) -> None:
    if not isinstance(result, dict):
        return
    resolved_identifier = result.get("resolved_identifier")
    if (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == _PUBLISHER_NATIVE_URI_VALIDATED_VIA
    ):
        result.pop("resolved_identifier", None)
