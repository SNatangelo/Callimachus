#!/usr/bin/env python3
# core/infra/db/parse/storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Parse facts storage and its narrowly scoped value validation."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any

from ..models import JsonDict
from .entry_keys import validate_claim_keys, validate_reference_keys
from .manuscript_extraction import replace_manuscript_extraction
from ..value_contracts import (
    _clean_text,
    _nullable_nonnegative_int,
    _nullable_positive_int,
    _sanitize_json_value,
    _validate_identifier,
)

def _bibliographic_parse_json(ref: JsonDict) -> str | None:
    """Validate field assignments and raw spans before making them Parse facts."""
    record = ref.get("bibliographic_parse")
    if record is None:
        return None
    from core.parse.reference_readers import validate_parse

    if not validate_parse(record, _clean_text(ref.get("raw_entry")) or ""):
        raise ValueError("bibliographic Parse evidence is invalid")
    for name in ("title", "year", "doi", "url"):
        field = record["fields"].get(name)
        if field is not None and field["value"] != ref.get(name):
            raise ValueError(f"bibliographic Parse {name} disagrees with its projection")
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def _source_type_evidence_json(value: Any) -> str | None:
    """The classifier's ordered evidence labels, as Resolve reads them back."""
    if value is None:
        return None
    if type(value) is not list or any(
        not isinstance(item, str) or not item or "\x00" in item for item in value
    ):
        raise ValueError("reference source_type_evidence must be a list of labels")
    return json.dumps(value, ensure_ascii=False)

def _normalize_cited_coordinate_value(value: str) -> str:
    return " ".join(
        value.replace("‐", "-").replace("‑", "-").replace("‒", "-")
        .replace("–", "-").replace("—", "-").replace("−", "-").split()
    )

def _claim_structural_provenance_json(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("claim structural_provenance must be an object or null")
    _validate_claim_structural_provenance(value, ValueError)
    sanitized = _sanitize_json_value(value)
    _validate_claim_structural_provenance(sanitized, ValueError)
    try:
        return json.dumps(
            sanitized,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("claim structural_provenance must be canonical JSON") from exc

def _read_claim_structural_provenance(value: Any) -> JsonDict | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise RuntimeError("claim structural_provenance storage is invalid")
    try:
        decoded = json.loads(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("claim structural_provenance JSON is invalid") from exc
    if not isinstance(decoded, dict):
        raise RuntimeError("claim structural_provenance must decode to an object")
    _validate_claim_structural_provenance(decoded, RuntimeError)
    try:
        canonical = json.dumps(
            decoded, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
    except (TypeError, ValueError) as exc:
        raise RuntimeError("claim structural_provenance JSON is invalid") from exc
    if value != canonical:
        raise RuntimeError("claim structural_provenance JSON is not canonical")
    return decoded

def _validate_claim_structural_provenance(
    value: dict[str, Any], error_type: type[Exception],
) -> None:
    boundary_kinds = value.get("boundary_kinds")
    if "boundary_kinds" in value and (
        not isinstance(boundary_kinds, list)
        or not all(isinstance(kind, str) for kind in boundary_kinds)
    ):
        raise error_type(
            "claim structural_provenance boundary_kinds must be a list of strings"
        )

def replace_cited_coordinates(
    repo, ref_id: str, raw_entry: str, coordinates: object,
) -> None:
    """Store closed-vocabulary Parse coordinate facts and their raw spans."""
    if not isinstance(coordinates, list):
        raise ValueError("cited coordinates must be a list")
    allowed = {
        "container", "repository", "volume", "issue", "article_page_range",
        "chapter_page_range", "elocator", "article_number", "article_locator",
    }
    seen: set[str] = set()
    for coordinate in coordinates:
        if not isinstance(coordinate, dict):
            raise ValueError("cited coordinate is invalid")
        required = {"kind", "raw_value", "normalized_value", "rule_id", "extractor_version", "spans"}
        if set(coordinate) != required:
            raise ValueError("cited coordinate has invalid fields")
        kind = coordinate["kind"]
        if not isinstance(kind, str) or kind not in allowed or kind in seen:
            raise ValueError("cited coordinate kind is invalid")
        seen.add(kind)
        values = [coordinate["raw_value"], coordinate["normalized_value"], coordinate["rule_id"]]
        if not all(isinstance(value, str) and value and "\x00" not in value for value in values):
            raise ValueError("cited coordinate value is invalid")
        if coordinate["normalized_value"] != _normalize_cited_coordinate_value(
            coordinate["raw_value"]
        ):
            raise ValueError("cited coordinate normalized value is invalid")
        if coordinate["extractor_version"] != "cited-coordinates/v2":
            raise ValueError("cited coordinate extractor version is invalid")
        spans = coordinate["spans"]
        if not isinstance(spans, list) or not spans:
            raise ValueError("cited coordinate spans are invalid")
        last_end = 0
        raw_parts: list[str] = []
        for span in spans:
            if not isinstance(span, dict) or set(span) != {"raw_start", "raw_end"}:
                raise ValueError("cited coordinate span is invalid")
            start, end = span["raw_start"], span["raw_end"]
            if type(start) is not int or type(end) is not int or start < last_end or end <= start or end > len(raw_entry):
                raise ValueError("cited coordinate span is invalid")
            last_end = end
            raw_parts.append(raw_entry[start:end])
        if "".join(raw_parts) != coordinate["raw_value"]:
            raise ValueError("cited coordinate raw value does not match spans")
        cursor = repo._conn.execute(
            """
                INSERT INTO cited_bibliographic_coordinates(
                  ref_id,coordinate_kind,raw_value,normalized_value,rule_id,extractor_version
                ) VALUES(?,?,?,?,?,?)
                """,
            (ref_id, kind, coordinate["raw_value"], coordinate["normalized_value"],
             coordinate["rule_id"], coordinate["extractor_version"]),
        )
        coordinate_id = int(cursor.lastrowid)
        for order, span in enumerate(spans):
            repo._conn.execute(
                """INSERT INTO cited_bibliographic_coordinate_spans(
                      coordinate_id,span_order,raw_start,raw_end
                    ) VALUES(?,?,?,?)""",
                (coordinate_id, order, span["raw_start"], span["raw_end"]),
            )
def replace_parse_payload(
    repo,
    *,
    claims: list[JsonDict],
    references: list[JsonDict],
    citations: list[JsonDict],
    manuscript_text: str | None = None,
    manuscript_identity: JsonDict | None = None,
    manuscript_extraction: JsonDict | None = None,
    table_only_citations: list[JsonDict] | None = None,
    coverage: JsonDict | None = None,
    parse_extract: JsonDict | None = None,
    footnote_notes: list[JsonDict] | None = None,
    footnote_note_sources: list[JsonDict] | None = None,
    claim_footnotes: list[JsonDict] | None = None,
    footnote_note_parents: list[JsonDict] | None = None,
    ambiguities: list[JsonDict] | None = None,
    orphan_diagnostics: list[JsonDict] | None = None,
    now_factory,
    advance_phase: bool = True,
) -> None:
    """Store the Parse payload; ``advance_phase=False`` leaves the phase to
    the driver, which advances it only once the whole Parse phase returned."""
    now = now_factory()
    with repo._conn:
        repo._reject_parse_mutation_after_frozen_fetch()
        for table in (
            "manual_footnote_source_overrides",
            "manual_reference_identity_overrides",
            "manual_parse_review_applications",
            "manual_citation_attribution_overrides",
            "unresolved_citation_candidates",
            "unresolved_citations",
            "task_answers",
            "tasks",
            "unreadable_sources",
            "source_text_materialization_intents",
            "source_texts",
            "fetch_attempts",
            "resolve_results",
            "reference_identity",
            "claim_footnotes",
            "citations",
            "parse_link_silent_citation_markers",
            "claim_marker_members",
            "claims",
            "manuscript_identity_identifiers",
            "manuscript_identity",
            "manuscript_extraction",
            "manuscript_text",
            "parse_table_citation_markers",
            "footnote_note_sources",
            "footnote_note_parents",
            "footnote_notes",
            "operational_references",
            "reference_entries",
        ):
            repo._conn.execute(f"DELETE FROM {table}")

        if manuscript_text is not None:
            if (
                not isinstance(manuscript_text, str)
                or not manuscript_text.strip()
                or "\x00" in manuscript_text
            ):
                raise ValueError("manuscript text must be nonempty NUL-free text")
            encoded_manuscript = manuscript_text.encode("utf-8")
            repo._conn.execute(
                "INSERT INTO manuscript_text VALUES(1,?,?,?)",
                (
                    manuscript_text,
                    hashlib.sha256(encoded_manuscript).hexdigest(),
                    len(manuscript_text),
                ),
            )

        if manuscript_identity is not None:
            repo._replace_manuscript_identity(manuscript_identity)
        replace_manuscript_extraction(repo._conn, manuscript_extraction, parse_extract)

        for idx, claim in enumerate(claims, start=1):
            validate_claim_keys(claim)
            claim_id = _validate_identifier(
                "claim_id",
                str(claim.get("claim_id") or claim.get("id") or f"claim-{idx}"),
            )
            repo._conn.execute(
                """
                    INSERT INTO claims(
                      claim_id, sentence, context_window, marker_raw, claim_scope,
                      parser_sentence_index, marker_group_index, marker_group_count,
                      marker_start, marker_end, marker_display,
                      structural_provenance_json, claim_order
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                (
                    claim_id,
                    _clean_text(claim["sentence"]) or "",
                    _clean_text(claim.get("context_window")),
                    _clean_text(claim.get("marker_raw")),
                    _clean_text(claim.get("claim_scope")),
                    _nullable_nonnegative_int(claim.get("parser_sentence_index"), "parser_sentence_index"),
                    _nullable_nonnegative_int(claim.get("marker_group_index"), "marker_group_index"),
                    _nullable_positive_int(claim.get("marker_group_count"), "marker_group_count"),
                    _nullable_nonnegative_int(claim.get("marker_start"), "marker_start"),
                    _nullable_positive_int(claim.get("marker_end"), "marker_end"),
                    _clean_text(claim.get("marker_display")),
                    _claim_structural_provenance_json(claim.get("structural_provenance")),
                    int(claim.get("claim_order") or idx),
                ),
            )
            marker_numbers = claim.get("marker_numbers")
            if isinstance(marker_numbers, list):
                for member_order, marker_number in enumerate(marker_numbers):
                    if type(marker_number) is not int:
                        raise ValueError(
                            "claim marker_numbers must contain only integers"
                        )
                    repo._conn.execute(
                        """
                            INSERT INTO claim_marker_members(claim_id, member_order, marker_number)
                            VALUES(?, ?, ?)
                            """,
                        (claim_id, member_order, marker_number),
                    )

        ref_numbers: dict[str, int] = {}
        used_ref_numbers: set[int] = set()
        for idx, ref in enumerate(references, start=1):
            validate_reference_keys(ref)
            ref_id = _validate_identifier(
                "ref_id",
                str(ref.get("ref_id") or ref.get("id") or f"ref-{idx}"),
            )
            ref_number = int(ref.get("ref_number") or idx)
            while ref_number in used_ref_numbers:
                ref_number += 1  # deduplicate; should not happen with well-formed input
            used_ref_numbers.add(ref_number)
            ref_numbers[ref_id] = ref_number
            repo._conn.execute(
                "INSERT INTO operational_references("
                "ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,created_at"
                ") VALUES(?,?,?,?,?,?,?)",
                (ref_id, ref_number, "raw_parse", ref_id, None, None, now),
            )
            repo._conn.execute(
                """
                    INSERT INTO reference_entries(
                      ref_id, ref_number, raw_entry, title, doi, pmid, isbn, url, year,
                      ay_surname, ay_year, ay_suffix,
                      source_type, source_kind, indexability, source_type_confidence,
                      source_type_evidence_json, bibliographic_parse_json
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                (
                    ref_id,
                    ref_number,
                    _clean_text(ref.get("raw_entry")) or "",
                    _clean_text(ref.get("title")),
                    _clean_text(ref.get("doi")),
                    _clean_text(ref.get("pmid")),
                    _clean_text(ref.get("isbn")),
                    _clean_text(ref.get("url")),
                    ref.get("year"),
                    _clean_text(ref.get("ay_surname")),
                    ref.get("ay_year"),
                    _clean_text(ref.get("ay_suffix")),
                    _clean_text(ref.get("source_type")),
                    _clean_text(ref.get("source_kind")),
                    _clean_text(ref.get("indexability")),
                    _clean_text(ref.get("source_type_confidence")),
                    _source_type_evidence_json(ref.get("source_type_evidence")),
                    _bibliographic_parse_json(ref),
                ),
            )
            repo._replace_cited_coordinates(
                ref_id, _clean_text(ref.get("raw_entry")) or "",
                ref.get("cited_coordinates") or [],
            )

        unresolved = []
        link_silent_citations = []
        seen_edges: set[tuple[str, str]] = set()
        for citation in citations:
            raw_ref_id = citation.get("ref_id")
            if raw_ref_id is None:
                unresolved.append(dict(citation))
                continue
            # A marker can resolve to a reference without belonging to a claim
            # sentence.  A link-silent marker is a typed coverage fact rather than
            # a (claim, ref) edge to verify; unknown claimless shapes remain
            # excluded because they carry no declared provenance.
            raw_claim_id = citation.get("claim_id")
            if raw_claim_id is None:
                if citation.get("provenance") == "link_silent_resolved":
                    link_silent_citations.append(citation)
                continue
            ref_id = _validate_identifier("ref_id", str(raw_ref_id))
            claim_id = _validate_identifier("claim_id", str(raw_claim_id))
            # One claim can carry two markers to the same source ("…[5]…[5]…");
            # that is a single edge, and citations(claim_id, ref_id) is UNIQUE.
            if (claim_id, ref_id) in seen_edges:
                continue
            seen_edges.add((claim_id, ref_id))
            repo._conn.execute(
                """
                    INSERT INTO citations(claim_id, ref_id, ref_number)
                    VALUES(?, ?, ?)
                    """,
                (
                    claim_id,
                    ref_id,
                    int(citation.get("ref_number") or ref_numbers[ref_id]),
                ),
            )
        # Legacy adapters can supply details only in a separate diagnostic.
        # Attach them only when the association is unique in both directions.
        by_marker = defaultdict(list)
        for pos, citation in enumerate(unresolved):
            by_marker[citation.get("claim_id"), citation.get("marker_raw")].append(pos)
        details = defaultdict(list)
        for diagnostic in [*(ambiguities or []), *(orphan_diagnostics or [])]:
            key = diagnostic.get("claim_id"), diagnostic.get("marker_raw")
            positions = [
                pos for pos in by_marker[key]
                if all(unresolved[pos].get(field) is None or diagnostic.get(field) is None
                       or unresolved[pos][field] == diagnostic[field] for field in ("surname", "year"))
            ]
            if len(positions) == 1:
                details[positions[0]].append(diagnostic)
            elif not positions:
                unresolved.append({"_diagnostic_only": True, **diagnostic})
        for pos, citation in enumerate(unresolved):
            matches = details.get(pos, ())
            diagnostic = matches[0] if len(matches) == 1 else {}
            candidate_ids = citation.get("candidate_ref_ids") or diagnostic.get("candidate_ref_ids") or []
            if not candidate_ids and (citation.get("candidates") is not None or diagnostic.get("candidates") is not None):
                items = citation.get("candidates") if citation.get("candidates") is not None else diagnostic["candidates"]
                if not isinstance(items, list):
                    raise ValueError("unresolved citation diagnostic candidates are invalid")
                candidate_ids = []
                for item in items:
                    if not isinstance(item, dict) or set(item) != {"ref_number", "raw_entry"} or type(item["ref_number"]) is not int or not isinstance(item["raw_entry"], str):
                        raise ValueError("unresolved citation diagnostic candidate is invalid")
                    matches = [ref_id for ref_id, number in ref_numbers.items() if number == item["ref_number"] and repo._conn.execute("SELECT raw_entry FROM reference_entries WHERE ref_id=?", (ref_id,)).fetchone()[0][:160] == item["raw_entry"]]
                    if len(matches) != 1:
                        raise ValueError("unresolved citation diagnostic candidate is unavailable or ambiguous")
                    candidate_ids.append(matches[0])
            if not isinstance(candidate_ids, list) or not all(isinstance(x, str) and x in ref_numbers for x in candidate_ids):
                raise ValueError("unresolved citation candidates are invalid")
            kind = "ambiguity" if candidate_ids else "orphan"
            claim_id = citation.get("claim_id")
            if claim_id is not None:
                claim_id = _validate_identifier("claim_id", str(claim_id))
            raw = _sanitize_json_value(citation)
            occurrence_id = hashlib.sha256(json.dumps({"claim_id": claim_id, "marker_raw": citation.get("marker_raw"), "citation": raw, "position": pos}, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
            raw_present = not bool(citation.get("_diagnostic_only"))
            repo._conn.execute("INSERT INTO unresolved_citations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                occurrence_id, pos, claim_id, _clean_text(citation.get("marker_raw")) or "?", kind,
                _nullable_nonnegative_int(citation.get("ref_number"), "unresolved ref_number"),
                _clean_text(citation.get("surname") or diagnostic.get("surname")), citation.get("year") or diagnostic.get("year"),
                _clean_text(citation.get("canonical") or diagnostic.get("canonical")),
                json.dumps(_sanitize_json_value(citation.get("provenance") or diagnostic.get("provenance") or {}), sort_keys=True, separators=(",", ":")),
                int(raw_present),
                json.dumps(raw, sort_keys=True, separators=(",", ":")),
            ))
            for order, ref_id in enumerate(candidate_ids):
                repo._conn.execute("INSERT INTO unresolved_citation_candidates VALUES(?,?,?)", (occurrence_id, order, ref_id))

        repo._replace_footnote_provenance(
            [] if footnote_notes is None else footnote_notes,
            [] if footnote_note_sources is None else footnote_note_sources,
            [] if claim_footnotes is None else claim_footnotes,
            [] if footnote_note_parents is None else footnote_note_parents,
        )

        repo._replace_parse_link_silent_citations(link_silent_citations)
        repo._replace_parse_table_citations(table_only_citations or [])
        repo._replace_parse_coverage_inputs(coverage or {}, parse_extract or {})
        if coverage is not None and repo.parse_coverage() != coverage:
            raise ValueError("parse coverage is not a coherent projection")

        if advance_phase:
            repo._conn.execute(
                "UPDATE run SET updated_at = ?, phase = ?",
                (now, "resolve"),
            )
        else:
            repo._conn.execute("UPDATE run SET updated_at = ?", (now,))
