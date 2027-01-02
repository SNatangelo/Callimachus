#!/usr/bin/env python3
# core/parse/manuscript_footnotes.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Footnote source projection of parsed references (moved verbatim from parse_manuscript)."""

import hashlib


def _consume_footnote_source_metadata(
        references: list[dict], citations: list[dict], manuscript_id: str
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Project private footnote extraction evidence into typed parse payload rows."""
    notes: list[dict] = []
    sources: list[dict] = []
    parents: list[dict] = []
    note_for_ref: dict[str, str] = {}
    seen_notes: set[str] = set()
    for ref in references:
        projection = ref.pop("_footnote_projection", None)
        source = ref.pop("_footnote_source", None)
        if projection is not None:
            number = projection["note_number"]
            note_id = "footnote-" + hashlib.sha256(
                f"{manuscript_id}:{number}".encode("utf-8")
            ).hexdigest()[:24]
            if projection["role"] == "parent":
                if note_id not in seen_notes:
                    notes.append({"note_id": note_id, "manuscript_id": manuscript_id,
                                  "note_number": number,
                                  "raw_note": projection["raw_note"],
                                  "extraction_status": projection["extraction_status"]})
                    seen_notes.add(note_id)
                note_for_ref[ref["id"]] = note_id
                parents.append({"note_id": note_id, "ref_id": ref["id"]})
            elif projection["role"] == "source":
                sources.append({"note_id": note_id, "ref_id": ref["id"],
                                "source_order": projection["source_order"],
                                "raw_start": projection["raw_start"],
                                "raw_end": projection["raw_end"]})
            else:  # private parse metadata must never silently create a source.
                raise ValueError("unknown footnote projection role")
            continue
        if source is None:
            continue
        number = source["note_number"]
        note_id = "footnote-" + hashlib.sha256(
            f"{manuscript_id}:{number}".encode("utf-8")
        ).hexdigest()[:24]
        if note_id not in seen_notes:
            notes.append({"note_id": note_id, "manuscript_id": manuscript_id,
                          "note_number": number,
                          "raw_note": source["raw_note"],
                          "extraction_status": source["extraction_status"]})
            seen_notes.add(note_id)
        if source["extraction_status"] == "sources_extracted":
            sources.append({"note_id": note_id, "ref_id": ref["id"],
                            "source_order": source["source_order"],
                            "raw_start": source["raw_start"], "raw_end": source["raw_end"]})
        note_for_ref[ref["id"]] = note_id
        parents.append({"note_id": note_id, "ref_id": ref["id"]})
    claim_footnotes = []
    seen_claim_notes: set[tuple[str, str]] = set()
    for citation in citations:
        claim_id = citation.get("claim_id")
        note_id = note_for_ref.get(citation.get("ref_id"))
        if not claim_id or note_id is None or (claim_id, note_id) in seen_claim_notes:
            continue
        seen_claim_notes.add((claim_id, note_id))
        claim_footnotes.append({"claim_id": claim_id, "note_id": note_id})
    return notes, sources, claim_footnotes, parents


def _coverage_references(references: list[dict], footnote_sources: list[dict],
                         footnote_parents: list[dict]) -> list[dict]:
    """Keep Parse coverage at the printed-note level after a source projection."""
    parent_ids = {row["ref_id"] for row in footnote_parents}
    child_ids = {row["ref_id"] for row in footnote_sources} - parent_ids
    return [ref for ref in references if ref["id"] not in child_ids]
