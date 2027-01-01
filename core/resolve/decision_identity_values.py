#!/usr/bin/env python3
# core/resolve/decision_identity_values.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identity scheme normalization and declared-identity construction."""

from __future__ import annotations

import re

try:
    from .resolve_types import Identity
except ImportError:  # direct execution fallback
    from resolve.resolve_types import Identity


_GLOBAL_IDENTITY_SCHEMES = {"doi", "pmid", "isbn", "arxiv_id", "pmcid"}
_AUTHORITY_LOCAL_IDENTITY_SCHEMES = {"acl_id", "ssrn_abstract_id", "url"}
_STRONG_IDENTITY_SCHEMES = _GLOBAL_IDENTITY_SCHEMES | {"acl_id", "ssrn_abstract_id"}
_DOI_ASCII_CASE_TABLE = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz",
)


def _normalize_identity_value(scheme: str, value: str | None) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    scheme = str(scheme or "").strip().lower()
    if scheme == "doi":
        doi = re.sub(
            r"^https?://(?:dx\.)?doi\.org/", "", raw,
            flags=re.IGNORECASE | re.ASCII,
        ).strip()
        return doi.translate(_DOI_ASCII_CASE_TABLE)
    if scheme == "pmid":
        return re.sub(r"\D+", "", raw)
    if scheme == "isbn":
        return re.sub(r"[^0-9Xx]", "", raw).upper()
    if scheme == "url":
        return raw
    return raw


def _identity_class_for_scheme(scheme: str) -> str:
    if scheme in _GLOBAL_IDENTITY_SCHEMES:
        return "global"
    if scheme in _AUTHORITY_LOCAL_IDENTITY_SCHEMES:
        return "authority_local"
    return "none"


def _identity_from_parts(scheme: str | None, value: str | None) -> Identity:
    scheme_text = str(scheme or "").strip().lower() or "none"
    value_text = _normalize_identity_value(scheme_text, value)
    if not value_text:
        return Identity(scheme="none", value="", is_strong=False, class_="none")
    return Identity(
        scheme=scheme_text,
        value=value_text,
        is_strong=scheme_text in _STRONG_IDENTITY_SCHEMES,
        class_=_identity_class_for_scheme(scheme_text),
    )


def _declared_identity(ref: dict) -> Identity:
    if ref.get("doi"):
        return _identity_from_parts("doi", ref.get("doi"))
    if ref.get("pmid"):
        return _identity_from_parts("pmid", ref.get("pmid"))
    if ref.get("isbn"):
        return _identity_from_parts("isbn", ref.get("isbn"))
    if ref.get("url"):
        return _identity_from_parts("url", ref.get("url"))
    return _identity_from_parts("none", None)


def _arxiv_identity_from_result(result: dict | None) -> Identity:
    for link in (result or {}).get("fulltext_links") or []:
        url = str((link or {}).get("url") or "").strip()
        match = re.search(r"arxiv\.org/pdf/([^/?#]+?)(?:\.pdf)?$", url, flags=re.IGNORECASE)
        if match:
            return _identity_from_parts("arxiv_id", match.group(1))
    return _identity_from_parts("none", None)
