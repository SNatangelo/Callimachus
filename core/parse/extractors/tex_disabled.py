#!/usr/bin/env python3
# core/parse/extractors/tex_disabled.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Text a LaTeX source switches off: ``\\iffalse ... \\fi`` and ``comment``.

TeX never typesets it, so a citation inside it is not a citation of the paper.
Both forms must close; one that does not would silently drop the rest of the
document, so the source is refused instead.
"""

from __future__ import annotations

import re

# \if... commands that take their arguments in braces and have no \fi of their
# own (LaTeX's \ifthenelse, etoolbox's tests, \iff the arrow): they do not nest.
_NO_FI_RE = re.compile(
    r"(?:iff|ifthenelse|ifstr\w*|ifdef(?!ined)\w*|ifundef|ifcs(?!name)\w*|ifblank"
    r"|ifbool\w*|iftoggle|ifnum(?:comp|equal|greater|less|odd)"
    r"|ifdim(?:comp|equal|greater|less)|ifinlist|ifpatchable|ifrmnum)"
)
_IFFALSE_RE = re.compile(r"\\iffalse(?![A-Za-z@])")
_CONDITIONAL_RE = re.compile(r"\\(if[A-Za-z@]*|else|fi)(?![A-Za-z@])")
_COMMENT_ENV_RE = re.compile(r"\\begin\{comment\}.*?\\end\{comment\}", re.DOTALL)


def _end_of_iffalse(text: str, start: int) -> tuple[int, int | None]:
    """For an ``\\iffalse`` ending at ``start``: where its disabled text ends and
    where the live ``\\else`` text starts (None without ``\\else``).  The first
    value is the end of the matching ``\\fi``."""
    depth, else_end = 0, None
    for m in _CONDITIONAL_RE.finditer(text, start):
        word = m.group(1)
        if word == "fi":
            if depth == 0:
                return m.end(), else_end
            depth -= 1
        elif word == "else":
            if depth == 0 and else_end is None:
                else_end = m.end()
        elif not _NO_FI_RE.fullmatch(word):
            depth += 1
    raise ValueError(
        "an \\iffalse in the LaTeX source is never closed by a \\fi, so the text "
        "it switches off cannot be told from the rest.  Close it, or remove it, "
        "and parse again.")


def drop_disabled_text(src: str) -> str:
    """``src`` without ``\\iffalse``..``\\fi`` (keeping an ``\\else`` branch) and
    ``comment`` environments."""
    out, pos = [], 0
    while True:
        m = _IFFALSE_RE.search(src, pos)
        if not m:
            out.append(src[pos:])
            break
        out.append(src[pos:m.start()])
        end, else_end = _end_of_iffalse(src, m.end())
        if else_end is not None:
            # Text after \else is live; the closing \fi (last 3 chars) goes.
            out.append(src[else_end:end - 3])
        pos = end
    text = "".join(out)
    text = _COMMENT_ENV_RE.sub("", text)
    if re.search(r"\\begin\{comment\}", text):
        raise ValueError(
            "a comment environment in the LaTeX source is not closed by "
            "\\end{comment}, so the text it switches off cannot be told from "
            "the rest.  Close it, or remove it, and parse again.")
    return text
