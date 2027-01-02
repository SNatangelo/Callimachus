#!/usr/bin/env python3
# core/parse/file_probe.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic content/extension probes for user-provided documents.

Normal manuscript parsing remains extension-dispatched.  The stricter probe is
used at trust boundaries where a user-controlled filename must not select an
unrelated parser merely because its suffix was changed.  Future extractor
modules can implement ``probe_file(path) -> content_family`` and optionally set
``CONTENT_FAMILY``; built-in extractors use the dependency-free probes below.
"""

from __future__ import annotations

import codecs
import re
import zipfile
from pathlib import Path

try:
    from core.parse import docx_limits
    from core.parse.extractors import text_decode
except ImportError:  # standalone extraction
    import docx_limits
    import text_decode


class FileProbeError(ValueError):
    """Base class for deterministic file-probe rejection."""


class FormatMismatchError(FileProbeError):
    """The bytes identify a different format family than the extension."""


class UnreadableFileError(FileProbeError):
    """The file cannot be read or has no safely identifiable content."""


_SAMPLE_BYTES = 64 * 1024
_BUILTIN_FAMILIES = {
    "docx": "docx",
    "html": "html",
    "markdown": "text",
    "pdf": "pdf",
    "tex": "text",
    "txt": "text",
}
_HTML_DOCUMENT_RE = re.compile(
    br"(?is)^(?:(?:<!--.*?-->)\s*)*(?:<!doctype\s+html\b|<html\b)"
)
_XHTML_DOCUMENT_RE = re.compile(br"(?is)^<\?xml[^>]*\?>\s*<html\b")
_HTML_FRAGMENT_RE = re.compile(
    br"(?is)^</?(?:article|body|div|h[1-6]|head|html|main|meta|p|section|table|title)\b"
)


def _extractor_name(module: object) -> str:
    return str(getattr(module, "__name__", "extractor")).rsplit(".", 1)[-1]


def _read_sample(path: str) -> bytes:
    try:
        with open(path, "rb") as handle:
            sample = handle.read(_SAMPLE_BYTES)
    except OSError as exc:
        raise UnreadableFileError(f"cannot read file: {exc}") from exc
    if not sample:
        raise UnreadableFileError("file is empty")
    return sample


# Content that is text but not decodable as UTF-8 (Latin-1, cp1252, UTF-16 without a
# BOM).  It is not a different format: the extension's own extractor refuses it with
# the encoding named, so the probe reports it as a distinct, non-matching family.
_NON_UTF8_TEXT = "text-not-utf8"
_BOM_CODECS = (
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def _bom_text_codec(sample: bytes) -> str | None:
    for bom, codec in _BOM_CODECS:
        if sample.startswith(bom):
            return codec
    return None


def _decodes_as_text(sample: bytes, codec: str) -> bool:
    """A BOM-announced UTF-16/32 sample is text if it decodes (a cut tail is fine)."""
    decoder = codecs.getincrementaldecoder(codec)()
    try:
        decoded = decoder.decode(sample)
    except UnicodeDecodeError:
        return False
    controls = sum(ord(c) < 32 and c not in "\t\n\r\f" for c in decoded)
    return bool(decoded.strip()) and controls <= max(2, len(decoded) // 100)


def _looks_like_nonutf8_text(sample: bytes) -> bool:
    """Latin-1/cp1252 prose, or UTF-16 without a BOM: text, but not UTF-8."""
    if len(sample) >= 16 and b"\x00" in sample:
        half = len(sample) // 2
        even_nuls = sample[0::2].count(0)
        odd_nuls = sample[1::2].count(0)
        # ASCII-range UTF-16: every other byte is NUL.
        return max(even_nuls, odd_nuls) >= half * 0.4 and min(even_nuls, odd_nuls) <= half * 0.05
    if b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
        return False
    except UnicodeDecodeError as exc:
        if exc.start >= len(sample) - 3:  # a UTF-8 character cut by the sample size
            return False
    latin = sample.decode("latin-1")
    controls = sum(ord(c) < 32 and c not in "\t\n\r\f" or 0x7F <= ord(c) < 0xA0
                   for c in latin)
    return bool(latin.strip()) and controls <= max(2, len(latin) // 100)


def _looks_like_html(sample: bytes, *, fragment_is_html: bool = True) -> bool:
    head = sample[:8192].lstrip(b"\xef\xbb\xbf \t\r\n")
    lowered = head.lower()
    if (
        _HTML_DOCUMENT_RE.match(head)
        or _XHTML_DOCUMENT_RE.match(head)
        or (fragment_is_html and _HTML_FRAGMENT_RE.match(head))
    ):
        return True
    return (
        b"<head" in lowered
        and b"<body" in lowered
    ) or (
        b"<article" in lowered
        and b"</article" in lowered
    )


def _looks_like_text(sample: bytes) -> bool:
    if b"\x00" in sample:
        return False
    decoded = sample.decode("utf-8", errors="replace")
    if not decoded.strip():
        raise UnreadableFileError("file contains no readable content")
    replacement_count = decoded.count("\ufffd")
    if replacement_count > max(2, len(decoded) // 100):
        return False
    control_count = sum(
        ord(char) < 32 and char not in "\t\n\r\f"
        for char in decoded
    )
    return control_count <= max(2, len(decoded) // 100)


def _detect_builtin(path: str, *, markdown: bool = False) -> str:
    sample = _read_sample(path)
    bom_codec = _bom_text_codec(sample)
    if bom_codec is not None and _decodes_as_text(sample, bom_codec):
        return "text"
    if sample[:1024].lstrip().startswith(b"%PDF"):
        return "pdf"

    zip_magic = sample.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"))
    try:
        is_zip = zipfile.is_zipfile(path)
    except OSError as exc:
        raise UnreadableFileError(f"cannot inspect ZIP container: {exc}") from exc
    if is_zip:
        try:
            docx_limits.check_directory(path)
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                if {"[Content_Types].xml", "word/document.xml"} <= names:
                    docx_limits.check_xml_parts(archive)
        except (OSError, RuntimeError, ValueError, zipfile.BadZipFile) as exc:
            raise UnreadableFileError(f"corrupt ZIP container: {exc}") from exc
        if {"[Content_Types].xml", "word/document.xml"} <= names:
            return "docx"
        return "zip"
    if zip_magic:
        raise UnreadableFileError("corrupt ZIP container")

    # A Markdown file may open with an HTML block ("<div align=center>"): the
    # extension says Markdown, so only a whole HTML document is another format.
    if _looks_like_html(sample, fragment_is_html=not markdown):
        return "html"
    if _looks_like_nonutf8_text(sample):
        return _NON_UTF8_TEXT
    if _looks_like_text(sample):
        return "text"
    return "binary"


def probe_extractor(path: str, module: object) -> dict[str, str]:
    """Validate ``path`` against its selected extractor and return its family.

    A future extractor participates by exposing ``probe_file``.  It must return
    the detected content-family name and may set ``CONTENT_FAMILY`` when that
    name differs from its module name.  Missing future probes fail closed.
    """
    name = _extractor_name(module)
    expected = str(
        getattr(module, "CONTENT_FAMILY", None)
        or _BUILTIN_FAMILIES.get(name)
        or name
    ).strip().casefold()
    custom_probe = getattr(module, "probe_file", None)
    if callable(custom_probe):
        try:
            detected = custom_probe(path)
        except FileProbeError:
            raise
        except (OSError, RuntimeError, UnicodeError, ValueError, zipfile.BadZipFile) as exc:
            raise UnreadableFileError(
                f"{expected} content probe failed: {exc}"
            ) from exc
    elif name in _BUILTIN_FAMILIES:
        detected = _detect_builtin(path, markdown=name == "markdown")
    else:
        raise UnreadableFileError(
            f"extractor {name!r} has no deterministic probe_file contract"
        )

    if not isinstance(detected, str) or not detected.strip():
        raise UnreadableFileError(
            f"extractor {name!r} returned an invalid content probe result"
        )
    detected = detected.strip().casefold()
    if detected == _NON_UTF8_TEXT:
        # Say what is wrong with the text, not that its "format" differs.
        raise UnreadableFileError(text_decode.NOT_UTF8_MESSAGE)
    if detected != expected:
        suffix = Path(path).suffix.lower() or "<none>"
        raise FormatMismatchError(
            f"format mismatch: extension {suffix} selects {expected}, "
            f"but content looks like {detected}"
        )
    return {"declared_format": expected, "detected_format": detected}
