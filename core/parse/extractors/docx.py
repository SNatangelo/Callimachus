#!/usr/bin/env python3
# core/parse/extractors/docx.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DOCX manuscript extractor."""

from __future__ import annotations

import itertools
import re
import zipfile
from xml.etree import ElementTree as ET

try:
    from core.parse import parser_text
    from core.parse import docx_limits
    from core.parse import power_or_citation
    from core.parse import superscript_exponent
    from core.parse.biblio.list_heading import is_list_heading, is_plain_heading
    from core.parse.extractors import docx_links, superscript
    from core.parse.parsing_common import RANGE_DASHES, _select_biblio_heading_index
    from core.parse.reference_list_notices import _is_surely_a_reference
except ImportError:  # standalone use, as the other extractors allow
    import docx_links  # type: ignore[no-redef]
    import superscript  # type: ignore[no-redef]
    import parser_text
    import docx_limits
    import power_or_citation
    import superscript_exponent
    from biblio.list_heading import is_list_heading, is_plain_heading
    from parsing_common import RANGE_DASHES, _select_biblio_heading_index
    from reference_list_notices import _is_surely_a_reference


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
EXTENSIONS = (".docx",)
# The level-zero labels Word prints around a decimal list number.
_DECIMAL_LABEL_RE = re.compile(r"%1[.)]?|\[%1\]\.?|\(%1\)")

_LITERAL_REFERENCE_NUMBER_RE = re.compile(
    r"^\s*(?:\[(?P<bracket>\d+)\](?:\.)?\s+|"
    r"\((?P<paren>\d+)\)\s+|"
    r"(?P<punct>\d+)[.)]\s+|(?P<glued>\d+)(?=[A-Z]\.))"
)


def _first_bibliography_heading(paragraphs: list[str]) -> int | None:
    heading_re = parser_text.bibliography_heading_re()
    for index, paragraph in enumerate(paragraphs):
        stripped = re.sub(r"^[\s■▪●•◆□▶*·]+", "", paragraph).strip().lower().rstrip(":.")
        if heading_re.fullmatch(stripped):
            return index
    return None


def _decimal_numbering_starts(numbering_xml: bytes | None, num_ids: set[str]) -> dict[str, int]:
    """Resolve supported decimal level-zero list starts for active references."""
    if numbering_xml is None:
        raise ValueError("DOCX bibliography numbering is active but word/numbering.xml is missing")
    try:
        root = ET.fromstring(numbering_xml)
    except ET.ParseError as exc:
        raise ValueError("DOCX bibliography numbering definition is malformed") from exc

    nums: dict[str, list[ET.Element]] = {}
    for num in root.findall(f"{W}num"):
        num_id = num.get(f"{W}numId")
        if num_id is not None:
            nums.setdefault(num_id, []).append(num)

    abstract_nums: dict[str, list[ET.Element]] = {}
    for abstract in root.findall(f"{W}abstractNum"):
        abstract_id = abstract.get(f"{W}abstractNumId")
        if abstract_id is not None:
            abstract_nums.setdefault(abstract_id, []).append(abstract)

    starts = {}
    for num_id in num_ids:
        matching_nums = nums.get(num_id, [])
        if not matching_nums:
            raise ValueError(f"DOCX bibliography numbering definition for id {num_id!r} is missing")
        if len(matching_nums) > 1:
            raise ValueError(f"DOCX bibliography has duplicate numbering id {num_id!r}")
        num = matching_nums[0]
        abstract_id_el = num.find(f"{W}abstractNumId")
        if abstract_id_el is None or abstract_id_el.get(f"{W}val") is None:
            raise ValueError(f"DOCX bibliography numbering id {num_id!r} has no abstract definition")
        abstract_id = abstract_id_el.get(f"{W}val")
        matching_abstracts = abstract_nums.get(abstract_id, [])
        if not matching_abstracts:
            raise ValueError(f"DOCX bibliography abstract numbering for id {num_id!r} is missing")
        if len(matching_abstracts) > 1:
            raise ValueError(f"DOCX bibliography has duplicate abstract numbering for id {num_id!r}")
        abstract = matching_abstracts[0]
        overrides = [
            item for item in num.findall(f"{W}lvlOverride")
            if item.get(f"{W}ilvl") == "0"
        ]
        if len(overrides) > 1:
            raise ValueError(f"DOCX bibliography has duplicate level-zero overrides for id {num_id!r}")
        if overrides and overrides[0].find(f"{W}lvl") is not None:
            # A full level override replaces the abstract definition. Its label
            # is outside this extractor's deliberately narrow numbering support.
            continue
        level = next(
            (item for item in abstract.findall(f"{W}lvl")
             if item.get(f"{W}ilvl") == "0"),
            None,
        )
        if level is None:
            raise ValueError(f"DOCX bibliography level-zero definition for id {num_id!r} is missing")
        format_el = level.find(f"{W}numFmt")
        if format_el is None or format_el.get(f"{W}val") is None:
            raise ValueError(f"DOCX bibliography numbering format for id {num_id!r} is missing")
        if format_el.get(f"{W}val") != "decimal":
            continue
        label_el = level.find(f"{W}lvlText")
        if label_el is None or label_el.get(f"{W}val") is None:
            raise ValueError(f"DOCX decimal bibliography label for id {num_id!r} is missing")
        # The printed label wraps the number ("1.", "1", "[1]", "(1)", "1)"):
        # the number is what the text cites, so every such list is projected
        # as "n. ".  A decimal label of another shape ("%1.%2", "Ref. %1") is
        # refused: skipped, the list reached the parser unnumbered and the
        # author-year cut shifted every entry onto the next one's authors.
        if not _DECIMAL_LABEL_RE.fullmatch(label_el.get(f"{W}val")):
            raise ValueError(
                f"DOCX bibliography numbering label {label_el.get(f'{W}val')!r} "
                f"for id {num_id!r} is not a plain decimal label")

        start_el = level.find(f"{W}start")
        start_text = start_el.get(f"{W}val") if start_el is not None else None
        if overrides:
            override_el = overrides[0].find(f"{W}startOverride")
            if override_el is not None:
                start_text = override_el.get(f"{W}val")
        if start_text is None:
            raise ValueError(f"DOCX bibliography start value for id {num_id!r} is missing")
        try:
            start = int(start_text)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"DOCX bibliography start value for id {num_id!r} is malformed") from exc
        starts[num_id] = start
    return starts


def _read_numpr(numpr: ET.Element | None, *, context: str) -> tuple[str | None, str | None]:
    if numpr is None:
        return None, None
    num_ids = numpr.findall(f"{W}numId")
    levels = numpr.findall(f"{W}ilvl")
    if len(num_ids) > 1 or len(levels) > 1:
        raise ValueError(f"DOCX {context} has ambiguous numbering properties")
    num_id = None
    level = None
    if num_ids:
        num_id = num_ids[0].get(f"{W}val")
        if num_id is None:
            raise ValueError(f"DOCX {context} has a malformed numbering id")
    if levels:
        level = levels[0].get(f"{W}val")
        if level is None:
            raise ValueError(f"DOCX {context} has a malformed numbering level")
    return num_id, level


def _numbering_properties(ppr: ET.Element | None, *, context: str):
    if ppr is None:
        return None, None, None
    styles = ppr.findall(f"{W}pStyle")
    if len(styles) > 1:
        raise ValueError(f"DOCX {context} has ambiguous paragraph styles")
    style_id = styles[0].get(f"{W}val") if styles else None
    if styles and style_id is None:
        raise ValueError(f"DOCX {context} has a malformed paragraph style")
    numprs = ppr.findall(f"{W}numPr")
    if len(numprs) > 1:
        raise ValueError(f"DOCX {context} has ambiguous numbering properties")
    num_id, level = _read_numpr(numprs[0] if numprs else None, context=context)
    return style_id, num_id, level


def _style_definitions(styles_xml: bytes | None) -> dict[str, list[ET.Element]]:
    if styles_xml is None:
        return {}
    try:
        root = ET.fromstring(styles_xml)
    except ET.ParseError as exc:
        raise ValueError("DOCX paragraph style definitions are malformed") from exc
    styles: dict[str, list[ET.Element]] = {}
    for style in root.findall(f"{W}style"):
        style_id = style.get(f"{W}styleId")
        if style_id is not None:
            styles.setdefault(style_id, []).append(style)
    return styles


def _effective_paragraph_numbering(
    paragraph_nodes: list[ET.Element],
    styles_xml: bytes | None,
    first_heading_idx: int,
) -> list[tuple[str | None, str]]:
    properties = []
    for paragraph in paragraph_nodes:
        pprs = paragraph.findall(f"{W}pPr")
        if len(pprs) > 1:
            raise ValueError("DOCX paragraph has ambiguous properties")
        properties.append(
            _numbering_properties(
                pprs[0] if pprs else None,
                context="paragraph",
            )
        )

    needs_styles = any(style_id and direct_num_id is None for style_id, direct_num_id, _ in properties)
    styles = _style_definitions(styles_xml) if needs_styles else {}
    style_cache: dict[str, tuple[str | None, str, frozenset[str], str | None]] = {}

    def resolve_style(style_id: str, visiting: frozenset[str] = frozenset()):
        if style_id in visiting:
            return None, "0", frozenset(), "cyclic style inheritance"
        if not visiting and style_id in style_cache:
            return style_cache[style_id]
        matches = styles.get(style_id, [])
        if not matches:
            result = (None, "0", frozenset(), None)
        elif len(matches) > 1:
            branches = [resolve_definition(style, style_id, visiting) for style in matches]
            possible_ids = frozenset().union(*(branch[2] for branch in branches))
            result = (None, "0", possible_ids, "ambiguous style definition")
        else:
            result = resolve_definition(matches[0], style_id, visiting)
        if not visiting:
            style_cache[style_id] = result
        return result

    def resolve_definition(style: ET.Element, style_id: str, visiting: frozenset[str]):
        if style.get(f"{W}type") not in (None, "paragraph"):
            return None, "0", frozenset(), "style is not a paragraph style"
        pprs = style.findall(f"{W}pPr")
        numprs = [numpr for item in pprs for numpr in item.findall(f"{W}numPr")]
        based_on = style.findall(f"{W}basedOn")
        if len(based_on) > 1:
            branches = []
            for base in based_on:
                base_id = base.get(f"{W}val")
                if base_id is not None:
                    branches.append(resolve_style(base_id, visiting | {style_id}))
            possible_ids = frozenset().union(*(branch[2] for branch in branches))
            inherited = (None, "0", possible_ids, "ambiguous basedOn definitions")
        elif based_on and based_on[0].get(f"{W}val") is not None:
            inherited = resolve_style(
                based_on[0].get(f"{W}val"), visiting | {style_id}
            )
        else:
            inherited = (None, "0", frozenset(), None)

        if len(pprs) > 1 or len(numprs) > 1:
            possible_ids = set(inherited[2])
            for numpr in numprs:
                possible_ids.update(
                    value
                    for num_id_el in numpr.findall(f"{W}numId")
                    if (value := num_id_el.get(f"{W}val")) not in (None, "0")
                )
            return None, "0", frozenset(possible_ids), "ambiguous style numbering"
        try:
            own_num_id, own_level = _read_numpr(
                numprs[0] if numprs else None, context=f"style {style_id!r}"
            )
        except ValueError as exc:
            possible_ids = set(inherited[2])
            possible_ids.update(
                value
                for num_id_el in (numprs[0].findall(f"{W}numId") if numprs else [])
                if (value := num_id_el.get(f"{W}val")) not in (None, "0")
            )
            return None, "0", frozenset(possible_ids), str(exc)
        if own_num_id is not None:
            possible_ids = set(inherited[2])
            if own_num_id != "0":
                possible_ids.add(own_num_id)
            return own_num_id, own_level or "0", frozenset(possible_ids), inherited[3]

        inherited_num_id, inherited_level, possible_ids, issue = inherited
        if own_level is not None:
            inherited_level = own_level
        if based_on and based_on[0].get(f"{W}val") is None:
            issue = "malformed basedOn definition"
        return inherited_num_id, inherited_level, possible_ids, issue

    effective: list[tuple[str | None, str]] = [(None, "0")] * len(properties)

    def paragraph_value(index: int, *, relevant_num_ids: set[str] | None):
        style_id, direct_num_id, direct_level = properties[index]
        if direct_num_id is not None:
            return direct_num_id, direct_level or "0"

        inherited_num_id, inherited_level = None, "0"
        if style_id:
            inherited_num_id, inherited_level, possible_ids, issue = resolve_style(style_id)
            relevant = index > first_heading_idx or (
                relevant_num_ids is not None and possible_ids & relevant_num_ids
            )
            if issue and relevant:
                raise ValueError(f"DOCX bibliography style {style_id!r} has {issue}")
            if issue:
                inherited_num_id = None
                inherited_level = "0"
        if direct_level is not None:
            inherited_level = direct_level
        return inherited_num_id, inherited_level

    for index in range(first_heading_idx + 1, len(properties)):
        effective[index] = paragraph_value(index, relevant_num_ids=None)

    active_num_ids = {
        num_id
        for num_id, level in effective[first_heading_idx + 1:]
        if num_id not in (None, "0") and level == "0"
    }
    for index in range(first_heading_idx + 1):
        effective[index] = paragraph_value(index, relevant_num_ids=active_num_ids)
    return effective


_SUP_CITATION_RE = re.compile(rf"\d+(?:[,{RANGE_DASHES}]\d+)*")
_SUPERSCRIPT_CHARS = str.maketrans("0123456789\u2212-\u2013", "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b\u207b\u207b")
_FROM_SUPERSCRIPT = str.maketrans("\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079", "0123456789")
_SKIPPED = (f"{W}del", f"{W}moveFrom", "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback")
_TEXT_BOX = f"{W}txbxContent"
_RUN_TEXT = {
    f"{W}tab": "\t",
    f"{W}br": " ",  # a soft line break inside a paragraph separates words
    f"{W}cr": " ",
    f"{W}noBreakHyphen": "-",
    f"{W}softHyphen": "",
}
_NOTE_PARTS = ("word/footnotes.xml", "word/endnotes.xml")
_NOTE_SEPARATOR_TYPES = ("separator", "continuationSeparator", "continuationNotice")


def _walk(element: ET.Element, skip: tuple[str, ...]):
    """Descendants in document order, not entering the ``skip`` elements."""
    for child in element:
        if child.tag in skip:
            continue
        yield child
        yield from _walk(child, skip)


def _superscript_markers(parts: list[str], preceding: str = "",
                         linked: bool = False) -> list[str]:
    """Adjacent superscript runs, read as one citation when together they are one.

    EndNote gives every number and separator its own run ("2" "," "3", "4" "–"
    "6") and some styles space the list ("2, 3"); read run by run, the first was
    three markers and the second none.  Runs that glue digit to digit ("1" "2")
    render as one number, so they are joined first.  Anything that is not a
    citation once joined falls back to the run-by-run reading.  A raised number
    right after a "10" base or a unit ("10\u2076", "mm\u00b3") is an exponent: it is
    kept as text, in superscript characters, never as a citation marker -- unless
    a reference manager's field says it is one (``linked``).
    """
    merged: list[str] = []
    for part in parts:
        if merged and merged[-1][-1:].isdigit() and part[:1].isdigit():
            merged[-1] += part
        else:
            merged.append(part)
    joined = re.sub(rf"\s*([,{RANGE_DASHES}])\s*", r"\1", "".join(merged).strip())
    if len(merged) == 1 and not linked and superscript_exponent.is_exponent(preceding, joined):
        return [joined.translate(_SUPERSCRIPT_CHARS)]
    if _SUP_CITATION_RE.fullmatch(joined):
        return [f"\u27e6SUP:{joined}\u27e7"]
    return [f"\u27e6SUP:{t.strip()}\u27e7" if re.fullmatch(rf"[\d,{RANGE_DASHES}]+", t.strip()) else t
            for t in merged]


# Notes are not read, so only a note that carries citation evidence the body
# pipeline would lose is refused; a title-page note ("Corresponding author",
# funding, equal contribution) has none and is left unread.
_NOTE_EVIDENCE_RES = (
    re.compile(r"10\.\d{4,9}/\S+|https?://|www\.", re.I),  # DOI or URL
    re.compile(r"\[\d+(?:\s*[,\u2013\u2014-]\s*\d+)*\]"),  # [n], [n-m], [n,m]
    re.compile(r"\b(?:ibid|supra|op\.\s*cit)\b|\bId\.|\bet al\b", re.I),
    re.compile(r"\([A-Z][^()]{1,60}?,?\s+(?:1[5-9]|20)\d{2}[a-z]?\)"),  # (Smith, 2020)
    re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z]{1,3}\b)?,?\s+(?:1[5-9]|20)\d{2}[a-z]?\s*[,;.]"),  # Smith 2020,
    re.compile(r"\b[A-Z][\w'-]+\s+[A-Z]{1,3}\b[^.]{0,200}?\b(?:1[5-9]|20)\d{2}\b"),  # Smith J ... 2020
)


def _reject_note_text(archive: zipfile.ZipFile) -> None:
    """Footnotes and endnotes are not read, so real note text must not vanish."""
    for name in _NOTE_PARTS:
        try:
            xml = docx_limits.read_xml(archive, name)
        except KeyError:
            continue
        notes = ET.fromstring(xml)
        for note in notes:
            if note.get(f"{W}type") in _NOTE_SEPARATOR_TYPES:
                continue
            text = " ".join((t.text or "") for t in note.iter(f"{W}t"))
            if any(rx.search(text) for rx in _NOTE_EVIDENCE_RES):
                raise ValueError(
                    "the document's footnotes/endnotes are not read "
                    f"({name} holds citation text); export the manuscript to PDF "
                    "or move the notes into the body"
                )


def _run_text(run: ET.Element) -> str:
    # Reference managers lay out numeric styles as number, tab, entry
    # ("1." <w:tab/> "Siegel RL…"); dropping the tab glued "1.Siegel" and
    # the list was no longer seen as numbered.
    return "".join(
        _RUN_TEXT[node.tag] if node.tag in _RUN_TEXT else (node.text or "")
        for node in _walk(run, (_TEXT_BOX, *_SKIPPED))
        if node.tag == f"{W}t" or node.tag in _RUN_TEXT
    )


def _is_superscript(run: ET.Element) -> bool:
    rpr = run.find(f"{W}rPr")
    va = rpr.find(f"{W}vertAlign") if rpr is not None else None
    return va is not None and va.get(f"{W}val") == "superscript"


def _paragraph_text(paragraph: ET.Element, links: dict, linked: list) -> str:
    """One paragraph's text; raised numbers a reference manager wrote go to ``linked``."""
    buf, sup = [], []
    sup_fields: set = set()
    before_field = None  # the field of the last run read on the line

    def anchor(preceding: str, raised: str) -> None:
        number = re.search(r"\d+", raised)
        if number:
            linked.append((superscript.link_key(preceding), int(number.group())))

    def flush() -> None:
        preceding = "".join(buf)
        # A group with one number in a citation field is a citation as a whole; a
        # whole "10⁶" inside one field is the field's text, not a citation.
        is_linked = any(field not in (None, before_field) for field in sup_fields)
        read = _superscript_markers(sup, preceding, is_linked)
        if is_linked and read[0].startswith("\u27e6SUP:"):
            anchor(preceding[-200:], read[0])
        buf.extend(read)
        sup.clear()
        sup_fields.clear()

    for r in _walk(paragraph, (_TEXT_BOX, *_SKIPPED)):
        if r.tag != f"{W}r":
            continue
        text = _run_text(r)
        if not text:
            continue
        if _is_superscript(r):
            sup.append(text)
            sup_fields.add(links.get(r))
            continue
        if sup:
            flush()
        typed = re.search(r"[\u00b9\u00b2\u00b3\u2070\u2074-\u2079]+", text) if r in links else None
        if typed:
            anchor("".join(buf) + text[:typed.start()],
                   typed.group().translate(_FROM_SUPERSCRIPT))
        buf.append(text)
        before_field = links.get(r)
    if sup:
        flush()
    return "".join(buf)


def _word_list_numbers(paragraphs: list[str], numbering, numbering_xml) -> dict[str, int]:
    """The numbers Word prints before paragraphs whose text does not hold them, by text.

    Only for a notice about a list left in the body: a definition that cannot be read
    gives no number instead of refusing the document."""
    starts: dict[str, int] = {}
    unread = {num_id for num_id, level in numbering if num_id not in (None, "0") and level == "0"}
    try:
        starts = _decimal_numbering_starts(numbering_xml, unread) if unread else {}
    except ValueError:
        for num_id in sorted(unread)[:40]:
            try:
                starts.update(_decimal_numbering_starts(numbering_xml, {num_id}))
            except ValueError:
                continue
    counters: dict[str, int] = {}
    numbers: dict[str, int] = {}
    for text, (num_id, level) in zip(paragraphs, numbering):
        if num_id in starts and level == "0":
            counters[num_id] = number = counters.get(num_id, starts[num_id] - 1) + 1
            if text.strip() and not _LITERAL_REFERENCE_NUMBER_RE.match(text):
                numbers.setdefault(text, number)
    return numbers


# A short paragraph of its own that still belongs to the reference above it.
_REFERENCE_GOES_ON_RE = re.compile(
    r".*(?:https?:|www\.)|\W*(?:(?:PubMed )?PMC?ID\b|PMC\d|doi\s*(?:[:.]|10)|e-?pub\b|url\s*:"
    r"|available(?:\s*:| (?:from|at|online|in|on)\b)|\[online\]|online\]|in press\W*$|is[bs]n\b|arxiv\b"
    r"|(?:(?:last|date) )?(?:accessed|retrieved|cited|viewed|published online)"
    r"(?:\s*:| on\b| from\b| \d| [a-z]+ \d)|erratum in\b|suppl\.? \d|abstract only\W*$)", re.I)


def _second_list(paragraphs, numbering, word_numbered) -> tuple[int, int, int, set[int]] | None:
    """A list that starts again at 1 under its own heading below the references ("Protocol").

    The references end at that heading: read on, the list would all be part of the last one.
    Gives the paragraphs of the references heading, of the list's heading and of its first
    entry, and the numbers that only what follows has.  None when in doubt: no heading between the two, or the
    numbering of the references goes on below."""
    headings = [i for i, text in enumerate(paragraphs) if _first_bibliography_heading([text]) is not None]
    if not headings:
        return None
    labels, numbers = {}, {}  # "1 Smith" is not a label here
    for index in range(headings[-1] + 1, len(paragraphs)):
        labels[index] = label = _LITERAL_REFERENCE_NUMBER_RE.match(paragraphs[index])
        if label:
            numbers[index] = int(next(value for value in label.groupdict().values() if value))

    def surely(index: int) -> bool:
        return _is_surely_a_reference(paragraphs[index][labels[index].end():])

    for start, number in numbers.items():
        above = [index for index in numbers if index < start]
        if number != 1 or not above:
            continue
        last = above[-1]
        if any(is_list_heading(text) for text in paragraphs[last + 1:]):
            continue  # a list per part of the document is read by its own rules
        heading = next((
            index for index in range(last + 1, start)
            if not labels[index] and (index >= len(numbering) or numbering[index][0] in (None, "0"))
            and is_plain_heading(paragraphs[index])
            and not _REFERENCE_GOES_ON_RE.match(paragraphs[index])), None)
        if heading is None:
            continue
        prev, expected, run, first, resumes = numbers[last], 1, None, start, False
        for index, value in numbers.items():
            if index < start:
                continue
            word_list = numbering[index][0] if index in word_numbered else None
            if value == 1:
                expected, run, first = 2, word_list, index
                continue
            in_run = value == expected and word_list == run
            # Steps 1 to 4 and then reference 5: a typed reference below what are not references.
            resumes |= prev < value <= prev + 3 and (
                not in_run or (run is None and surely(index) and not surely(first)))
            expected += in_run
        # Numbered by hand, as before: notes are not a list of their own.
        if start not in word_numbered and re.fullmatch(
                r"\W*(?:foot|end)?notes\W*", paragraphs[heading], re.I):
            continue
        if not resumes:
            only = {value for index, value in numbers.items() if index >= start}
            return headings[-1], heading, start, only - {numbers[index] for index in above}
    return None


def _docx_text(path: str, list_numbers: dict[str, int] | None = None,
               linked: list | None = None, meta: dict | None = None) -> str:
    docx_limits.check_directory(path)
    with zipfile.ZipFile(path) as z:
        docx_limits.check_xml_parts(z)
        xml = docx_limits.read_xml(z, "word/document.xml")
        _reject_note_text(z)
        try:
            numbering_xml = docx_limits.read_xml(z, "word/numbering.xml")
        except KeyError:
            numbering_xml = None
        try:
            styles_xml = docx_limits.read_xml(z, "word/styles.xml")
        except KeyError:
            styles_xml = None
    root = ET.fromstring(xml)
    # Deleted and moved-away runs are not read; a text box is read once (its
    # mc:Choice, not the mc:Fallback copy) as paragraphs of its own, never glued
    # into the paragraph that anchors it.
    paragraph_nodes = [p for p in _walk(root, _SKIPPED) if p.tag == f"{W}p"]
    links = docx_links.citation_runs(root)
    linked = [] if linked is None else linked
    paragraphs = [_paragraph_text(p, links, linked) for p in paragraph_nodes]

    first_heading_idx = _first_bibliography_heading(paragraphs)
    paragraph_numbering, number_by_index = [], {}
    if first_heading_idx is not None:
        paragraph_numbering = _effective_paragraph_numbering(
            paragraph_nodes, styles_xml, first_heading_idx
        )
        if list_numbers is not None:
            list_numbers.update(
                _word_list_numbers(paragraphs, paragraph_numbering, numbering_xml))
        active_num_ids = {
            num_id
            for index, (num_id, level) in enumerate(paragraph_numbering)
            if index > first_heading_idx and num_id not in (None, "0") and level == "0"
        }
        if active_num_ids:
            starts = _decimal_numbering_starts(numbering_xml, active_num_ids)
            counters = {}
            projected_paragraphs = list(paragraphs)
            for index, (num_id, level) in enumerate(paragraph_numbering):
                if num_id not in starts or level != "0":
                    continue
                number = counters.get(num_id, starts[num_id])
                counters[num_id] = number + 1
                number_by_index[index] = number
                if (
                    index > first_heading_idx
                    and paragraphs[index].strip()
                    and not _LITERAL_REFERENCE_NUMBER_RE.match(paragraphs[index])
                ):
                    projected_paragraphs[index] = f"{number}. {paragraphs[index]}"

            selected_heading_idx = _select_biblio_heading_index(projected_paragraphs)
            if selected_heading_idx is not None:
                for index, number in number_by_index.items():
                    if index <= selected_heading_idx or not paragraphs[index].strip():
                        continue
                    literal_match = _LITERAL_REFERENCE_NUMBER_RE.match(paragraphs[index])
                    if literal_match:
                        literal_number = next(
                            int(value)
                            for value in literal_match.groupdict().values()
                            if value is not None
                        )
                        if literal_number != number:
                            raise ValueError(
                                "DOCX bibliography's literal reference number "
                                f"{literal_number} conflicts with automatic number {number}"
                            )
                    else:
                        paragraphs[index] = f"{number}. {paragraphs[index]}"
    below = _second_list(paragraphs, paragraph_numbering, number_by_index)
    if below is not None and meta is not None:
        references, heading, start, only = below
        line_of = [0, *itertools.accumulate(text.count("\n") + 1 for text in paragraphs)]
        meta["list_below"] = line_of[references], line_of[heading], line_of[start], only
    return "\n".join(paragraphs)


def extract(path: str, *, ocr_lang: str, ocr_notice, manuscript_ocr: bool):
    del ocr_lang, ocr_notice
    # DOCX states which runs are raised (w:vertAlign), so superscript markers are
    # read, not inferred — unlike plain text, which cannot carry the information.
    list_numbers: dict[str, int] | None = {} if manuscript_ocr else None
    linked: list = []
    meta = {"superscript_source": "markup"}
    text = _docx_text(path, list_numbers, linked, meta)
    if linked:
        meta["linked_raised"] = linked
    if list_numbers:
        meta["word_list_numbers"] = list_numbers
    if manuscript_ocr:
        meta["raised_after_ten"] = power_or_citation.raised_after_ten(text, "docx")
    return text, "docx", meta
