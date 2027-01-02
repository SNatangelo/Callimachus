# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic typesetting of inline TeX in provider-served titles.

arXiv and DataCite serve titles with their TeX source (``$B^0_s\\to\\mu^+\\mu^-$``)
while citations carry the typeset form.  Only a closed set of macros is
converted; any unsupported construct leaves the whole title untouched, so the
comparison never rests on a guessed rendering.
"""

from __future__ import annotations

import re

# Display ``$$...$$`` is tried first; the inline guards (escaped ``\$``,
# currency such as "$5 and $10", a digit after the closing ``$``) apply to both.
_MATH_SEGMENT_RE = re.compile(
    r"(?<!\\)\$\$(?=\S)([^$]+?)(?<=\S)\$\$(?!\d)"
    r"|(?<!\\)\$(?=\S)([^$]+?)(?<=\S)\$(?!\d)"
)

_SYMBOLS = {
    "to": "\u2192", "rightarrow": "\u2192", "leftarrow": "\u2190",
    "times": "\u00d7", "pm": "\u00b1", "leq": "\u2264", "geq": "\u2265",
    "infty": "\u221e", "ell": "\u2113",
    "log": "log", "ln": "ln",
    "alpha": "\u03b1", "beta": "\u03b2", "gamma": "\u03b3", "delta": "\u03b4",
    "epsilon": "\u03b5", "zeta": "\u03b6", "eta": "\u03b7", "theta": "\u03b8",
    "iota": "\u03b9", "kappa": "\u03ba", "lambda": "\u03bb", "mu": "\u03bc",
    "nu": "\u03bd", "xi": "\u03be", "pi": "\u03c0", "rho": "\u03c1",
    "sigma": "\u03c3", "tau": "\u03c4", "upsilon": "\u03c5", "phi": "\u03c6",
    "chi": "\u03c7", "psi": "\u03c8", "omega": "\u03c9",
    "Gamma": "\u0393", "Delta": "\u0394", "Theta": "\u0398", "Lambda": "\u039b",
    "Xi": "\u039e", "Pi": "\u03a0", "Sigma": "\u03a3", "Phi": "\u03a6",
    "Psi": "\u03a8", "Omega": "\u03a9",
}
# Text-font wrappers only.  Math-face macros (\mathbf, \mathcal ...) carry
# meaning the scorer compares; unsupported.
_FACE_MACROS = frozenset({
    "text", "textrm", "mathrm", "textbf", "textit", "emph", "operatorname",
})
# A citation that lost its backslashes keeps the wrapper name as a word
# ("$mathrm LatentOut$"); dropped only inside a math segment without commands.
_BARE_FACE_MACRO_RE = re.compile(
    r"(?<![A-Za-z])(?:" + "|".join(sorted(_FACE_MACROS)) + r")(?![A-Za-z])\s*"
)
_SCRIPT_SIGNS = {"-": "\u2212", "+": "+"}
_COMBINING_MACRON = "\u0304"


def _group(text: str, index: int) -> tuple[str, int]:
    """Return the converted argument starting at ``index`` and the next index."""
    if index >= len(text):
        raise ValueError("missing TeX argument")
    if text[index] != "{":
        if text[index] in "\\^_":
            if text[index] == "\\":
                return _atom(text, index)
            raise ValueError("unsupported TeX argument")
        return _SCRIPT_SIGNS.get(text[index], text[index]), index + 1
    depth = 0
    for end in range(index, len(text)):
        if text[end] == "{":
            depth += 1
        elif text[end] == "}":
            depth -= 1
            if depth == 0:
                return _convert(text[index + 1:end]), end + 1
    raise ValueError("unbalanced TeX braces")


def _atom(text: str, index: int) -> tuple[str, int]:
    match = re.compile(r"\\([A-Za-z]+)").match(text, index)
    if match is None:
        raise ValueError("unsupported TeX escape")
    name = match.group(1)
    end = match.end()
    if name in _SYMBOLS:
        return _SYMBOLS[name], end
    if name == "sqrt":
        argument, end = _group(text, end)
        return "\u221a" + argument, end
    if name == "bar":
        argument, end = _group(text, end)
        return argument + _COMBINING_MACRON, end
    if name in _FACE_MACROS:
        return _group(text, end)
    raise ValueError(f"unsupported TeX macro \\{name}")


def _convert(text: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\":
            if index + 1 < len(text) and text[index + 1] in ",;: ":
                out.append(" ")
                index += 2
                continue
            piece, index = _atom(text, index)
            out.append(piece)
        elif char in "^_":
            piece, index = _group(text, index + 1)
            out.append(piece)
        elif char in "{}":
            index += 1
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _convert_segment(match: re.Match) -> str:
    body = match.group(1) if match.group(1) is not None else match.group(2)
    if "\\" not in body:
        body = _BARE_FACE_MACRO_RE.sub("", body)
    return _convert(body)


def detex_inline_math(title: str | None) -> str | None:
    """Return ``title`` with ``$...$``/``$$...$$`` typeset, or unchanged if unsupported."""
    if not title or "$" not in title:
        return title
    try:
        return _MATH_SEGMENT_RE.sub(_convert_segment, title)
    except (ValueError, RecursionError):
        return title
