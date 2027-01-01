#!/usr/bin/env python3
# core/fetch/handlers/auto_ocr.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Automatic OCR and OCR-based identity retry for scanned PDFs."""

from __future__ import annotations

import os as _os
from importlib import import_module

from core.fetch.handlers.contracts import FetchPipelineDeps, _failure
from core.infra import perf as _perf
from core.resolve import sources as _sources


def _auto_ocr_enabled(environ: dict | None = None) -> bool:
    """Check if automatic OCR of scanned PDFs is enabled (env-var gated).

    CITATION_VERIFIER_OCR_AUTO=1 (default) means low-text PDFs are auto-OCR'd
    without creating a manual task. Set to 0 to restore the opt-in-only behaviour.
    """
    env = environ or _os.environ
    val = (env.get("CITATION_VERIFIER_OCR_AUTO") or "1").strip()
    return val.lower() in ("1", "true", "yes", "on")


AUTO_OCR_MAX_PAGES = 50


ENV_AUTO_OCR_MAX_PAGES = "CITATION_VERIFIER_OCR_AUTO_MAX_PAGES"


def _auto_ocr_page_limit(environ: dict | None = None) -> int:
    env = environ or _os.environ
    try:
        return max(1, int((env.get(ENV_AUTO_OCR_MAX_PAGES) or AUTO_OCR_MAX_PAGES)))
    except (TypeError, ValueError):
        return AUTO_OCR_MAX_PAGES


def _automatic_ocr_limit_reason(ocr_module, pdf_path: str) -> str | None:
    """Protect automatic fallback from unexpectedly OCR'ing whole books.

    This limit applies only to unattended fallback. Explicit/manual OCR remains
    unrestricted, and the environment variable can raise the ceiling for a run.
    """
    pages = ocr_module.pdf_page_count(pdf_path)
    limit = _auto_ocr_page_limit()
    if pages is not None and pages > limit:
        return (
            f"auto-OCR skipped: PDF has {pages} pages, exceeding the automatic "
            f"limit of {limit}; use manual OCR or raise {ENV_AUTO_OCR_MAX_PAGES}"
        )
    return None


def _ocr_backends_available() -> bool:
    """Check whether any OCR backends are installed on this system.

    Independent of ``CITATION_VERIFIER_OCR_AUTO`` — that env-var controls
    *automatic* OCR, not whether OCR is possible at all.  When backends are
    present but auto is disabled, the PDF is ``ocr_needed`` (tools exist);
    when no backend is installed at all it is ``ocr_backend_unavailable``
    (retryable degradation, not an accusation).
    """
    try:
        from core.fetch.extraction import ocr as _ocr
    except ImportError:
        try:
            from extraction import ocr as _ocr
        except ImportError:
            return False
    return bool(_ocr.available_backends())


def _maybe_auto_ocr(
    *,
    deps: FetchPipelineDeps,
    ref: dict,
    run_dir: str,
    resolve_result: dict,
    pdf_path: str,
    method: str,
    final_url: str,
    failures: list[dict],
    candidate_context: dict | None = None,
) -> dict | None:
    """Try automatic OCR on a scanned PDF and store the result as fulltext.

    Returns the stored dict on success, or None if OCR is unavailable, disabled,
    failed, or the result didn't pass the identity check.
    """
    if not _auto_ocr_enabled():
        return None

    try:
        from core.fetch.extraction import ocr as _ocr
    except ImportError:
        try:
            from extraction import ocr as _ocr
        except ImportError:
            return None

    limit_reason = _automatic_ocr_limit_reason(_ocr, pdf_path)
    if limit_reason:
        failures.append(_failure(method, final_url, limit_reason, page_count=_ocr.pdf_page_count(pdf_path)))
        return None

    if not _ocr.available_backends():
        failures.append(
            _failure(
                method,
                final_url,
                "auto-OCR skipped: no OCR backends available",
            )
        )
        return None

    ocr_lang = (_os.environ.get("CITATION_VERIFIER_OCR_LANG") or "eng").strip()
    try:
        with _perf.span("fetch_ocr", ref.get("id")):
            ocr_text, ocr_backend = _ocr.ocr_pdf(pdf_path, lang=ocr_lang)
    except Exception as exc:
        failures.append(
            _failure(
                method,
                final_url,
                f"auto-OCR failed: {exc}",
            )
        )
        return None

    if not deps.text_ok(ocr_text):
        failures.append(
            _failure(
                method,
                final_url,
                f"auto-OCR output below quality threshold (len={len(ocr_text)})",
                chars=len(ocr_text),
            )
        )
        return None

    content_version = f"ocr:{ocr_backend}:{int(import_module('core.fetch.queue').time.time())}"
    stored = deps.try_store_fulltext(
        run_dir,
        ref,
        resolve_result,
        ocr_text,
        method=f"{method}+ocr",
        source_ref=final_url,
        extract_method=f"pdf+ocr/{ocr_backend}",
        content_version=content_version,
        candidate_context=candidate_context,
        identity_extract_method=f"pdf+ocr/{ocr_backend}",
        original_source_path=pdf_path,
        original_file_format="pdf",
    )
    if stored.get("status") == "stored":
        return stored
    # OCR produced usable text but the store rejected it (typically an identity
    # mismatch). Record it so the audit shows OCR ran and was rejected on store,
    # rather than the PDF silently ending up parked as "likely a scan without OCR".
    reason = stored.get("reason") or stored.get("reason_code") or stored.get("status") or "unknown"
    failures.append(
        _failure(
            method,
            final_url,
            f"auto-OCR text rejected on store: {reason}",
        )
    )
    return None


def _maybe_retry_identity_with_ocr(
    *,
    deps: "FetchPipelineDeps",
    ref: dict,
    run_dir: str,
    resolve_result: dict,
    pdf_path: str,
    method: str,
    final_url: str,
    failures: list[dict],
    original_text: str,
    extract_method: str | None,
    content_version: str | None,
    candidate_context: dict | None = None,
    redirect_chain: list | None = None,
) -> dict | None:
    """Use a bounded OCR front-matter probe to retry a PDF identity mismatch.

    Some historical PDFs extract as high-entropy garbage with plain text tools while
    still being the correct cited paper.  OCR only the first three pages, extending
    through page six when inconclusive.  If that confirms identity, store the complete
    original extraction; probe text is never materialized as the source full text.
    """
    if extract_method and str(extract_method).startswith("pdf+ocr/"):
        return None
    try:
        from core.fetch.extraction import ocr as _ocr
    except ImportError:
        try:
            from extraction import ocr as _ocr
        except ImportError:
            return None

    if not _ocr.available_backends():
        failures.append(
            _failure(
                method,
                final_url,
                "auto-OCR skipped after identity mismatch: no OCR backends available",
            )
        )
        return None

    ocr_lang = (_os.environ.get("CITATION_VERIFIER_OCR_LANG") or "eng").strip()
    try:
        with _perf.span("fetch_ocr", ref.get("id")):
            ocr_text, ocr_backend = _ocr.ocr_pdf(
                pdf_path, lang=ocr_lang, pages=range(1, 4)
            )
        probe_range = "1_3"
        sig, score = _sources.corroborate(ref, ocr_text, resolve_result)
        identity_probe = _sources.document_identity_probe(
            ref, ocr_text, resolve_result, candidate_context
        )
        confirmed = (
            (sig in ("doi", "pmid") or score >= _sources.CORROBORATE_THRESHOLD)
            and identity_probe.get("decision") == "confirmed"
        )
        if not confirmed:
            with _perf.span("fetch_ocr", ref.get("id")):
                extra_text, extra_backend = _ocr.ocr_pdf(
                    pdf_path, lang=ocr_lang, pages=range(4, 7)
                )
            ocr_text = f"{ocr_text}\n\n{extra_text}"
            ocr_backend = extra_backend or ocr_backend
            probe_range = "1_6"
            sig, score = _sources.corroborate(ref, ocr_text, resolve_result)
            identity_probe = _sources.document_identity_probe(
                ref, ocr_text, resolve_result, candidate_context
            )
            confirmed = (
                (sig in ("doi", "pmid") or score >= _sources.CORROBORATE_THRESHOLD)
                and identity_probe.get("decision") == "confirmed"
            )
    except Exception as exc:
        failures.append(
            _failure(
                method,
                final_url,
                f"partial identity OCR failed: {exc}",
            )
        )
        return None

    if not confirmed:
        failures.append(
            _failure(
                method,
                final_url,
                "partial identity OCR did not corroborate the cited work",
                chars=len(ocr_text),
                corroborate_signal=sig,
                corroborate_score=score,
                identity_decision=identity_probe.get("decision"),
            )
        )
        return None

    stored = deps.try_store_fulltext(
        run_dir,
        ref,
        resolve_result,
        original_text,
        method=method,
        source_ref=final_url,
        extract_method=extract_method,
        identity_extract_text=ocr_text,
        content_version=content_version,
        candidate_context=candidate_context,
        identity_extract_method=f"ocr_identity_pages_{probe_range}/{ocr_backend}",
        redirect_chain=redirect_chain,
        original_source_path=pdf_path,
        original_file_format="pdf",
    )
    if stored.get("status") == "stored":
        return stored

    failures.append(
        _failure(
            method,
            final_url,
            stored.get("reason") or "partial identity OCR still failed identity verification",
            extract_method=extract_method,
            identity_extract_method=f"ocr_identity_pages_{probe_range}/{ocr_backend}",
            corroborate_signal=stored.get("corroborate_signal"),
            corroborate_score=stored.get("corroborate_score"),
        )
    )
    return None
