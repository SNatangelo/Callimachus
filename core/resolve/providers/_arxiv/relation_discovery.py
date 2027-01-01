# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""arXiv-to-published relation discovery lookup."""

from __future__ import annotations

import json
import urllib.parse

from xml.etree import ElementTree as ET

from . import facade
from .atom_entries import _entry_authors
from .constants import _PUBLISHED_RELATION_CERTIFICATE, _PUBLISHED_RELATION_QUERY_CONTRACT
from .relation_proof import (
    _atom_observation_matches,
    _crossref_observation,
    _crossref_observation_matches,
    _published_relation_failure,
)
from .relation_unit import _text_sha256


def _discover_published_relation(ref: dict, source: dict, resolve_mod) -> dict:
    atom_url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
        {"id_list": source["arxiv_id"]},
    )
    try:
        atom_status, atom_body = resolve_mod._get(atom_url, accept="application/atom+xml")
    except Exception as exc:
        return _published_relation_failure(
            source, f"arXiv id_list lookup network: {type(exc).__name__}",
            outcome="inconclusive", completion="incomplete",
        )
    if not isinstance(atom_body, (bytes, str)):
        return _published_relation_failure(
            source, "arXiv id_list lookup returned no decodable response body",
            outcome="inconclusive", completion="incomplete",
        )
    atom_bytes = atom_body if isinstance(atom_body, bytes) else atom_body.encode("utf-8")
    atom_sha = _text_sha256(atom_bytes)
    if atom_status != 200:
        return _published_relation_failure(
            source, f"arXiv id_list lookup HTTP {atom_status}",
            outcome="inconclusive", completion="incomplete",
        )
    try:
        root = ET.fromstring(atom_bytes)
    except ET.ParseError:
        return _published_relation_failure(
            source, "arXiv id_list response was malformed XML", outcome="inconclusive",
        )
    ns = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    entries = root.findall("atom:entry", ns)
    if len(entries) != 1:
        return _published_relation_failure(
            source, "arXiv id_list response did not contain exactly one entry",
        )
    entry = entries[0]
    entry_ids = entry.findall("atom:id", ns)
    doi_nodes = entry.findall("arxiv:doi", ns)
    journal_nodes = entry.findall("arxiv:journal_ref", ns)
    authors = _entry_authors(entry, ns)
    atom = {
        "request_url": atom_url,
        "response_sha256": atom_sha,
        "entry_count": len(entries),
        "entry_id": (entry_ids[0].text or "").strip() if len(entry_ids) == 1 else None,
        "doi_count": len(doi_nodes),
        "doi": (doi_nodes[0].text or "").strip() if len(doi_nodes) == 1 else None,
        "journal_ref_count": len(journal_nodes),
        "journal_ref": (journal_nodes[0].text or "").strip() if len(journal_nodes) == 1 else None,
        "first_author": authors[0] if authors else None,
        "author_count": len(authors),
    }
    atom_ok, atom_reason = _atom_observation_matches(source, atom)
    if not atom_ok:
        return _published_relation_failure(source, atom_reason, atom=atom)
    crossref_url = "https://api.crossref.org/works/" + urllib.parse.quote(atom["doi"], safe="")
    try:
        crossref_status, crossref_body = resolve_mod._get(crossref_url)
    except Exception as exc:
        return _published_relation_failure(
            source, f"Crossref direct lookup network: {type(exc).__name__}",
            outcome="inconclusive", completion="incomplete", atom=atom,
        )
    if not isinstance(crossref_body, (bytes, str)):
        return _published_relation_failure(
            source, "Crossref direct lookup returned no decodable response body",
            outcome="inconclusive", completion="incomplete", atom=atom,
        )
    crossref_bytes = crossref_body if isinstance(crossref_body, bytes) else crossref_body.encode("utf-8")
    crossref_sha = _text_sha256(crossref_bytes)
    if crossref_status != 200:
        return _published_relation_failure(
            source, f"Crossref direct lookup HTTP {crossref_status}",
            outcome="inconclusive", completion="incomplete", atom=atom,
        )
    try:
        payload = json.loads(crossref_bytes)
    except (TypeError, ValueError):
        return _published_relation_failure(
            source, "Crossref direct response was malformed JSON", atom=atom,
        )
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, dict):
        return _published_relation_failure(
            source, "Crossref direct response has no work record", atom=atom,
        )
    crossref = _crossref_observation(message, crossref_url, crossref_sha)
    if crossref is None:
        return _published_relation_failure(
            source, "Crossref direct work record lacks a complete publication observation",
            atom=atom,
        )
    crossref_ok, crossref_reason, compared = _crossref_observation_matches(source, atom, crossref)
    if not crossref_ok or compared is None:
        return _published_relation_failure(
            source, crossref_reason, atom=atom, crossref=crossref,
        )

    proof = {
        "marker": _PUBLISHED_RELATION_CERTIFICATE,
        "source": source,
        "atom": atom,
        "crossref": crossref,
    }
    title_overlap = resolve_mod.title_overlap(compared["title"], ref.get("raw_entry"))
    metadata_match = {
        "title_overlap": title_overlap,
        "matched_year": compared["year"],
        "matched_venue": compared["primary_container"],
        "matched_first_author": compared["first_author"]["family"],
        "cited_first_author": source["author"]["family"],
        "author_match": True,
        "year_match": True,
        "ordinal_conflict": False,
        "metadata_conflict": False,
        "coordinate_comparisons": compared["coordinate_comparisons"],
        "arxiv_published_relation_certificate": proof,
    }
    result = {
        "status": "resolved",
        "via": "crossref_metadata",
        "matched_title": compared["title"],
        "matched_authors": [compared["first_author"]["family"]],
        "matched_year": compared["year"],
        "doi": crossref["doi"],
        "work_type": crossref["type"],
        "reason": "native arXiv published relation and direct Crossref journal unit agree",
        "resolution_basis": "metadata_search",
        "existence_confidence": "high",
        "fulltext_exists": "unknown",
        "oa_status": "unknown",
        "fulltext_links": [],
        "retracted": False,
        "metadata_match": metadata_match,
        "resolved_identifier": {
            "type": "doi",
            "value": crossref["doi"],
            "validated_via": _PUBLISHED_RELATION_CERTIFICATE,
        },
        "identity_search": {
            "resolver": "arxiv",
            "query_contract": _PUBLISHED_RELATION_QUERY_CONTRACT,
            "completion": "complete",
            "outcome": "compatible_identity",
        },
    }
    if not facade()._published_relation_proof_is_valid(ref, result, [result]):
        return _published_relation_failure(
            source, "serialized native relation proof failed its own recheck",
            atom=atom, crossref=crossref,
        )
    return result
