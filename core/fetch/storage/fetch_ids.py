#!/usr/bin/env python3
# core/fetch/storage/fetch_ids.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identifier normalisation and extraction helpers for fetch storage."""

from __future__ import annotations

import hashlib
import re
import urllib.parse
from xml.etree import ElementTree as ET


_DOI_IN_TEXT_RE = re.compile(r"\b10\.\d{4,9}/\S+", re.IGNORECASE)


def _normalise_doi(value: object) -> str | None:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    text = re.sub(r"^doi:\s*", "", text).rstrip(".,;)")
    return text if text.startswith("10.") else None


def _doi_values_in_text(text: str) -> set[str]:
    values = {
        _normalise_doi(match.group(0))
        for match in _DOI_IN_TEXT_RE.finditer(text or "")
    }
    values.discard(None)
    return values


def _arxiv_id(value: object) -> str | None:
    text = urllib.parse.unquote(str(value or ""))
    identifier = r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?/\d{7})"
    bare = re.fullmatch(rf"\s*({identifier})(?:v\d+)?\s*", text, flags=re.IGNORECASE)
    if bare:
        return bare.group(1)
    match = re.search(
        rf"(?:arxiv[.:/]|(?:abs|pdf|html)/)({identifier})(?:v\d+)?(?:\.pdf)?",
        text,
        flags=re.IGNORECASE,
    )
    return match.group(1) if match else None


def _arxiv_latest_version(arxiv_id: str, get_fn) -> dict | None:
    """Query one exact arXiv record through the supplied audited Fetch callback."""
    if not callable(get_fn) or not isinstance(arxiv_id, str) or not _arxiv_id(arxiv_id):
        return None
    request_url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({
        "id_list": arxiv_id,
    })
    try:
        response = get_fn(request_url)
    except Exception:
        return None
    if not isinstance(response, dict):
        return None
    status = response.get("status")
    body = response.get("body")
    if response.get("url") != request_url:
        return None
    if type(status) is not int or status != 200:
        return None
    if isinstance(body, bytes):
        body_bytes = body
    elif isinstance(body, str):
        body_bytes = body.encode("utf-8")
    else:
        return None
    response_sha256 = hashlib.sha256(body_bytes).hexdigest()
    atom_namespace = "http://www.w3.org/2005/Atom"
    try:
        feed = ET.fromstring(body_bytes)
    except (ET.ParseError, ValueError):
        return None
    if feed.tag != f"{{{atom_namespace}}}feed":
        return None
    entries = feed.findall(f"{{{atom_namespace}}}entry")
    if len(entries) != 1:
        return None
    entry_id = (entries[0].findtext(f"{{{atom_namespace}}}id") or "").strip()
    try:
        parsed_id = urllib.parse.urlsplit(entry_id)
        port = parsed_id.port
    except ValueError:
        return None
    if (
        parsed_id.scheme.lower() not in {"http", "https"}
        or parsed_id.hostname not in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}
        or parsed_id.username is not None
        or parsed_id.password is not None
        or port is not None
        or parsed_id.query
        or parsed_id.fragment
    ):
        return None
    identifier = r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?/\d{7})"
    match = re.fullmatch(
        rf"/abs/({identifier})v([1-9]\d*)",
        parsed_id.path,
        flags=re.IGNORECASE | re.ASCII,
    )
    if match is None or match.group(1).casefold() != arxiv_id.casefold():
        return None
    return {
        "version": int(match.group(2)),
        "observation": {
            "request_url": request_url,
            "response_sha256": response_sha256,
        },
    }


def _acl_id(value: object) -> str | None:
    text = str(value or "").strip()
    if "://" in text:
        try:
            parsed = urllib.parse.urlsplit(text)
            if (parsed.scheme.lower() not in {"http", "https"}
                    or parsed.username is not None or parsed.password is not None
                    or parsed.port is not None or parsed.query or parsed.fragment):
                return None
        except ValueError:
            return None
        host = (parsed.hostname or "").lower().removeprefix("www.")
        path = urllib.parse.unquote(parsed.path).strip("/")
        if host in {"doi.org", "dx.doi.org"}:
            text = path
        elif host in {"aclanthology.org", "aclweb.org"}:
            text = path.removeprefix("anthology/")
            if text.endswith(".pdf"):
                text = text[:-4]
        else:
            return None
    doi = re.fullmatch(r"10\.(?:18653|3115)/v\d+/(.+)", text, re.IGNORECASE)
    if doi:
        text = doi.group(1)
    if re.fullmatch(r"[A-Za-z]\d{2}-\d{4}", text):
        return text.upper()
    if re.fullmatch(r"(?:19|20)\d{2}\.[a-z0-9][a-z0-9-]*\.\d+", text):
        return text
    return None


def _candidate_identifiers(candidate_context: dict | None) -> dict:
    identifiers = (candidate_context or {}).get("identifiers") or {}
    return identifiers if isinstance(identifiers, dict) else {}


def _resolved_doi_values(resolve_result: dict) -> set[str]:
    """Return DOI values from the canonical Resolve result fields only."""
    identity = resolve_result.get("identity")
    identity_doi = (
        _normalise_doi(identity.get("value"))
        if isinstance(identity, dict)
        else None
    )
    if not (
        isinstance(identity, dict)
        and str(identity.get("scheme") or "").lower() == "doi"
        and identity_doi
        and identity.get("is_strong") is True
        and identity.get("class_") == "global"
        and resolve_result.get("identity_state")
        in {"resolved_strong_declared", "resolved_strong_discovered"}
        and resolve_result.get("resolution_basis") == "doi"
    ):
        return set()

    values = {identity_doi, _normalise_doi(resolve_result.get("doi"))}
    resolved_identifier = resolve_result.get("resolved_identifier") or {}
    if isinstance(resolved_identifier, dict) and str(
        resolved_identifier.get("type") or resolved_identifier.get("scheme") or ""
    ).lower() == "doi":
        values.add(_normalise_doi(resolved_identifier.get("value")))
    values.discard(None)
    return values


def _resolve_has_hard_identity_conflict(resolve_result: dict) -> bool:
    evidence = resolve_result.get("evidence_profile") or {}
    profiles = [
        resolve_result.get("metadata_match"),
        evidence.get("metadata_match"),
        (evidence.get("best_candidate") or {}).get("metadata_match"),
    ]
    if resolve_result.get("identity_conflict") or resolve_result.get("metadata_conflict"):
        return True
    for profile in profiles:
        if not isinstance(profile, dict):
            continue
        hard_conflicts = set(profile.get("hard_conflicts") or [])
        if (
            profile.get("metadata_conflict")
            or profile.get("author_conflict")
            or profile.get("venue_conflict")
            or hard_conflicts.intersection({"author", "venue"})
            or len(hard_conflicts.intersection({"author", "year", "venue"})) >= 2
        ):
            return True
    return False
