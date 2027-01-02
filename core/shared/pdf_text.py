# core/shared/pdf_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Minimal stdlib PDF text extraction shared by Parse and Fetch."""

from __future__ import annotations

import re
import zlib


_SIMPLE_ESCAPES = {b"n": b" ", b"r": b"", b"t": b" ", b"(": b"(", b")": b")", b"\\": b"\\"}


def _unescape_pdf_string(b: bytes) -> str:
    s = b[1:-1]
    s = re.sub(rb"\\([0-7]{1,3})", lambda m: bytes([int(m.group(1), 8) & 0xFF]), s)
    s = re.sub(rb"\\([nrt()\\])", lambda m: _SIMPLE_ESCAPES[m.group(1)], s)
    return s.decode("latin-1", errors="replace")


# A string shown, or a move to another text line: "0 -18 Td", "T*", the quote operators.
_TEXT_TOKEN_RE = re.compile(
    rb"\((?:\\.|[^()\\])*\)"
    rb"|(?P<tx>-?[\d.]+)\s+(?P<ty>-?[\d.]+)\s+T[dD]\b|T\*|(?<![\w])['\"]"
)


def _moves_to_next_line(token) -> bool:
    """A Td/TD with a vertical move, T*, or a quote operator starts a new text line."""
    if token.group("ty") is not None:
        try:
            return float(token.group("ty")) != 0.0
        except ValueError:
            return False
    return True


def extract_text(path: str) -> str:
    """Minimal stdlib extractor: stream (zlib or raw) -> strings from BT/ET blocks."""
    with open(path, "rb") as f:
        raw = f.read()
    lines = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", raw, re.DOTALL):
        data = m.group(1)
        try:
            data = zlib.decompress(data)
        except Exception:
            pass
        if b"BT" not in data:
            continue
        for bt in re.finditer(rb"BT(.*?)ET", data, re.DOTALL):
            parts = []
            for sm in _TEXT_TOKEN_RE.finditer(bt.group(1)):
                if sm.group(0).startswith(b"("):
                    parts.append(_unescape_pdf_string(sm.group(0)))
                elif _moves_to_next_line(sm):
                    parts.append("\n")
            joined = "".join(parts).strip("\n")
            if joined:
                lines.append(joined)
    return "\n".join(lines)
