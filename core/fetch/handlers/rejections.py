#!/usr/bin/env python3
# core/fetch/handlers/rejections.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic rejection and low-quality text checks for fetched candidates."""

from __future__ import annotations

import re
import urllib.parse

from core.fetch.handlers.auto_ocr import _ocr_backends_available
from core.fetch.handlers.contracts import _failure


def _looks_meaningful_low_text(text: str) -> bool:
    if not text:
        return False
    alpha = sum(c.isalpha() for c in text)
    if len(text) < 180 or alpha / max(len(text), 1) < 0.45:
        return False
    return len(re.findall(r"[A-Za-zÀ-ÿ]{3,}", text)) >= 20


def _title_after_reference_marker(ref: dict, resolve_result: dict, text: str) -> bool:
    expected_title = (resolve_result or {}).get("matched_title") or ref.get("title") or ""
    if not expected_title:
        return False
    title_words = re.findall(r"[A-Za-zÀ-ÿ0-9]+", expected_title.lower())
    if len(title_words) < 3:
        return False
    phrase = " ".join(title_words)
    full = " ".join(re.findall(r"[A-Za-zÀ-ÿ0-9]+", text.lower()))
    title_pos = full.find(phrase)
    if title_pos < 0:
        return False
    refs_pos = full.find("references")
    bib_pos = full.find("bibliography")
    cutoff = min([p for p in (refs_pos, bib_pos) if p >= 0], default=-1)
    return cutoff >= 0 and title_pos > cutoff


def _low_quality_wrong_document(stored: dict | None, text: str) -> bool:
    if not isinstance(stored, dict) or stored.get("status") != "identity_mismatch":
        return False
    probe = stored.get("identity_probe") or {}
    if not probe or probe.get("ok") is True:
        return False
    if not _looks_meaningful_low_text(text):
        return False
    title_position = probe.get("title_position")
    if title_position is not None:
        low = text.lower()
        refs_pos = low.find("references")
        bib_pos = low.find("bibliography")
        cutoff = min([p for p in (refs_pos, bib_pos) if p >= 0], default=-1)
        if cutoff >= 0 and title_position > cutoff:
            return True
    return title_position is not None or probe.get("author_ok") is False


def _low_quality_verdict_earned() -> bool:
    """Whether ``_low_quality_wrong_document`` may close a PDF as the wrong work.

    That check reads identity off text the quality gate already rejected.  With no
    OCR backend installed, a scan of the *cited* paper and a scan of a *different*
    paper produce the same unreadable output, so ``wrong_document`` is an accusation
    the pipeline has not earned: the honest outcome is the retryable
    ``ocr_backend_unavailable`` degradation the caller falls through to.

    With OCR present the verdict stands — but only *after* ``_maybe_auto_ocr`` has
    run and failed to recover the document.  Callers must defer this verdict until
    then: full-document OCR is stronger evidence than a probe of the rejected text
    layer, and three scans in the corpus (LeCun 1989, Ruderman & Bialek 1994,
    Hochreiter 2001) OCR to an exact title match while their raw text layer does not
    corroborate at all.
    """
    return _ocr_backends_available()


def _suspicious_text_identity_fail(text: str, stored: dict | None) -> bool:
    """Check if text that passed ``_quality()`` but failed identity corroboration
    looks like garbled / corrupt PDF output rather than a genuine document.

    When True, the pipeline should park the PDF as ``unreadable_pdf`` (route to
    the OCR queue) instead of closing with a definitive ``identity_mismatch``.

    A definitive ``identity_mismatch`` means "the text is real English prose, but
    it belongs to a *different* document than the one we expected."  Reporting
    that for garbled PDF output is misleading — the extracted bytes are not
    prose at all, even though they happened to pass the coarse quality gate.
    """
    if not text or not isinstance(stored, dict):
        return False
    if stored.get("status") != "identity_mismatch":
        return False

    # Strong corroboration signal (e.g. DOI match that still failed identity
    # at a deeper probe level) means the text IS real — just wrong document.
    sig = str(stored.get("corroborate_signal") or "")
    score = stored.get("corroborate_score")
    if sig and sig not in ("text", "none", "") and score is not None and score > 0:
        return False

    # ── garbled-text hallmarks ──────────────────────────────────────────
    words = re.findall(r"[A-Za-zÀ-ÿ]{3,}", text)
    words_lower = [w.lower() for w in words]

    # Very high unique-to-total ratio: garbled text has few repeated tokens.
    if len(words_lower) >= 20:
        unique_ratio = len(set(words_lower)) / len(words_lower)
        if unique_ratio > 0.92:
            return True

    # Unusually long average word length signals encoding corruption.
    if words:
        avg_len = sum(len(w) for w in words) / len(words)
        if avg_len > 10:
            return True

    # Lines with excessive non-alpha content suggest interleaved binary.
    lines = text.splitlines()
    if len(lines) > 5:
        garbage_lines = 0
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            alpha_ratio = sum(c.isalpha() for c in stripped) / max(len(stripped), 1)
            if alpha_ratio < 0.4 and len(stripped) > 20:
                garbage_lines += 1
        if garbage_lines > len(lines) * 0.3:
            return True

    return False


def _transport_request_failure(method: str, url: str, fetched: dict) -> dict | None:
    """Turn the internal no-response envelope into an audit-safe failure."""
    error = fetched.get("transport_error")
    if not isinstance(error, dict):
        return None
    exception_type = error.get("exception_type")
    if not isinstance(exception_type, str) or not exception_type:
        exception_type = "Exception"
    reason = f"transport request failed ({exception_type})"
    return {
        "failure": _failure(method, url, reason, reason_code="transport_error"),
        "attempt": {
            "outcome": "request_failed",
            "reason": reason,
            "reason_code": "transport_error",
        },
    }


def _provider_auth_unavailable(method: str, url: str, fetched: dict) -> dict | None:
    if fetched.get("provider_auth_unavailable") is not True:
        return None
    # The provider hooks also withhold headers from a URL they cannot read.
    if _is_requestable_url(url):
        code = "provider_auth_unavailable"
        reason = "provider credential unavailable for persisted candidate; request not sent"
    else:
        code = "invalid_url"
        reason = "invalid URL; request not sent"
    # No ``request: none`` here: the candidate comes with a fetched row, and the
    # trace store refuses an unattempted row that carries response facts.
    attempt = {"outcome": code, "reason": reason, "reason_code": code}
    return {"failure": _failure(method, url, reason, reason_code=code), "attempt": attempt}


def _is_requestable_url(url: str) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
        parsed.port  # raises on a port that is not a number
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


def _content_decoding_rejection(
    *,
    method: str,
    final_url: str,
    fetched: dict,
    failures: list[dict],
) -> dict | None:
    """Stop a declared encoding failure before any content parser runs."""
    error = fetched.get("content_decoding_error")
    if not isinstance(error, dict):
        return None
    # The server chooses this token, so its length is bounded.
    encoding = str(error.get("encoding") or "unknown")[:64]
    reason_code = str(error.get("reason_code") or "content_encoding_decode_failed")
    if reason_code not in {
        "content_encoding_decode_failed",
        "content_encoding_unsupported",
    }:
        reason_code = "content_encoding_decode_failed"
    reason = (
        f"response used unsupported Content-Encoding {encoding!r}"
        if reason_code == "content_encoding_unsupported"
        else f"response body could not be decoded from Content-Encoding {encoding!r}"
    )
    failures.append(
        _failure(
            method,
            final_url,
            reason,
            status=fetched.get("status"),
            content_type=fetched.get("content_type") or None,
            reason_code=reason_code,
            content_encoding=encoding,
        )
    )
    return {
        "return": None,
        "attempt": {
            "outcome": "content_decode_failed",
            "reason": reason,
            "reason_code": reason_code,
        },
    }


def _is_access_denied_status(status: int | None) -> bool:
    # 600 and up (999) is no HTTP answer at all: sites use it to turn programs away.
    return status in (401, 403) or (isinstance(status, int) and status >= 600)


_PDF_CONTENT_TYPES = {
    "application/pdf",
    "application/x-pdf",
    "application/acrobat",
    "applications/vnd.pdf",
}


def _pdf_response_rejection(
    status: int | None, content_type: str, body: bytes,
) -> tuple[str, str] | None:
    """Return a persisted rejection for bytes that must not enter PDF tooling."""
    if not isinstance(status, int) or not 200 <= status < 300:
        shown_status = str(status) if status is not None else "unknown"
        return (
            "http_non_success",
            f"PDF response returned HTTP {shown_status}, not a successful 2xx response",
        )
    media_type = content_type.split(";", 1)[0].strip().lower()
    # Some repositories serve PDFs with no type or generic binary. The magic
    # check below still makes those safe while rejecting declared JSON/XML/etc.
    if media_type and media_type not in _PDF_CONTENT_TYPES and media_type not in {
        "application/octet-stream", "binary/octet-stream",
    }:
        return (
            "incompatible_content_type",
            f"PDF response content type {content_type!r} is not compatible with PDF",
        )
    if not (body or b"")[:1024].lstrip().startswith(b"%PDF"):
        return ("missing_pdf_magic", "PDF response body lacks PDF magic")
    return None


def _reject_pdf_response(
    *, failures: list[dict], method: str, final_url: str,
    status: int | None, content_type: str, body: bytes,
) -> dict | None:
    rejection = _pdf_response_rejection(status, content_type, body)
    if rejection is None:
        return None
    outcome, reason = rejection
    failures.append(_failure(
        method, final_url, reason, status=status, content_type=content_type or None,
    ))
    return {"return": None, "attempt": {"outcome": outcome, "reason": reason}}
