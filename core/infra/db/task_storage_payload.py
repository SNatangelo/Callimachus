# core/infra/db/task_storage_payload.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed task payload normalization, persistence and projection."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from importlib import import_module
from typing import Any, Mapping

from core.shared.claim_evidence_contract import CONTRACT_ID

from core.infra.db.task_storage_identity import (
    _FETCH_REFERENCE_FIELDS,
    _operational_reference,
    _read_source_text,
    _source_asset,
    _source_identity_attestation_sha,
    _source_identity_attestation_snapshot,
    manual_review_correction_binding,
    manual_review_reference_text,
)
from core.infra.db.task_storage_values import (
    JsonDict,
    _dense,
    _exact,
    _last_error,
    _mapping,
    _nonempty_text,
    _nonnegative_int,
    _nullable_text,
    _row_value,
    _sanitize,
    _sha256,
    _validate_parent,
    _validate_status,
)
from core.verify.claim_evidence.evidence.context import (
    ContextError,
    build_effective_context,
    context_from_snapshot,
)


_TASK_TABLES = (
    "task_fetch_details",
    "task_browser_challenge_details",
    "task_web_research_details",
    "task_claim_evidence_details",
    "task_manual_parse_review_details",
    "task_source_identity_attestation_details",
)
_RESEARCH_REFERENCE_FIELDS = (
    "ref_number", "raw_entry", "title", "doi", "pmid", "url", "isbn",
    "year", "source_type",
)


def normalize_task_payload(
    conn: sqlite3.Connection,
    run_dir: str,
    row: Mapping[str, Any],
    payload: JsonDict,
    *,
    effective_reference: Mapping[str, Any] | None = None,
) -> JsonDict:
    """Validate one task projection and return its closed relational facts."""
    raw = _mapping(payload, "task payload")
    if raw.get("kind") != "claim_evidence":
        from .coordinate_identity_proof_storage import (
            sanitize_coordinate_identity_proof_boundary,
        )

        raw = sanitize_coordinate_identity_proof_boundary(raw, _sanitize)
    kind = raw.get("kind")
    if kind not in {"fetch", "browser_challenge", "web_research", "claim_evidence", "manual_parse_review", "source_identity_attestation"}:
        raise ValueError("task kind is unsupported by the current typed schema")
    _validate_parent(row, kind)
    error = _last_error(raw)
    _validate_status(row, raw, error)

    common = {"kind", "status", "answer"} | ({"last_error"} if "last_error" in raw else set())
    out: JsonDict = {"kind": kind, "last_error": error}
    if kind == "source_identity_attestation":
        expected = common | {
            "ref_id", "ref_number", "reference", "source_text_id",
            "source_text_sha256", "source_tier", "source_identity",
            "resolve_identity", "target_sha256", "instructions",
        }
        if set(raw) != expected:
            raise ValueError("source identity attestation has an unsupported shape")
        snapshot = _source_identity_attestation_snapshot(
            conn, row["ref_id"], raw["source_text_id"],
            effective_reference=effective_reference,
        )
        if (
            any(raw.get(key) != value for key, value in snapshot.items())
            or raw["target_sha256"] != _source_identity_attestation_sha(snapshot)
        ):
            raise ValueError("source identity attestation snapshot is stale")
        out.update(
            snapshot,
            target_sha256=raw["target_sha256"],
            instructions=_nonempty_text(
                raw["instructions"], "attestation instructions",
            ),
        )
        return out
    if kind == "manual_parse_review":
        expected = common | {"review_kind", "target_sha256", "instructions"}
        review_kind = raw.get("review_kind")
        attribution = review_kind in {"citation_reference_review", "reference_claim_review"}
        if attribution:
            expected |= {"candidates"}
        if set(raw) != expected or review_kind not in {"footnote_source_review", "reference_identity_review", "citation_reference_review", "reference_claim_review"}:
            raise ValueError("manual Parse review has an unsupported shape")
        if review_kind == "footnote_source_review":
            if row["ref_id"] is not None or row["claim_id"] is not None or _row_value(row, "scope") is not None:
                raise ValueError("footnote review parent is invalid")
            if not isinstance(_row_value(row, "note_id"), str) or row["ref_id"] is not None:
                raise ValueError("footnote review target does not match task row")
            target = conn.execute("SELECT raw_note FROM footnote_notes WHERE note_id=?", (row["note_id"],)).fetchone()
        elif review_kind == "reference_identity_review":
            if _row_value(row, "note_id") is not None or row["claim_id"] is not None or _row_value(row, "scope") is not None:
                raise ValueError("identity review parent is invalid")
            if not isinstance(row["ref_id"], str) or _row_value(row, "note_id") is not None:
                raise ValueError("identity review target does not match task row")
            target = conn.execute("SELECT raw_entry FROM reference_entries WHERE ref_id=?", (row["ref_id"],)).fetchone()
        elif review_kind == "citation_reference_review":
            if row["ref_id"] is not None or _row_value(row, "note_id") is not None or not row["claim_id"] or not _row_value(row, "scope"):
                raise ValueError("citation review parent is invalid")
            occurrence_id = _row_value(row, "scope")
            target = conn.execute("SELECT raw_citation_json FROM unresolved_citations WHERE occurrence_id=?", (occurrence_id,)).fetchone()
        else:
            if not row["ref_id"] or _row_value(row, "note_id") is not None or row["claim_id"] is not None or _row_value(row, "scope") is not None:
                raise ValueError("inverse citation review parent is invalid")
            source_text = manual_review_reference_text(conn, row["ref_id"])
            target = None if source_text is None else (source_text,)
        material = target[0] if target is not None else ""
        normalized_candidates = []
        if attribution:
            candidates = raw.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                raise ValueError("citation attribution candidates are required")
            allowed_origins = (
                {"parser", "orphan_match", "source_correction"}
                if review_kind == "citation_reference_review"
                else {"orphan_match_inverse"}
            )
            for item in candidates:
                if (
                    not isinstance(item, dict)
                    or set(item) != {"id", "origin", "score"}
                    or not isinstance(item["id"], str)
                    or not isinstance(item["origin"], str)
                    or type(item["score"]) not in {int, float}
                ):
                    raise ValueError("citation attribution candidate is invalid")
                if item["origin"] not in allowed_origins or not (0.0 <= float(item["score"]) <= 1.0):
                    raise ValueError("citation attribution candidate provenance is invalid")
                table = ("operational_references" if item["origin"] == "source_correction"
                         else "reference_entries") if review_kind == "citation_reference_review" else "claims"
                column = "claim_id" if table == "claims" else "ref_id"
                if conn.execute(f"SELECT 1 FROM {table} WHERE {column}=?", (item["id"],)).fetchone() is None:
                    raise ValueError("citation attribution candidate is dangling")
                normalized_candidates.append(
                    {"id": item["id"], "origin": item["origin"], "score": float(item["score"])}
                )
            if len({x["id"] for x in normalized_candidates}) != len(normalized_candidates):
                raise ValueError("citation attribution candidate is duplicated")
            canonical = normalized_candidates
            if review_kind == "citation_reference_review":
                occurrence = conn.execute("SELECT claim_id FROM unresolved_citations WHERE occurrence_id=?", (_row_value(row, "scope"),)).fetchone()
                if occurrence is None or occurrence["claim_id"] != row["claim_id"]:
                    raise ValueError("citation review claim binding is invalid")
                claim = conn.execute("SELECT claim_id,sentence,context_window,marker_raw FROM claims WHERE claim_id=?", (row["claim_id"],)).fetchone()
                if claim is None:
                    raise ValueError("citation review claim is dangling")
                material += json.dumps(dict(claim), sort_keys=True, separators=(",", ":"))
            else:
                claim_rows = [
                    dict(conn.execute(
                        "SELECT claim_id,sentence,context_window,marker_raw FROM claims WHERE claim_id=?",
                        (x["id"],),
                    ).fetchone())
                    for x in canonical
                ]
                material += json.dumps(claim_rows, sort_keys=True, separators=(",", ":"))
            material += json.dumps(canonical, sort_keys=True, separators=(",", ":"))
            material += manual_review_correction_binding(conn, canonical)
        if target is None or raw["target_sha256"] != hashlib.sha256(material.encode("utf-8")).hexdigest():
            raise ValueError("manual Parse review target hash does not match current Parse fact")
        out.update(review_kind=review_kind, target_sha256=_sha256(raw["target_sha256"], "target_sha256"), instructions=_nonempty_text(raw["instructions"], "manual Parse review instructions"))
        if attribution:
            out["candidates"] = normalized_candidates
        return out
    if kind == "fetch":
        expected = common | {"ref_id", "ref_number", "reference", "source_identity", "instructions"}
        if set(raw) != expected:
            raise ValueError("Fetch task has an unsupported shape")
        ref_id = row["ref_id"]
        reference = _operational_reference(conn, ref_id, _FETCH_REFERENCE_FIELDS)
        if raw["ref_id"] != ref_id or raw["ref_number"] != reference["ref_number"]:
            raise ValueError("Fetch task reference identity does not match its row")
        if raw["reference"] != reference:
            raise ValueError("Fetch task reference snapshot does not match typed Parse facts")
        identity = _mapping(raw["source_identity"], "Fetch source_identity")
        base_identity_fields = {
            "reference_status_tag", "fabrication_risk", "tag_reason",
            "matched_title", "metadata_match",
        }
        optional_alias_fields = {
            "matched_title_aliases", "identifiers",
            "resolve_result_identifier_rows",
        }
        present_alias_fields = set(identity) & optional_alias_fields
        if (
            not base_identity_fields.issubset(identity)
            or not set(identity).issubset(base_identity_fields | optional_alias_fields)
            or present_alias_fields not in (
                set(), optional_alias_fields,
            )
        ):
            raise ValueError("Fetch source_identity has an unsupported shape")
        for field in ("reference_status_tag", "fabrication_risk", "tag_reason", "matched_title"):
            _nullable_text(identity[field], f"Fetch source_identity.{field}")
        derived = import_module("core.infra.db.task_storage")._source_identity(conn, ref_id)
        if identity != derived:
            raise ValueError("Fetch task source identity does not match typed Resolve facts")
        out.update(instructions=_nonempty_text(raw["instructions"], "Fetch instructions"), tag_reason=identity["tag_reason"])
        return out

    if kind == "browser_challenge":
        expected = common | {"domain", "references", "candidate_urls", "instructions"}
        if set(raw) != expected:
            raise ValueError("browser challenge task has an unsupported shape")
        references = raw["references"]
        candidates = raw["candidate_urls"]
        if not isinstance(references, list) or not references:
            raise ValueError("browser challenge references must be non-empty")
        if not isinstance(candidates, list):
            raise ValueError("browser challenge candidate_urls must be a list")
        normalized_refs = []
        seen_refs: set[str] = set()
        for item in references:
            record = _exact(
                item,
                {"ref_id", "ref_number", "raw_entry", "doi", "url", "candidate_urls"},
                "browser challenge reference",
            )
            ref_id = _nonempty_text(record["ref_id"], "browser reference ref_id")
            if ref_id in seen_refs:
                raise ValueError("browser challenge reference is duplicated")
            seen_refs.add(ref_id)
            reference = _operational_reference(conn, ref_id, ("ref_number", "raw_entry", "doi", "url"))
            if any(record[field] != reference[field] for field in reference):
                raise ValueError("browser challenge reference does not match typed Parse facts")
            urls = record["candidate_urls"]
            if not isinstance(urls, list):
                raise ValueError("browser reference candidate_urls must be a list")
            clean_urls = [_nonempty_text(url, "browser reference URL") for url in urls]
            if len(set(clean_urls)) != len(clean_urls):
                raise ValueError("browser reference candidate URL is duplicated")
            normalized_refs.append({"ref_id": ref_id, "candidate_urls": clean_urls})
        clean_candidates = [_nonempty_text(url, "browser candidate URL") for url in candidates]
        if len(set(clean_candidates)) != len(clean_candidates):
            raise ValueError("browser challenge candidate URL is duplicated")
        out.update(
            domain=_nonempty_text(raw["domain"], "browser challenge domain"),
            instructions=_nonempty_text(raw["instructions"], "browser instructions"),
            references=normalized_refs,
            candidate_urls=clean_candidates,
        )
        return out

    if kind == "web_research":
        expected = common | {
            "attempts", "ref_id", "ref_number", "reference", "claims",
            "instructions",
        }
        if set(raw) != expected:
            raise ValueError("Web Research task has an unsupported shape")
        ref_id = row["ref_id"]
        reference = _operational_reference(conn, ref_id, _RESEARCH_REFERENCE_FIELDS)
        if raw["ref_id"] != ref_id or raw["ref_number"] != reference["ref_number"]:
            raise ValueError("Web Research task reference identity does not match its row")
        if raw["reference"] != reference:
            raise ValueError("Web Research task reference does not match typed Parse facts")
        claims = raw["claims"]
        if not isinstance(claims, list) or not claims:
            raise ValueError("Web Research claims must be non-empty")
        out.update(
            attempts=_nonnegative_int(raw["attempts"], "Web Research attempts"),
            instructions=_nonempty_text(raw["instructions"], "Web Research instructions"),
            claims=[
                {
                    "claim_id": _nonempty_text(item["claim_id"], "Web Research claim id"),
                    "sentence": _nonempty_text(item["sentence"], "Web Research claim sentence"),
                }
                for item in claims
            ],
        )
        return out

    expected = common | {
        "semantic_contract", "claim_id", "ref_id", "scope",
        "claim_evidence_payload", "effective_context",
    }
    expected |= {"source_text_id", "source_text_sha256"}
    if set(raw) not in (expected, expected | {"input_generation"}):
        raise ValueError("ClaimEvidence task has an unsupported shape")
    generation = raw.get("input_generation", "")
    if generation:
        _sha256(generation, "ClaimEvidence input_generation")
    elif generation != "":
        raise ValueError("ClaimEvidence input_generation is invalid")
    if raw["semantic_contract"] != CONTRACT_ID:
        raise ValueError("ClaimEvidence semantic contract is unsupported")
    if any(raw[name] != row[name] for name in ("claim_id", "ref_id", "scope")):
        raise ValueError("ClaimEvidence task identity does not match its row")
    claim = conn.execute(
        "SELECT sentence,context_window,marker_raw FROM claims WHERE claim_id = ?",
        (row["claim_id"],),
    ).fetchone()
    if claim is None:
        raise ValueError("ClaimEvidence claim is unavailable")
    source, source_text = _source_asset(conn, run_dir, row, raw)
    context_snapshot = _mapping(raw["effective_context"], "ClaimEvidence effective_context")
    try:
        context = context_from_snapshot(context_snapshot, source_text)
    except (ContextError, ValueError) as exc:
        raise ValueError("ClaimEvidence effective context is invalid") from exc
    expected_payload = {
        "claim": claim["sentence"],
        "claim_context": claim["context_window"],
        "citation_marker": claim["marker_raw"],
    }
    if raw["claim_evidence_payload"] != expected_payload:
        raise ValueError("ClaimEvidence claim/context payload is inconsistent")
    out.update(
        semantic_contract=raw["semantic_contract"],
        input_generation=generation,
        source_text_id=source["source_text_id"],
        source_text_sha256=source["sha256"],
        context_mode=context.mode,
        context_budget=context.budget,
        source_hash=_sha256(context.source_hash, "ClaimEvidence source_hash"),
        context_hash=_sha256(context.context_hash, "ClaimEvidence context_hash"),
        retrieval_algorithm=context.retrieval_algorithm,
        retrieval_config=dict(context.retrieval_config),
        ranges=[
            {"span_id": item.span_id, "raw_start": item.raw_start, "raw_end": item.raw_end}
            for item in context.ranges
        ],
    )
    return out


def replace_task_payload(conn: sqlite3.Connection, task_id: str, normalized: JsonDict) -> None:
    """Replace the one subtype row for ``task_id`` after validation."""
    for table in _TASK_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE task_id = ?", (task_id,))
    kind = normalized["kind"]
    error = normalized["last_error"]
    conn.execute(
        """
        UPDATE tasks
        SET task_kind = ?, last_error_stage = ?, last_error_type = ?,
            last_error_message = ?, last_error_traceback = ?
        WHERE task_id = ?
        """,
        (
            kind,
            None if error is None else error["stage"],
            None if error is None else error["type"],
            None if error is None else error["message"],
            None if error is None else error["traceback"],
            task_id,
        ),
    )
    if kind == "fetch":
        conn.execute(
            "INSERT INTO task_fetch_details(task_id,instructions) VALUES(?,?)",
            (task_id, normalized["instructions"]),
        )
    elif kind == "browser_challenge":
        refs = normalized["references"]
        urls = normalized["candidate_urls"]
        conn.execute(
            """
            INSERT INTO task_browser_challenge_details(
              task_id,domain,instructions,reference_count,candidate_url_count
            ) VALUES(?,?,?,?,?)
            """,
            (task_id, normalized["domain"], normalized["instructions"], len(refs), len(urls)),
        )
        for ref_order, reference in enumerate(refs):
            ref_urls = reference["candidate_urls"]
            conn.execute(
                """
                INSERT INTO task_browser_challenge_references(
                  task_id,reference_order,ref_id,candidate_url_count
                ) VALUES(?,?,?,?)
                """,
                (task_id, ref_order, reference["ref_id"], len(ref_urls)),
            )
            for url_order, url in enumerate(ref_urls):
                conn.execute(
                    """
                    INSERT INTO task_browser_challenge_reference_urls(
                      task_id,reference_order,url_order,url
                    ) VALUES(?,?,?,?)
                    """,
                    (task_id, ref_order, url_order, url),
                )
        for order, url in enumerate(urls):
            conn.execute(
                "INSERT INTO task_browser_challenge_candidate_urls(task_id,url_order,url) VALUES(?,?,?)",
                (task_id, order, url),
            )
    elif kind == "web_research":
        claims = normalized["claims"]
        conn.execute(
            """
            INSERT INTO task_web_research_details(
              task_id,attempts,instructions,claim_sentence_count
            ) VALUES(?,?,?,?)
            """,
            (task_id, normalized["attempts"], normalized["instructions"], len(claims)),
        )
        for order, claim in enumerate(claims):
            conn.execute(
                "INSERT INTO task_web_research_claim_sentences(task_id,sentence_order,sentence,claim_id) VALUES(?,?,?,?)",
                (task_id, order, claim["sentence"], claim["claim_id"]),
            )
    elif kind == "claim_evidence":
        ranges = normalized["ranges"]
        conn.execute(
            """
            INSERT INTO task_claim_evidence_details(
              task_id,semantic_contract,input_generation,source_text_id,source_text_sha256,
              context_mode,context_budget,source_hash,context_hash,
              retrieval_algorithm,retrieval_config,range_count
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                task_id, normalized["semantic_contract"], normalized["input_generation"], normalized["source_text_id"],
                normalized["source_text_sha256"], normalized["context_mode"],
                normalized["context_budget"], normalized["source_hash"],
                normalized["context_hash"], normalized["retrieval_algorithm"],
                json.dumps(normalized["retrieval_config"], sort_keys=True, separators=(",", ":")),
                len(ranges),
            ),
        )
        for order, item in enumerate(ranges):
            conn.execute(
                """
                INSERT INTO task_claim_evidence_ranges(
                  task_id,range_order,span_id,raw_start,raw_end
                ) VALUES(?,?,?,?,?)
                """,
                (task_id, order, item["span_id"], item["raw_start"], item["raw_end"]),
            )
    elif kind == "source_identity_attestation":
        conn.execute(
            """
            INSERT INTO task_source_identity_attestation_details(
              task_id,source_text_id,source_text_sha256,target_sha256,instructions
            ) VALUES(?,?,?,?,?)
            """,
            (
                task_id,
                normalized["source_text_id"],
                normalized["source_text_sha256"],
                normalized["target_sha256"],
                normalized["instructions"],
            ),
        )
    else:
        conn.execute("INSERT INTO task_manual_parse_review_details(task_id,review_kind,target_sha256,instructions) VALUES(?,?,?,?)", (task_id, normalized["review_kind"], normalized["target_sha256"], normalized["instructions"]))
        for order, candidate in enumerate(normalized.get("candidates", [])):
            conn.execute("INSERT INTO task_manual_parse_review_candidates VALUES(?,?,?,?,?,?)", (task_id, order, candidate["id"] if normalized["review_kind"] == "citation_reference_review" else None, candidate["id"] if normalized["review_kind"] == "reference_claim_review" else None, candidate["origin"], candidate["score"]))


def read_task_payload(
    conn: sqlite3.Connection,
    run_dir: str,
    row: Mapping[str, Any],
    *,
    effective_reference: Mapping[str, Any] | None = None,
) -> JsonDict:
    """Reconstruct the external task protocol from typed authoritative facts."""
    kind = row["task_kind"]
    try:
        _validate_parent(row, kind)
    except (KeyError, ValueError) as exc:
        raise RuntimeError("typed task parent identity is inconsistent") from exc
    hits = {
        table: conn.execute(f"SELECT * FROM {table} WHERE task_id = ?", (row["task_id"],)).fetchone()
        for table in _TASK_TABLES
    }
    expected_table = {
        "fetch": "task_fetch_details",
        "browser_challenge": "task_browser_challenge_details",
        "web_research": "task_web_research_details",
        "claim_evidence": "task_claim_evidence_details",
        "manual_parse_review": "task_manual_parse_review_details",
        "source_identity_attestation": "task_source_identity_attestation_details",
    }.get(kind)
    if expected_table is None or hits[expected_table] is None or sum(item is not None for item in hits.values()) != 1:
        raise RuntimeError("typed task subtype is missing or ambiguous")
    status = "done" if row["status"] == "applied" else "pending"
    payload: JsonDict = {"kind": kind, "status": status}
    error_values = [row[name] for name in (
        "last_error_stage", "last_error_type", "last_error_message", "last_error_traceback",
    )]
    if any(value is not None for value in error_values):
        if any(value is None for value in error_values) or row["status"] != "pending":
            raise RuntimeError("typed task last_error is inconsistent")
        payload["last_error"] = dict(zip(("stage", "type", "message", "traceback"), error_values))

    if kind == "fetch":
        ref_id = row["ref_id"]
        reference = _operational_reference(conn, ref_id, _FETCH_REFERENCE_FIELDS)
        payload.update(
            ref_id=ref_id,
            ref_number=reference["ref_number"],
            reference=reference,
            source_identity=import_module("core.infra.db.task_storage")._source_identity(conn, ref_id),
            instructions=hits[expected_table]["instructions"],
            answer=None,
        )
        return payload

    if kind == "manual_parse_review":
        detail = hits[expected_table]
        payload.update(
            review_kind=detail["review_kind"], target_sha256=detail["target_sha256"],
            instructions=detail["instructions"], answer=None,
        )
        candidates = list(conn.execute("SELECT candidate_order,candidate_ref_id,candidate_claim_id,candidate_origin,candidate_score FROM task_manual_parse_review_candidates WHERE task_id=? ORDER BY candidate_order", (row["task_id"],)))
        if candidates:
            _dense(candidates, "candidate_order", len(candidates), "manual Parse review candidates")
            payload["candidates"] = [{"id": x["candidate_ref_id"] or x["candidate_claim_id"], "origin": x["candidate_origin"], "score": x["candidate_score"]} for x in candidates]
        if detail["review_kind"] in {"citation_reference_review", "reference_claim_review"}:
            try:
                normalize_task_payload(conn, run_dir, row, payload)
            except (KeyError, TypeError, ValueError, sqlite3.Error) as exc:
                raise RuntimeError("typed manual citation review is inconsistent") from exc
        return payload

    if kind == "source_identity_attestation":
        detail = hits[expected_table]
        try:
            snapshot = _source_identity_attestation_snapshot(
                conn, row["ref_id"], detail["source_text_id"],
                effective_reference=effective_reference,
            )
            if (
                detail["source_text_sha256"] != snapshot["source_text_sha256"]
                or detail["target_sha256"]
                != _source_identity_attestation_sha(snapshot)
            ):
                raise ValueError("attestation detail is stale")
            payload.update(
                snapshot,
                target_sha256=detail["target_sha256"],
                instructions=detail["instructions"],
                answer=None,
            )
            normalize_task_payload(
                conn, run_dir, row, payload,
                effective_reference=effective_reference,
            )
        except (KeyError, TypeError, ValueError, sqlite3.Error) as exc:
            raise RuntimeError("typed source identity attestation is inconsistent") from exc
        return payload

    if kind == "browser_challenge":
        detail = hits[expected_table]
        ref_rows = list(conn.execute(
            """
            SELECT * FROM task_browser_challenge_references
            WHERE task_id=? ORDER BY reference_order
            """,
            (row["task_id"],),
        ))
        _dense(ref_rows, "reference_order", int(detail["reference_count"]), "typed browser references")
        references = []
        for ref_row in ref_rows:
            url_rows = list(conn.execute(
                """
                SELECT * FROM task_browser_challenge_reference_urls
                WHERE task_id=? AND reference_order=? ORDER BY url_order
                """,
                (row["task_id"], ref_row["reference_order"]),
            ))
            _dense(url_rows, "url_order", int(ref_row["candidate_url_count"]), "typed browser reference URLs")
            reference = _operational_reference(conn, ref_row["ref_id"], ("ref_number", "raw_entry", "doi", "url"))
            references.append({"ref_id": ref_row["ref_id"], **reference, "candidate_urls": [item["url"] for item in url_rows]})
        url_rows = list(conn.execute(
            "SELECT * FROM task_browser_challenge_candidate_urls WHERE task_id=? ORDER BY url_order",
            (row["task_id"],),
        ))
        _dense(url_rows, "url_order", int(detail["candidate_url_count"]), "typed browser candidate URLs")
        payload.update(
            domain=detail["domain"], references=references,
            candidate_urls=[item["url"] for item in url_rows],
            instructions=detail["instructions"], answer=None,
        )
        return payload

    if kind == "web_research":
        detail = hits[expected_table]
        sentences = list(conn.execute(
            "SELECT * FROM task_web_research_claim_sentences WHERE task_id=? ORDER BY sentence_order",
            (row["task_id"],),
        ))
        _dense(sentences, "sentence_order", int(detail["claim_sentence_count"]), "typed research sentences")
        reference = _operational_reference(conn, row["ref_id"], _RESEARCH_REFERENCE_FIELDS)
        payload.update(
            attempts=int(detail["attempts"]), ref_id=row["ref_id"],
            ref_number=reference["ref_number"], reference=reference,
            claims=[
                {"claim_id": item["claim_id"], "sentence": item["sentence"]} for item in sentences
            ],
            instructions=detail["instructions"], answer=None,
        )
        return payload

    detail = hits[expected_table]
    ranges = list(conn.execute(
        "SELECT * FROM task_claim_evidence_ranges WHERE task_id=? ORDER BY range_order",
        (row["task_id"],),
    ))
    _dense(ranges, "range_order", int(detail["range_count"]), "typed ClaimEvidence ranges")
    source_text = _read_source_text(
        conn, run_dir, detail["source_text_id"], detail["source_text_sha256"], row["ref_id"],
    )
    try:
        retrieval_config = json.loads(detail["retrieval_config"])
    except (TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("typed ClaimEvidence retrieval config is invalid") from exc
    if not isinstance(retrieval_config, dict):
        raise RuntimeError("typed ClaimEvidence retrieval config is invalid")
    if detail["context_mode"] == "full_text":
        if retrieval_config:
            raise RuntimeError("typed full-text ClaimEvidence retrieval config is invalid")
        context = build_effective_context(
            source_text, mode="full_text", budget=int(detail["context_budget"]),
        )
    else:
        context = build_effective_context(
            source_text,
            mode="extractive_rag",
            budget=int(detail["context_budget"]),
            retrieved_ranges=[(int(item["raw_start"]), int(item["raw_end"])) for item in ranges],
            retrieval_algorithm=detail["retrieval_algorithm"],
            retrieval_config=retrieval_config,
        )
    if (
        context.source_hash != detail["source_hash"]
        or context.context_hash != detail["context_hash"]
        or [item.span_id for item in context.ranges] != [item["span_id"] for item in ranges]
    ):
        raise RuntimeError("typed ClaimEvidence context is internally inconsistent")
    claim = conn.execute(
        "SELECT sentence,context_window,marker_raw FROM claims WHERE claim_id=?",
        (row["claim_id"],),
    ).fetchone()
    if claim is None:
        raise RuntimeError("typed ClaimEvidence claim is unavailable")
    payload.update(
        semantic_contract=detail["semantic_contract"], claim_id=row["claim_id"],
        ref_id=row["ref_id"], scope=row["scope"],
        claim_evidence_payload={
            "claim": claim["sentence"],
            "claim_context": claim["context_window"],
            "citation_marker": claim["marker_raw"],
        },
        effective_context=context.snapshot(), source_text_id=detail["source_text_id"],
        source_text_sha256=detail["source_text_sha256"], answer=None,
    )
    if detail["input_generation"]:
        payload["input_generation"] = detail["input_generation"]
    return payload
