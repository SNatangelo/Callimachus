#!/usr/bin/env python3
# core/fetch/handlers/pdf_parsing.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PDF text extraction, parser-variant retries and parser identity aggregation."""

from __future__ import annotations

from core.fetch.handlers.contracts import FetchPipelineDeps, _candidate_context
from core.infra import perf as _perf


def _extract_pdf_text(
    deps: FetchPipelineDeps,
    tmp_path: str,
    pdf_bytes: bytes,
    *,
    ref_id: str | None = None,
):
    with open(tmp_path, "wb") as f:
        f.write(pdf_bytes)
    with _perf.span("fetch_pdf_extract", ref_id):
        text, method = deps.pdf_extract(tmp_path)
    flags = (
        list(deps.pdf_structure_flags(text) or [])
        if callable(deps.pdf_structure_flags)
        else []
    )
    # Preserve the established extraction seam for callers that supply their
    # own extractor, while upgrading native PDF extraction when its first
    # readable result is structurally suspicious.
    if flags and deps.pdf_extract_native and callable(deps.pdf_extract_with_quality):
        with _perf.span("fetch_pdf_extract", ref_id):
            return deps.pdf_extract_with_quality(tmp_path)
    return text, method, flags


def _retry_pdf_parser_variants(
    *, deps: FetchPipelineDeps, ref: dict, run_dir: str, resolve_result: dict,
    tmp_path: str, initial_text: str, initial_method: str, method: str,
    final_url: str, candidate: dict, redirect_chain: list | None = None,
    identity_extract_prefix: str | None = None,
) -> tuple[dict | None, list[dict]]:
    """Try alternate native parsers after the preferred parser cannot decide identity."""
    if not callable(deps.pdf_extract_variants):
        return None, []
    try:
        with _perf.span("fetch_pdf_extract", ref.get("id")):
            variants = deps.pdf_extract_variants(tmp_path) or []
    except Exception as exc:
        return None, [{"method": "variants", "error": f"{type(exc).__name__}: {exc}"}]
    trace = []
    for variant in variants:
        parser = variant.get("method") or "unknown"
        text = variant.get("text") or ""
        row = {
            "method": parser,
            "quality_ok": bool(variant.get("quality_ok")),
            "quality_metrics": variant.get("quality_metrics") or {},
            "structure_flags": variant.get("structure_flags") or [],
            "error": variant.get("error"),
        }
        if (parser == initial_method and text == initial_text) or not row["quality_ok"]:
            trace.append(row)
            continue
        stored = deps.try_store_fulltext(
            run_dir, ref, resolve_result, text,
            method=method, source_ref=final_url, extract_method=parser,
            content_version=candidate.get("content_version"),
            candidate_context=_candidate_context(candidate),
            identity_extract_text=(
                f"{identity_extract_prefix}\n\n{text}"
                if identity_extract_prefix else None
            ),
            identity_extract_method=(
                f"cran_description+{parser}"
                if identity_extract_prefix else parser
            ),
            extraction_flags=row["structure_flags"],
            redirect_chain=redirect_chain,
            original_source_path=tmp_path,
            original_file_format="pdf",
        )
        row["identity_decision"] = (stored.get("identity_probe") or {}).get("decision")
        row["identity_status"] = stored.get("status")
        trace.append(row)
        if stored.get("status") == "stored":
            stored["parser_variants"] = trace
            stored["parser_disagreement"] = True
            return stored, trace
        if (stored.get("identity_probe") or {}).get("reason_code") == "identifier_conflict":
            break
    return None, trace


def _aggregate_parser_identity(initial: dict, variants: list[dict]) -> dict:
    """A parser-local rejection is definitive only when no usable parser is unsure."""
    statuses = [str(initial.get("status") or "")]
    statuses.extend(
        str(row.get("identity_status") or "")
        for row in variants
        if row.get("quality_ok")
    )
    if "identity_inconclusive" not in statuses:
        return initial
    if initial.get("status") == "identity_inconclusive":
        return initial
    aggregated = dict(initial)
    aggregated.update({
        "status": "identity_inconclusive",
        "reason": "PDF parser results did not agree on a definitive identity rejection",
        "reason_code": "parser_identity_inconclusive",
        "parser_disagreement": True,
    })
    return aggregated
