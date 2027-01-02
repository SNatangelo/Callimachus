#!/usr/bin/env python3
# core/fetch/handlers/pdf_candidate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PDF candidate handling for the fetch queue."""

from __future__ import annotations

from core.fetch.handlers.auto_ocr import (
    _maybe_auto_ocr,
    _maybe_retry_identity_with_ocr,
    _ocr_backends_available,
)
from core.fetch.extraction.pdf_extent import OCR_RECOVERABLE_ISSUES
from core.fetch.handlers.contracts import FetchPipelineDeps, _candidate_context, _failure
from core.fetch.handlers.pdf_parsing import (
    _aggregate_parser_identity,
    _extract_pdf_text,
    _retry_pdf_parser_variants,
)
from core.fetch.handlers.rejections import (
    _content_decoding_rejection,
    _is_access_denied_status,
    _looks_meaningful_low_text,
    _low_quality_verdict_earned,
    _low_quality_wrong_document,
    _provider_auth_unavailable,
    _reject_pdf_response,
    _suspicious_text_identity_fail,
    _title_after_reference_marker,
    _transport_request_failure,
)
from core.fetch.handlers.textual import _maybe_handle_textual_response


def _handle_pdf_candidate(
    *,
    deps: FetchPipelineDeps,
    ref: dict,
    run_dir: str,
    resolve_result: dict,
    queue: list[dict],
    seen: set[str],
    failures: list[dict],
    candidate: dict,
    fetched: dict | None,
    tmp_path: str,
    identity_extract_prefix: str | None = None,
) -> dict:
    method = candidate["method"]
    url = candidate["url"]
    if not fetched:
        failures.append(_failure(method, url, "download failed"))
        return {"return": None, "attempt": {"outcome": "download_failed", "reason": "download failed"}}

    transport_failure = _transport_request_failure(method, url, fetched)
    if transport_failure is not None:
        failures.append(transport_failure["failure"])
        return {"return": None, "attempt": transport_failure["attempt"]}
    auth_unavailable = _provider_auth_unavailable(method, url, fetched)
    if auth_unavailable is not None:
        failures.append(auth_unavailable["failure"])
        return {"return": None, "attempt": auth_unavailable["attempt"]}

    final_url = fetched.get("url") or url
    status = fetched.get("status")
    content_type = fetched.get("content_type") or ""
    decoding_rejection = _content_decoding_rejection(
        method=method,
        final_url=final_url,
        fetched=fetched,
        failures=failures,
    )
    if decoding_rejection is not None:
        return decoding_rejection
    body = fetched.get("body") or b""
    redirect_chain = fetched.get("redirect_chain")
    html_text = deps.decode_textual_body(body, content_type)
    challenged = html_text is not None and (
        deps.is_challenge_html(html_text)
        or bool(callable(deps.is_challenge_url) and deps.is_challenge_url(final_url))
    )
    paywalled = html_text is not None and deps.is_paywalled_html(html_text)
    if _is_access_denied_status(status) and not (challenged or paywalled):
        failures.append(
            _failure(
                method,
                final_url,
                "access denied",
                status=status,
                content_type=content_type or None,
            )
        )
        return {
            "return": None,
            "attempt": {"outcome": "access_denied", "reason": "access denied"},
        }
    if (not isinstance(status, int) or not 200 <= status < 300) and not (challenged or paywalled):
        rejected = _reject_pdf_response(
            failures=failures, method=method, final_url=final_url,
            status=status, content_type=content_type, body=body,
        )
        if rejected is not None:
            return rejected
    # A PDF-declared response must prove it is a PDF even when the body looks
    # like HTML; publisher error pages are often mislabeled application/pdf.
    if "pdf" in content_type.lower():
        rejected = _reject_pdf_response(
            failures=failures, method=method, final_url=final_url,
            status=status, content_type=content_type, body=body,
        )
        if rejected is not None:
            return rejected
    if html_text and (
        deps.body_looks_html(body, content_type)
        or challenged
        or paywalled
    ):
        landing = _maybe_handle_textual_response(
            deps=deps,
            ref=ref,
            run_dir=run_dir,
            resolve_result=resolve_result,
            queue=queue,
            seen=seen,
            failures=failures,
            method=method,
            strategy=candidate.get("strategy") or method or "auto",
            requested_url=url,
            final_url=final_url,
            html_text=html_text,
            original_source_bytes=body,
            status=status,
            from_pdf_candidate=True,
            content_version=candidate.get("content_version"),
            candidate_context=_candidate_context(candidate),
            fallback_stage=candidate.get("fallback_stage"),
            redirect_chain=redirect_chain,
        )
        attempt_reason = landing.get("abstract_reason") or (landing.get("metadata_shell") or {}).get("reason")
        if attempt_reason is None and landing["trace_outcome"] == "challenge_blocked":
            attempt_reason = "publisher challenge page blocked automated retrieval"
        if attempt_reason is None:
            attempt_reason = (landing.get("last_identity") or {}).get("reason")
        attempt = {
            "outcome": landing["trace_outcome"],
            "reason": attempt_reason,
            "reason_code": (landing.get("last_identity") or {}).get("reason_code"),
            "html_content_kind": landing.get("content_kind"),
            "has_pdf_link": (landing.get("html_profile") or {}).get("has_pdf_link"),
            "shell_reason": (landing.get("html_profile") or {}).get("shell_reason"),
            "shell_markers": (landing.get("html_profile") or {}).get("shell_markers"),
            "page_chars": (landing.get("html_profile") or {}).get("page_chars"),
            "abstract_chars": (landing.get("html_profile") or {}).get("abstract_chars"),
        }
        if landing["result"] is not None:
            return {
                "return": landing["result"], "attempt": attempt,
                "landing_deferred": landing.get("landing_deferred"),
            }
        return {
            "return": None,
            "attempt": attempt,
            "paywalled": landing["paywalled"],
            "abstract_entry": landing["abstract_entry"],
            "abstract_reason": landing["abstract_reason"],
            "abstract_metadata": landing.get("abstract_metadata"),
            "abstract_method": landing.get("abstract_method"),
            "last_identity": landing["last_identity"],
            "metadata_shell": landing.get("metadata_shell"),
            "landing_deferred": landing.get("landing_deferred"),
        }

    rejected = _reject_pdf_response(
        failures=failures, method=method, final_url=final_url,
        status=status, content_type=content_type, body=body,
    )
    if rejected is not None:
        return rejected

    text, extract_method, extraction_flags = _extract_pdf_text(
        deps, tmp_path, body, ref_id=ref.get("id")
    )
    identity_extract_text = (
        f"{identity_extract_prefix}\n\n{text}" if identity_extract_prefix else None
    )
    identity_extract_method = (
        f"cran_description+{extract_method}"
        if identity_extract_prefix else extract_method
    )
    if not deps.text_ok(text):
        if _looks_meaningful_low_text(text) and _title_after_reference_marker(ref, resolve_result, text):
            failures.append(
                _failure(
                    method,
                    final_url,
                    "expected title found only after references marker; downloaded PDF was not the cited work",
                    chars=len(text),
                    extract_method=extract_method,
                )
            )
            return {
                "return": {
                    "status": "wrong_document",
                    "method": extract_method,
                    "reason": "expected title found only after references marker; downloaded PDF was not the cited work",
                    "pdf_url": url,
                    "content_type": content_type,
                    "failures": failures,
                },
                "attempt": {
                    "outcome": "wrong_document",
                    "reason": "expected title found only after references marker; downloaded PDF was not the cited work",
                    "chars": len(text),
                    "extract_method": extract_method,
                },
            }
        low_quality_identity = deps.try_store_fulltext(
            run_dir,
            ref,
            resolve_result,
            text,
            method=method,
            source_ref=final_url,
            extract_method=extract_method,
            content_version=candidate.get("content_version"),
            candidate_context=_candidate_context(candidate),
            identity_extract_text=identity_extract_text,
            identity_extract_method=identity_extract_method,
            extraction_flags=extraction_flags,
            redirect_chain=redirect_chain,
            original_source_path=tmp_path,
            original_file_format="pdf",
        )
        wrong_document_verdict = (
            _low_quality_wrong_document(low_quality_identity, text)
            and _low_quality_verdict_earned()
        )
        failures.append(
            _failure(
                method,
                final_url,
                f"text below quality threshold via {extract_method}",
                chars=len(text),
            )
        )

        # Auto-OCR: try to recover a scanned PDF before giving up.  This runs even
        # when the identity probe above pointed at a different work: that probe read
        # text the quality gate had already rejected, so OCR of the whole document is
        # the stronger evidence and has to be allowed to overturn it.
        ocr_stored = _maybe_auto_ocr(
            deps=deps,
            ref=ref,
            run_dir=run_dir,
            resolve_result=resolve_result,
            pdf_path=tmp_path,
            method=method,
            final_url=final_url,
            failures=failures,
            candidate_context=_candidate_context(candidate),
        )
        if ocr_stored is not None:
            ocr_stored["failures"] = failures
            return {
                "return": ocr_stored,
                "attempt": {
                    "outcome": "stored",
                    "reason": "fulltext stored via auto-OCR of scanned PDF",
                    "extract_method": ocr_stored.get("extract_method", "ocr"),
                    "corroborate_signal": ocr_stored.get("corroborate_signal"),
                    "corroborate_score": ocr_stored.get("corroborate_score"),
                },
            }

        if wrong_document_verdict:
            failures.append(
                _failure(
                    method,
                    final_url,
                    low_quality_identity.get("reason") or "downloaded PDF was not the cited work",
                    chars=len(text),
                    extract_method=extract_method,
                    corroborate_signal=low_quality_identity.get("corroborate_signal"),
                    corroborate_score=low_quality_identity.get("corroborate_score"),
                )
            )
            return {
                "return": {
                    "status": "wrong_document",
                    "method": extract_method,
                    "reason": low_quality_identity.get("reason")
                    or "downloaded PDF was not the cited work",
                    "pdf_url": url,
                    "content_type": content_type,
                    "identity_probe": low_quality_identity.get("identity_probe"),
                    "failures": failures,
                },
                "attempt": {
                    "outcome": "wrong_document",
                    "reason": low_quality_identity.get("reason"),
                    "chars": len(text),
                    "extract_method": extract_method,
                    "corroborate_signal": low_quality_identity.get("corroborate_signal"),
                    "corroborate_score": low_quality_identity.get("corroborate_score"),
                },
            }

        kept = deps.park_unreadable(
            run_dir,
            ref,
            origin=deps.origin_for_method(method, resolve_result),
            supplied_by="tool",
            reason=(
                "unreadable_pdf: extracted text below quality threshold "
                f"(len={len(text)}); likely a scan without OCR"
            ),
            src_bytes=body,
            src_name=final_url,
        )
        ocr_outcome = (
            "ocr_needed" if _ocr_backends_available() else "ocr_backend_unavailable"
        )
        ocr_reason = (
            "unreadable_pdf: likely a scan — OCR backends are available; "
            "the PDF is parked in the OCR queue for processing."
            if ocr_outcome == "ocr_needed"
            else "unreadable_pdf: likely a scan — no OCR backends are installed. "
            "This is a retryable degradation: install OCR tools "
            "(pip install -r requirements-ocr.txt) and rerun."
        )
        return {
            "return": {
                "status": "quality_error",
                "method": extract_method,
                "reason": ocr_reason,
                "kept_pdf": kept,
                "pdf_url": url,
                "content_type": content_type,
                "failures": failures,
            },
            "attempt": {
                "outcome": ocr_outcome,
                "reason": "text below quality threshold",
                "chars": len(text),
                "extract_method": extract_method,
            },
        }

    stored = deps.try_store_fulltext(
        run_dir,
        ref,
        resolve_result,
        text,
        method=method,
        source_ref=final_url,
        extract_method=extract_method,
        content_version=candidate.get("content_version"),
        candidate_context=_candidate_context(candidate),
        identity_extract_text=identity_extract_text,
        identity_extract_method=identity_extract_method,
        extraction_flags=extraction_flags,
        redirect_chain=redirect_chain,
        original_source_path=tmp_path,
        original_file_format="pdf",
    )
    if stored["status"] == "stored":
        if extraction_flags:
            stored["extraction_flags"] = extraction_flags
        stored["failures"] = failures
        return {
            "return": stored,
            "attempt": {
                "outcome": "stored",
                "reason": "fulltext stored",
                "extract_method": extract_method,
                "corroborate_signal": stored.get("corroborate_signal"),
                "corroborate_score": stored.get("corroborate_score"),
            },
        }

    alternate, parser_variants = _retry_pdf_parser_variants(
        deps=deps, ref=ref, run_dir=run_dir, resolve_result=resolve_result,
        tmp_path=tmp_path, initial_text=text, initial_method=extract_method,
        method=method, final_url=final_url, candidate=candidate,
        redirect_chain=redirect_chain,
        identity_extract_prefix=identity_extract_prefix,
    )
    if alternate is not None:
        alternate["failures"] = failures
        return {
            "return": alternate,
            "attempt": {
                "outcome": "stored",
                "reason": "fulltext stored after alternate PDF parser confirmed identity",
                "extract_method": alternate.get("extract_method"),
                "identity_extract_method": alternate.get("identity_extract_method"),
                "parser_variants": parser_variants,
            },
        }

    stored = _aggregate_parser_identity(stored, parser_variants)

    failures.append(
        _failure(
            method,
            final_url,
            stored["reason"],
            corroborate_signal=stored.get("corroborate_signal"),
            corroborate_score=stored.get("corroborate_score"),
        )
    )
    if stored.get("pdf_extent"):
        # A partial or unmeasurable PDF stays so whatever OCR says about its first
        # pages, so the front-matter identity retry is not run.  A scan whose text layer is only
        # its cover (or a page of unmapped glyphs) is what whole-document OCR is for:
        # the OCR text is stored on its own page count, never on the text layer's.
        ocr_stored = (
            _maybe_auto_ocr(
                deps=deps, ref=ref, run_dir=run_dir, resolve_result=resolve_result,
                pdf_path=tmp_path, method=method, final_url=final_url,
                failures=failures, candidate_context=_candidate_context(candidate),
            )
            if stored.get("pdf_extent") in OCR_RECOVERABLE_ISSUES
            else None
        )
        ocr_reason = "fulltext stored via auto-OCR of a PDF whose text layer holds part of it"
    else:
        ocr_stored = _maybe_retry_identity_with_ocr(
            deps=deps,
            ref=ref,
            run_dir=run_dir,
            resolve_result=resolve_result,
            pdf_path=tmp_path,
            method=method,
            final_url=final_url,
            failures=failures,
            original_text=text,
            extract_method=extract_method,
            content_version=candidate.get("content_version"),
            candidate_context=_candidate_context(candidate),
            redirect_chain=redirect_chain,
        )
        ocr_reason = "fulltext stored after partial OCR confirmed document identity"
    if ocr_stored is not None:
        ocr_stored["failures"] = failures
        return {
            "return": ocr_stored,
            "attempt": {
                "outcome": "stored",
                "reason": ocr_reason,
                "extract_method": ocr_stored.get("extract_method", extract_method),
                "identity_extract_method": ocr_stored.get("identity_extract_method"),
                "corroborate_signal": ocr_stored.get("corroborate_signal"),
                "corroborate_score": ocr_stored.get("corroborate_score"),
            },
        }

    if _suspicious_text_identity_fail(text, stored):
        kept = deps.park_unreadable(
            run_dir,
            ref,
            origin=deps.origin_for_method(method, resolve_result),
            supplied_by="tool",
            reason=(
                "unreadable_pdf: extracted text passed the coarse quality gate "
                "but looks garbled after identity corroboration failed; "
                "likely a scan or corrupt encoding — queued for OCR"
            ),
            src_bytes=body,
            src_name=final_url,
        )
        ocr_outcome = (
            "ocr_needed" if _ocr_backends_available() else "ocr_backend_unavailable"
        )
        ocr_reason = (
            "unreadable_pdf: identity corroboration failed on "
            "suspicious extracted text — OCR backends are available; "
            "parked in the OCR queue for processing."
            if ocr_outcome == "ocr_needed"
            else "unreadable_pdf: identity corroboration failed on "
            "suspicious extracted text — no OCR backends are installed. "
            "This is a retryable degradation: install OCR tools "
            "(pip install -r requirements-ocr.txt) and rerun."
        )
        return {
            "return": {
                "status": "quality_error",
                "method": extract_method,
                "reason": ocr_reason,
                "kept_pdf": kept,
                "pdf_url": url,
                "content_type": content_type,
                "failures": failures,
            },
            "attempt": {
                "outcome": ocr_outcome,
                "reason": "text passed quality gate but looks garbled after identity fail",
                "chars": len(text),
                "extract_method": extract_method,
                "corroborate_signal": stored.get("corroborate_signal"),
                "corroborate_score": stored.get("corroborate_score"),
            },
        }
    return {
        "return": None,
        "attempt": {
            "outcome": stored.get("status") or "identity_inconclusive",
            "reason": stored.get("reason"),
            "extract_method": extract_method,
            "corroborate_signal": stored.get("corroborate_signal"),
            "corroborate_score": stored.get("corroborate_score"),
            "parser_variants": parser_variants,
        },
        "last_identity": stored,
    }
