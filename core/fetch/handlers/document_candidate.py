#!/usr/bin/env python3
# core/fetch/handlers/document_candidate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Generic document candidate handling for the fetch queue."""

from __future__ import annotations

from core.fetch.handlers.auto_ocr import (
    _maybe_auto_ocr,
    _maybe_retry_identity_with_ocr,
    _ocr_backends_available,
)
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


def _handle_document_candidate(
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
) -> dict:
    method = candidate["method"]
    url = candidate["url"]
    if not fetched:
        failures.append(_failure(method, url, "request failed"))
        return {"return": None, "attempt": {"outcome": "request_failed", "reason": "request failed"}}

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
    redirect_chain = fetched.get("redirect_chain")
    if _is_access_denied_status(status):
        html_text = deps.decode_textual_body(fetched.get("body") or b"", content_type)
        if html_text is not None:
            challenged = deps.is_challenge_html(html_text) or bool(
                callable(deps.is_challenge_url) and deps.is_challenge_url(final_url)
            )
            paywalled = deps.is_paywalled_html(html_text)
            if challenged or paywalled:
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
                    original_source_bytes=fetched.get("body") or b"",
                    status=status,
                    content_version=candidate.get("content_version"),
                    candidate_context=_candidate_context(candidate),
                    fallback_stage=candidate.get("fallback_stage"),
                    redirect_chain=redirect_chain,
                )
                attempt_reason = landing.get("abstract_reason") or (landing.get("metadata_shell") or {}).get("reason")
                if attempt_reason is None and landing["trace_outcome"] == "challenge_blocked":
                    attempt_reason = "publisher challenge page blocked automated retrieval"
                attempt = {
                    "outcome": landing["trace_outcome"],
                    "reason": attempt_reason,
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
    body = fetched.get("body") or b""
    is_pdf_response = "pdf" in content_type.lower() or deps.looks_pdf_url(final_url)
    # A direct URL ending in .pdf can legitimately redirect to an HTML landing
    # page. Keep that established HTML path, but never send XML/error text to a
    # PDF parser merely because the URL looked like a PDF.
    if is_pdf_response and (
        "pdf" in content_type.lower() or not deps.body_looks_html(body, content_type)
    ):
        rejected = _reject_pdf_response(
            failures=failures, method=method, final_url=final_url,
            status=status, content_type=content_type, body=body,
        )
        if rejected is not None:
            return rejected
        text, extract_method, extraction_flags = _extract_pdf_text(
            deps,
            tmp_path,
            body,
            ref_id=ref.get("id"),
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
                identity_extract_method=extract_method,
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
            # Auto-OCR: try to recover a scanned PDF before giving up.  This runs
            # even when the identity probe above pointed at a different work: that
            # probe read text the quality gate had already rejected, so OCR of the
            # whole document is the stronger evidence and may overturn it.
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
            return {
                "return": None,
                "attempt": {
                    "outcome": "quality_below_threshold",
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
            identity_extract_method=extract_method,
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
        if ocr_stored is not None:
            ocr_stored["failures"] = failures
            return {
                "return": ocr_stored,
                "attempt": {
                    "outcome": "stored",
                    "reason": "fulltext stored after partial OCR confirmed document identity",
                    "extract_method": ocr_stored.get("extract_method", extract_method),
                    "identity_extract_method": ocr_stored.get("identity_extract_method"),
                    "corroborate_signal": ocr_stored.get("corroborate_signal"),
                    "corroborate_score": ocr_stored.get("corroborate_score"),
                },
            }
        if _suspicious_text_identity_fail(text, stored):
            body_bytes = fetched.get("body") or b"" if fetched else b""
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
                src_bytes=body_bytes,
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

    html_text = deps.decode_textual_body(fetched.get("body") or b"", content_type)
    if html_text is None:
        challenged = bool(
            callable(deps.is_challenge_url) and deps.is_challenge_url(final_url)
        )
        if challenged:
            if deps.remember_challenge_host is not None:
                deps.remember_challenge_host(
                    final_url,
                    profile="document",
                    strategy=candidate.get("strategy") or method or "auto",
                )
            reason = "publisher challenge page blocked automated retrieval"
            failures.append(
                _failure(
                    method,
                    final_url,
                    reason,
                    status=fetched.get("status"),
                    content_type=content_type or None,
                )
            )
            return {
                "return": None,
                "attempt": {"outcome": "challenge_blocked", "reason": reason},
            }
        failures.append(
            _failure(
                method,
                final_url,
                "unexpected non-text response",
                status=fetched.get("status"),
                content_type=content_type or None,
            )
        )
        return {
            "return": None,
            "attempt": {"outcome": "unexpected_non_text", "reason": "unexpected non-text response"},
        }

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
        original_source_bytes=fetched.get("body") or b"",
        status=fetched.get("status"),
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
