#!/usr/bin/env python3
# core/fetch/extraction/pdf.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
pdf.py - PDF text extraction with two-column layout detection.

PyMuPDF and pdfminer.six provide bounding boxes for layout-aware reading order.
The ordinary extractor tries PyMuPDF, pdfminer.six, and Poppler's pdftotext
in that order, moving on if a backend fails or its output fails the quality
check. The best-effort stdlib extractor is the last resort.

Used by:
  - fetch.py (OA downloads via Unpaywall)
  - extract.py (manuscript PDF input - replaces the old two-step fallback)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from core.fetch.extraction.pdf_quality import _quality, _quality_metrics, structure_flags
from core.fetch.extraction.pdfminer_columns import order_page_boxes
from core.fetch.extraction.pymupdf_layout import _pymupdf_extract, page_blocks_reader
from core.shared.child_window import child_window_flags
from core.shared.pdf_text import extract_text as _stdlib_extract


_FALLBACK_WARNING_LOCK = threading.Lock()
_FALLBACK_WARNING_EMITTED = False


# --------------------------------------------------------------------------- #
#  pdfminer.six extractor                                                     #
# --------------------------------------------------------------------------- #

def _pdfminer_extract(path: str, page_sep: str = "\n\n") -> str:
    """Extract text via pdfminer.six, reading two-column pages column by column.
    Raises ImportError if the library is not installed."""
    from pdfminer.layout import LTTextBox
    from core.fetch.extraction.pdfminer_pages import extract_pages

    page_texts: list[str] = []
    for page_layout in extract_pages(path):
        boxes: list[tuple[float, float, float, float, str]] = []
        for element in page_layout:
            if isinstance(element, LTTextBox):
                text = element.get_text().strip()
                if text:
                    # (x0, y0, x1, y1, text) - y0 is bottom in PDF coordinates
                    boxes.append((element.x0, element.y0, element.x1, element.y1, text))

        if not boxes:
            continue

        ordered = order_page_boxes(boxes)

        page_texts.append("\n".join(b[4] for b in ordered))

    return page_sep.join(p for p in page_texts if p)


# --------------------------------------------------------------------------- #
#  Fallback: pdftotext (poppler)                                              #
# --------------------------------------------------------------------------- #

def _pdftotext_extract(path: str) -> str | None:
    if not shutil.which("pdftotext"):
        return None
    tmp = tempfile.NamedTemporaryFile(suffix=".txt", delete=False)
    tmp.close()
    try:
        subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", path, tmp.name],
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            creationflags=child_window_flags(),
        )
        with open(tmp.name, encoding="utf-8", errors="replace") as f:
            text = f.read()
        return text if text.strip() else None
    except Exception:
        return None
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)


def _warn_fallback_once(path: str) -> None:
    """Report native extraction degradation once per process, even with fetch workers."""
    global _FALLBACK_WARNING_EMITTED
    with _FALLBACK_WARNING_LOCK:
        if _FALLBACK_WARNING_EMITTED:
            return
        _FALLBACK_WARNING_EMITTED = True
    import sys

    source = os.fspath(path)
    deps = check_deps()
    if not deps.get("ok"):
        message = (
            "[pdf] WARNING: no quality PDF text-extraction backend is available "
            f"for {source!r} (pymupdf / pdfminer.six not installed, pdftotext not "
            "on PATH). Falling back to stdlib — table "
            "detection, references and sentence segmentation will be severely degraded. "
            "Install pymupdf (`pip install pymupdf`) or pdfminer.six (`pip install pdfminer.six`) "
            "for best results."
        )
    else:
        message = (
            "[pdf] WARNING: installed PDF text-extraction backends returned no text "
            f"passing the quality gate for {source!r}. The source may be a scan or use "
            "unsupported encoding. Falling back to stdlib as a last resort. This does "
            "not indicate that OCR is missing; eligible OCR is handled separately."
        )
    print(message, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- #
#  Dependency check                                                           #
# --------------------------------------------------------------------------- #

def check_deps() -> dict:
    """Check which PDF extraction backends are available.

    Returns a dict with keys ``pdfminer``, ``pdftotext``, ``ok`` and a
    human-readable ``message``.  Call this once at startup so the user knows
    whether extraction quality will degrade before any work begins.
    """
    has_miner = False
    try:
        from pdfminer.high_level import extract_pages  # noqa: F401
        has_miner = True
    except ImportError:
        pass
    except Exception as e:
        # pdfminer.six drags in `cryptography` (for encrypted PDFs), whose optional
        # Rust extension can PANIC at import time — pyo3_runtime.PanicException,
        # not a plain ImportError — when the installed cryptography build is
        # broken/ABI-mismatched. That must not crash startup: treat pdfminer as
        # unavailable and warn, and fall through to the other backends (pymupdf /
        # pdftotext); the explicit "no backend" error below still fires if none
        # of them are usable either.
        import sys
        print(
            f"[pdf] WARNING: pdfminer.six unavailable ({type(e).__name__}: {e}) — "
            "disabling this backend instead of crashing. If pymupdf is also "
            "missing, extraction quality will degrade; consider reinstalling "
            "cryptography (`pip install --force-reinstall cryptography`).",
            file=sys.stderr,
        )

    has_pymupdf = False
    try:
        import pymupdf as fitz  # noqa: F401
        has_pymupdf = True
    except ImportError:
        pass

    has_pdftotext = bool(shutil.which("pdftotext"))

    ok = has_pymupdf or has_miner or has_pdftotext
    if has_pymupdf:
        msg = "pymupdf available"
        if has_miner:
            msg += ", pdfminer.six available"
        if has_pdftotext:
            msg += ", pdftotext available (fallback)"
    elif has_miner:
        msg = "pdfminer.six available"
        if has_pdftotext:
            msg += ", pdftotext available (fallback)"
        else:
            msg += " (pymupdf NOT installed)"
    elif has_pdftotext:
        msg = "pdftotext available (pymupdf / pdfminer.six NOT installed — install one for best results)"
    else:
        msg = (
            "⚠ NO quality PDF backend available — install pymupdf "
            "(`pip install pymupdf`), pdfminer.six (`pip install pdfminer.six`), "
            "or poppler-utils (`pdftotext`). "
            "Falling back to stdlib: table detection, references, and "
            "sentence segmentation will be severely degraded."
        )

    return {
        "pdfminer": has_miner,
        "pymupdf": has_pymupdf,
        "pdftotext": has_pdftotext,
        "ok": ok,
        "message": msg,
    }


# --------------------------------------------------------------------------- #
#  Public API                                                                 #
# --------------------------------------------------------------------------- #

def extract_variants(path: str, page_sep: str = "\n\n") -> list[dict]:
    """Return all native extraction variants for identity-aware arbitration."""
    variants: list[dict] = []
    for method, backend in (
        ("pymupdf", _pymupdf_extract),
        ("pdfminer", _pdfminer_extract),
        ("pdftotext", _pdftotext_extract),
    ):
        try:
            if method == "pdftotext" or page_sep == "\n\n":
                extracted = backend(path)
            else:
                extracted = backend(path, page_sep=page_sep)
            text = extracted if isinstance(extracted, str) else ""
            variants.append({
                "method": method,
                "text": text,
                "quality_ok": _quality(text),
                "quality_metrics": _quality_metrics(text),
                "structure_flags": structure_flags(text),
                "error": None if text else "backend returned no text",
            })
        except ImportError as exc:
            variants.append({
                "method": method, "text": "", "quality_ok": False,
                "quality_metrics": _quality_metrics(""), "structure_flags": [],
                "error": f"backend unavailable: {exc}",
            })
        except Exception as exc:
            variants.append({
                "method": method, "text": "", "quality_ok": False,
                "quality_metrics": _quality_metrics(""), "structure_flags": [],
                "error": f"{type(exc).__name__}: {exc}",
            })
    # stdlib output is the final extraction fallback, never negative identity evidence.
    if not any(item["quality_ok"] for item in variants):
        try:
            text = _stdlib_extract(path)
            variants.append({
                "method": "stdlib", "text": text, "quality_ok": False,
                "quality_metrics": _quality_metrics(text),
                "structure_flags": structure_flags(text), "error": None,
            })
        except Exception as exc:
            variants.append({
                "method": "stdlib", "text": "", "quality_ok": False,
                "quality_metrics": _quality_metrics(""), "structure_flags": [],
                "error": f"{type(exc).__name__}: {exc}",
            })
    return variants


def _select_extraction_variant(variants: list[dict]) -> tuple[dict, bool]:
    """Return ``(winner, quality_passed)`` using the stable backend order."""
    quality_variants = [item for item in variants if item.get("quality_ok")]
    if quality_variants:
        return (
            min(
                quality_variants,
                key=lambda item: (
                    len(item.get("structure_flags") or []),
                    variants.index(item),
                ),
            ),
            True,
        )
    return (
        variants[-1] if variants else {"text": "", "method": "stdlib"},
        False,
    )


def _variant_selection_audit(
    variants: list[dict],
    winner: dict,
    quality_passed: bool,
) -> dict:
    """Serializable extraction arbitration record (never includes full text)."""
    return {
        "selected_method": str(winner.get("method") or "stdlib"),
        "selected_quality_ok": bool(quality_passed),
        "selection_rule": "fewest_structure_flags_then_backend_order",
        "candidates": [
            {
                "method": item.get("method"),
                "quality_ok": bool(item.get("quality_ok")),
                "quality_metrics": dict(item.get("quality_metrics") or {}),
                "structure_flags": list(item.get("structure_flags") or []),
                "error": item.get("error"),
            }
            for item in variants
        ],
    }


def extract_with_quality_audit(
    path: str,
    page_sep: str = "\n\n",
) -> tuple[str, str, list[str], dict]:
    """Structure-aware extraction plus its backend-selection audit record."""
    variants = (
        extract_variants(path)
        if page_sep == "\n\n"
        else extract_variants(path, page_sep=page_sep)
    )
    winner, quality_passed = _select_extraction_variant(variants)
    if not quality_passed:
        _warn_fallback_once(path)
    text = str(winner.get("text") or "")
    flags = (
        list(winner.get("structure_flags") or [])
        if quality_passed
        else structure_flags(text)
    )
    return (
        text,
        str(winner.get("method") or "stdlib"),
        flags,
        _variant_selection_audit(variants, winner, quality_passed),
    )


def extract_with_quality(path: str, page_sep: str = "\n\n") -> tuple[str, str, list[str]]:
    """Like :func:`extract`, but prefer structurally sound PDF text.

    The same backend chain is evaluated in order.  A readable variant without
    structural flags wins; when all readable variants are flagged, preserve the
    least-damaged one and return its flags for downstream reporting.
    """
    text, method, flags, _audit = extract_with_quality_audit(path, page_sep=page_sep)
    return text, method, flags


def extract(path: str, page_sep: str = "\n\n") -> tuple[str, str]:
    """Extract text from a PDF.

    Returns (text, method) where method is one of:
      'pymupdf', 'pdfminer', 'pdftotext', 'stdlib'

    Tries each method in order and returns the first result that passes the
    quality gate. If all fail, returns whatever the last method produced
    (caller is responsible for checking quality).

    *page_sep* joins consecutive pages.  The default preserves existing
    behaviour (and fetch/identity text); the manuscript parser passes a form-feed
    so it can recover per-page footnote apparatus, then strips it again.
    """
    import sys

    # 1. pymupdf (fitz) — BLOCKS mode handles two-column layouts best
    try:
        text = _pymupdf_extract(path, page_sep=page_sep)
        if _quality(text):
            return text, "pymupdf"
    except ImportError:
        pass
    except Exception:
        pass

    # 2. pdfminer.six — also coordinate-aware, fallback when pymupdf not installed
    try:
        text = _pdfminer_extract(path, page_sep=page_sep)
        if _quality(text):
            return text, "pdfminer"
    except ImportError:
        pass
    except Exception:
        pass

    # 3. pdftotext — poppler, if installed
    try:
        text = _pdftotext_extract(path)
        if text and _quality(text):
            return text, "pdftotext"
    except Exception:
        pass

    # 4. stdlib — last resort, quality will be poor
    _warn_fallback_once(path)
    text = _stdlib_extract(path)
    return text, "stdlib"
