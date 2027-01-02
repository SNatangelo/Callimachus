#!/usr/bin/env python3
# core/parse/extractors/text_decode.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Strict decoding of .txt / .md manuscripts.

UTF-8 (with or without BOM) and UTF-16/UTF-32 that announce themselves with a BOM
are decoded exactly.  Anything else that is not valid UTF-8 (Latin-1, cp1252,
UTF-16 without a BOM) is refused: decoding it with replacement characters would
quietly corrupt the text ("la prima causa" -> "la prima ? causa"), and guessing
cp1252 would be a silent fallback.
"""

from __future__ import annotations

import codecs
import os
import re

NOT_UTF8_MESSAGE = (
    "the file is not UTF-8 text: save it as UTF-8 (or supply a PDF/DOCX)"
)

# UTF-32 BOMs begin with the UTF-16 ones, so they are tried first.
_BOM_CODECS = (
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def decode_text(raw: bytes) -> str:
    """Decode ``raw`` exactly, or raise ``ValueError`` naming the encoding problem."""
    for bom, codec in _BOM_CODECS:
        if raw.startswith(bom):
            try:
                return raw.decode(codec)
            except UnicodeDecodeError as exc:
                raise ValueError(NOT_UTF8_MESSAGE) from exc
    if b"\x00" in raw:
        # UTF-16 without a BOM: its ASCII half is "valid" UTF-8, interleaved with NULs.
        raise ValueError(NOT_UTF8_MESSAGE)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(NOT_UTF8_MESSAGE) from exc


def read_text(path: str) -> str:
    """The decoded file with universal newlines, as text-mode ``open`` gave."""
    with open(path, "rb") as handle:
        text = decode_text(handle.read())
    return text.replace("\r\n", "\n").replace("\r", "\n")


# The 8-bit encodings a LaTeX source may declare with inputenc.  TeX reads the
# document and every file it inputs in the declared encoding, so it is exact.
_INPUTENC_CODECS = {"latin1": "latin-1", "latin9": "iso8859-15", "ansinew": "cp1252",
                    "cp1252": "cp1252"}
_INPUTENC_RE = re.compile(rb"(?m)^[^%\n]*?\\usepackage\s*\[([^\]]*)\]\s*\{inputenc\}")


def declared_tex_codec(raw: bytes) -> str | None:
    """The codec of a ``\\usepackage[...]{inputenc}`` declaration, if one is named."""
    for match in _INPUTENC_RE.finditer(raw):
        for option in match.group(1).decode("ascii", "ignore").split(","):
            codec = _INPUTENC_CODECS.get(option.strip().lower())
            if codec:
                return codec
    return None


def read_tex_source(path: str, codec: str | None = None) -> str:
    """A LaTeX source file decoded exactly: in its declared inputenc encoding when
    one is given, else as UTF-8 (or a BOM encoding); anything else is refused,
    never read with replacement characters."""
    with open(path, "rb") as handle:
        raw = handle.read()
    try:
        text = raw.decode(codec) if codec else decode_text(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(
            f"{os.path.basename(path)} is not UTF-8 text and the document declares no "
            f"encoding that reads it (\\usepackage[latin1]{{inputenc}}): save it as "
            f"UTF-8 (or supply a PDF)") from exc
    return text.replace("\r\n", "\n").replace("\r", "\n")
