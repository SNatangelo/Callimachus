#!/usr/bin/env python3
# core/parse/extractors/docx_links.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Which runs of a Word body a reference manager wrote as citations.

Zotero, EndNote, Mendeley and Word's own citation tool keep the link to the source
in a field or a content control around the printed number.  That link proves a
raised number is a citation; it is never used to choose which reference it is."""

from __future__ import annotations

import re
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# Field instructions of a citation.  A cross-reference (REF) may point at a figure,
# and a reference list (ZOTERO_BIBL, EN.REFLIST, BIBLIOGRAPHY) cites nothing.
_CITATION_FIELD_RE = re.compile(
    r"^\s*(?:ADDIN\s+(?:ZOTERO_ITEM|EN\.CITE\b(?!\.DATA)|CSL_CITATION)|CITATION\s)"
    r"|^\s*HYPERLINK\s+\\l\s+\"_ENREF_")


def _is_container(element: ET.Element) -> bool:
    """A simple field, content control or hyperlink that holds one citation."""
    if element.tag == f"{W}fldSimple":
        return bool(_CITATION_FIELD_RE.match(element.get(f"{W}instr") or ""))
    if element.tag == f"{W}hyperlink":
        return (element.get(f"{W}anchor") or "").startswith("_ENREF_")
    if element.tag != f"{W}sdt":
        return False
    properties = element.find(f"{W}sdtPr")
    if properties is None:
        return False
    tag = properties.find(f"{W}tag")
    return (properties.find(f"{W}citation") is not None
            or tag is not None
            and (tag.get(f"{W}val") or "").startswith("MENDELEY_CITATION"))


def citation_runs(root: ET.Element) -> dict[ET.Element, int]:
    """``{run: citation id}`` for the runs that print a citation."""
    runs: dict[ET.Element, int] = {}
    open_fields: list[list] = []  # [instruction, past "separate", id]
    count = 0
    for element in root.iter():
        if element.tag == f"{W}fldChar":
            kind = element.get(f"{W}fldCharType")
            if kind == "begin":
                count += 1
                open_fields.append(["", False, count])
            elif open_fields and kind == "separate":
                open_fields[-1][1] = True
            elif open_fields and kind == "end":
                open_fields.pop()
        elif element.tag == f"{W}instrText" and open_fields:
            open_fields[-1][0] += element.text or ""
        elif element.tag == f"{W}r":
            # A field nested in a citation's result (its own hyperlink) is part of it.
            for instruction, shown, number in open_fields:
                if shown and _CITATION_FIELD_RE.match(instruction):
                    runs.setdefault(element, number)
                    break
        elif _is_container(element):
            count += 1
            for run in element.iter(f"{W}r"):
                runs.setdefault(run, count)
    return runs
