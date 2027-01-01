#!/usr/bin/env python3
# core/resolve/evidence/publisher_uri.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure source URI and publisher URL validation helpers."""

from __future__ import annotations

import ipaddress
import re
import urllib.parse
from typing import Any


_PUBLISHER_NATIVE_HTML_QUERY_CONTRACT = (
    "Crossref selected DOI publisher native HTML candidate lookup"
)
_PUBLISHER_NATIVE_URI_QUERY_CONTRACT = (
    "Crossref selected DOI publisher native PII URI candidate lookup"
)
_PUBLISHER_NATIVE_URI_VALIDATED_VIA = (
    "crossref:publisher_native_pii_uri_attestation"
)


def _publisher_literal_article_uri(ref: dict[str, Any]) -> tuple[str, str, str] | None:
    """Extract the one literal article URL and exact PII path segment from source."""
    raw_entry = ref.get("raw_entry")
    if not isinstance(raw_entry, str):
        return None
    urls = re.findall(r"https?://[^\s<>\"']+", raw_entry, flags=re.IGNORECASE)
    if len(urls) != 1:
        return None
    source_uri = urls[0].rstrip(".,;:!?]")
    while source_uri.endswith(")") and source_uri.count("(") < source_uri.count(")"):
        source_uri = source_uri[:-1]
    try:
        parsed = urllib.parse.urlsplit(source_uri)
    except ValueError:
        return None
    segments = parsed.path.strip("/").split("/")
    if (
        not parsed.hostname
        or len(segments) != 3
        or segments[0].casefold() != "article"
        or segments[2].casefold() != "fulltext"
        or not segments[1]
        or "%" in segments[1]
    ):
        return None
    return source_uri, parsed.hostname.rstrip(".").casefold(), segments[1]



def _public_http_host(url: object) -> str | None:
    """Validate public-URL syntax without resolving names or making a request."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urllib.parse.urlsplit(url.strip())
        port = parsed.port
    except (TypeError, ValueError):
        return None
    scheme = parsed.scheme.lower()
    if (
        scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or port not in {None, 80 if scheme == "http" else 443}
    ):
        return None
    host = parsed.hostname.rstrip(".").lower()
    if (
        not host
        or host == "localhost"
        or host.endswith((".localhost", ".local", ".internal"))
    ):
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            normalized_host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return None
        labels = normalized_host.split(".")
        if (
            len(normalized_host) > 253
            or len(labels) < 2
            or any(
                not label
                or len(label) > 63
                or re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label) is None
                for label in labels
            )
        ):
            return None
        return normalized_host
    else:
        if not address.is_global:
            return None
        return address.compressed



def _audit_url(url: object) -> str:
    """Remove query credentials from human-readable URL provenance."""
    if not isinstance(url, str):
        return ""
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
