#!/usr/bin/env python3
# core/parse/format_handlers/markdown.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Format handler for Markdown manuscripts.

Markdown has explicit structure (``##`` headings, list markers).  The
extractor strips formatting markers (``#``, ``**``, links) but leaves
the underlying text clean, with ``[1]`` entries that match the numbered
parsing path directly.

This family disables the PDF-oriented heuristics (``_find_biblio_end_index``,
``_truncate_bleed``) that the plain_text default applies, because markdown
bibliographies are self-contained sections with no prose bleed.

A bibliography with numbered steps below it, which start again from 1, is not such a
section: the steps go back to the body, as below a list typed by hand in a TeX file.
Neither is any other one in which a number comes back, or one split into a list per
chapter: they are read as the same text in a .txt file.

A heading below the list, at its level or above, ends it when nothing below can be an entry
("## Abbreviations"): read on, those lines became the end of the last reference.

The labels of a list typed "(1) ..." are rewritten "1. ..." first, as in a TeX file: the
reader of numbered entries does not know them, and the one of lists without numbers cut
the entries after the initials of a name.
"""

from __future__ import annotations

import re

try:
    from core.parse.parsing_common import (
        _cut_at_last_biblio_heading,
        _make_reference,
        _parse_structured_numbered_references,
        _split_authoryear_references,
        _split_scoped_bibliographies,
        _structured_numbered_labels,
        _merge_standalone_doi_url,
        default_parse_references,
        default_split_body_bibliography,
    )
    from core.parse.biblio.label_sequence import _is_finished
    from core.parse.biblio.numbering import (
        _loose_numbered_matches, _loose_spine_trusted, list_above_other_labels,
        opens_with_bare_one, with_plain_raised_labels,
        with_plain_written_labels)
    from core.parse.reference_list_notices import (
        _is_reference, _is_surely_a_reference, has_year_or_address, looks_like_a_source)
    from core.parse.format_handlers import latex, plain_text
    from core.parse.format_handlers.markdown_sections import section_below_list
    import core.parse.parser_text as parser_text
except ImportError:
    from parsing_common import (
        _cut_at_last_biblio_heading,
        _make_reference,
        _parse_structured_numbered_references,
        _split_authoryear_references,
        _split_scoped_bibliographies,
        _structured_numbered_labels,
        _merge_standalone_doi_url,
        default_parse_references,
        default_split_body_bibliography,
    )
    from biblio.label_sequence import _is_finished
    from biblio.numbering import (
        _loose_numbered_matches, _loose_spine_trusted, list_above_other_labels,
        opens_with_bare_one, with_plain_raised_labels,
        with_plain_written_labels)
    from reference_list_notices import (
        _is_reference, _is_surely_a_reference, has_year_or_address, looks_like_a_source)
    import latex
    import plain_text
    from markdown_sections import section_below_list
    import parser_text

NAME = "markdown"


def is_table_row(sentence: str, markers: list) -> bool:
    """Markdown table rows: pipe ``|`` column separators, or a plain-text table.

    After ``markdown.py`` strips images, links, headings and bold markers,
    table pipes survive::

        Model | BLEU | Params
        Transformer [1] | 28.4 | 65M

    Two or more pipes strongly suggest a table row.  The 40 % alphabetic
    ceiling is intentionally tighter than LaTeX's 60 % — pipe characters
    also appear in prose (e.g. "See [1] | also [2]") but such sentences
    are always >50 % alpha.

    Pipes are how markdown writes a table, not how a markdown FILE always
    carries one: a paper converted out of a PDF brings its tables along as
    the aligned columns of numbers they were, with no pipe in sight.  Every
    plain-text table is also a valid markdown document, so the plain-text
    signal (decimal density) applies here too — markdown is a superset, and
    the handler for it cannot recognise less than the one it extends.
    """
    if not markers:
        return False
    if sentence.count("|") >= 2:
        alpha = sum(1 for c in sentence if c.isalpha())
        total = len(sentence) or 1
        if alpha / total < 0.40:
            return True
    return plain_text.is_table_row(sentence, markers)


# Pandoc writes the "(1)" that opens a paragraph as "\(1\)".  On another line that is a formula,
# "\(3\) and the depth", unless a name or a title follows, or a number that is not the pages of
# the entry above: "1990. Census of population."
_ESCAPED_LABEL_RE = re.compile(
    r"""(\A\s*|\n[ \t]*\n[ \t]*|\n[ \t]*(?=\\\(\d+\\\)\s+(?:["“‘']?[^\W\d_a-z]"""
    rf"""|(?!{latex._PAGES_RE.pattern})\d|(?i:{latex._NUMBER_AND_WORDS_RE.pattern}))))"""
    r"""\\\((\d{1,3})\\\)(?=\s)""")
_PARAGRAPH_RE = re.compile(r"\n[ \t]*\n")
_BLANK_LINES_RE = re.compile(r"\n(?:[ \t]*\n){2,}")  # thousands of them take the labels seconds
# A line that opens with "2022.", "12. Springer" or "(2) 101-110." inside an entry.
_WRAPPED_NUMBER_RE = re.compile(r"(?<=\S)[ \t]*\n[ \t]*(?=[\[(]?\d)")
# The same in the text below the list, where "1. Wash it." / "2. Dry it." are steps.
_WRAPPED_BELOW_RE = re.compile(r"(?m)^(?![ \t]*\d+[.)]\s)(.*\S)[ \t]*\n[ \t]*(?=\d+[.)]\s)(?!1[.)])")
_INTRODUCTION = 200  # characters: "The works cited are the following."


def _with_plain_labels(biblio: str) -> str:
    """Type the labels of a list "(1) ..." as "1. ...", and nothing in any other list.

    Its first entry must look like a source, most of them must read as references, and most of
    the references must have a label: the notes of a table can stand above a list without numbers.
    Above this list only a short introduction can, which is no reference.  It is left out, or the
    steps below the list would not be told.  Only "(n)" is a label here: a wrapped line that opens
    with a number is joined to the line above, or it would be read as one more."""
    text = _BLANK_LINES_RE.sub("\n\n", _ESCAPED_LABEL_RE.sub(r"\1(\2)", biblio))
    labels = list(latex._TYPED_LABEL_RE.finditer(text))
    if not labels or not labels[0][3]:
        return biblio
    words = text[:labels[0].start()].strip()
    if len(words) > _INTRODUCTION or _PARAGRAPH_RE.search(words) or looks_like_a_source(words):
        return biblio
    labels = latex._labels_of_the_list(text, [label for label in labels if label[3]], 3)
    ends = [label.start() for label in labels[1:]] + [len(text)]
    entries, below = [], []
    for label, end in zip(labels, ends):
        blank = _PARAGRAPH_RE.search(text, label.end(), end)
        stop = blank.start() if blank else end
        entries.append(_WRAPPED_NUMBER_RE.sub(" ", text[label.end():stop]))
        below.append(_WRAPPED_BELOW_RE.sub(r"\1 ", text[stop:end]))
    again = next((index for index, label in enumerate(labels) if index and int(label[3]) == 1), len(labels))
    real = [_is_reference(entry) for entry in entries[:again]]
    without = sum(map(_is_surely_a_reference, _PARAGRAPH_RE.split("\n\n".join(below[:again]))))
    # Weaker evidence will do when no reference opens a line without a label.
    lines = [[line for line in f"{entry}\n{rest}".split("\n") if line.strip()]
             for entry, rest in zip(entries[:again], below)]
    unlabelled = any(_is_finished(above.rstrip()) and _is_surely_a_reference(line)
                     for entry in lines for above, line in zip(entry, entry[1:]))
    named = 0 if unlabelled else sum(map(looks_like_a_source, entries[:again]))
    if sum(real) * 2 <= len(real) + without and named * 2 <= len(real) or not looks_like_a_source(entries[0]):
        return biblio
    plain = "".join(f"{label[1]}{label[3]}. {entry.lstrip()}{rest}"
                    for label, entry, rest in zip(labels, entries, below))
    return plain if _structured_numbered_labels(plain.strip()) else biblio


def _a_number_comes_back(biblio: str) -> bool:
    """Whether a second list, or a mistyped label, gives two entries the same number.

    So does a volume that opens a wrapped line: the default knows more of these."""
    numbers = [number for number, _match in _structured_numbered_labels(biblio.strip(), wrapped=True)]
    return len(set(numbers)) < len(numbers)


def _has_bare_labels(biblio: str) -> bool:
    """Whether the list is typed "1 Smith J, ...", which the default reads as numbered.

    The reader of lists without numbers cuts each entry before its journal: entry 2 then has
    the authors and the title of entry 3, and every citation leads to the wrong source."""
    text = with_plain_raised_labels(biblio.strip())
    strict = [match for _number, match in _structured_numbered_labels(text)]
    try:
        loose = _loose_numbered_matches(text, strict_reading_ok=bool(strict))
    except ValueError:  # numbered rows or notes below a list without numbers are not its labels
        return opens_with_bare_one(text)
    if loose is not None and len(loose) > len(strict) and _loose_spine_trusted(text, loose, strict):
        return True
    return list_above_other_labels(text, strict) is not None  # steps "1. Wash it." below it


def _entries_below_the_list(biblio: str) -> list[list[tuple[int, str]]]:
    """The lists that start again from 1 below the references, each as (number, entry) pairs."""
    lists: list[list[tuple[int, str]]] = []
    for start, stop in latex.restarted_lists(biblio):
        below = biblio[start:stop]
        labels = _structured_numbered_labels(below)
        ends = [label.start() for _number, label in labels[1:]] + [len(below)]
        for (number, label), end in zip(labels, ends):
            if number == 1 or not lists:
                lists.append([])
            # Not the text below the last entry, which can hold a year.
            entry = re.split(r"\n[ \t]*\n", below[label.end():end], maxsplit=1)[0]
            lists[-1].append((number, entry))
    return lists


def _steps_below_the_list(lists: list[list[tuple[int, str]]]) -> bool:
    """Whether what starts again from 1 below the list is steps, not sources.

    A step would take the place of the reference with its number.  More than half of the
    entries with a year or an address make a second list, and so do two clear references that
    open it, whatever follows them.  Such a list is read as in a .txt file."""
    return bool(lists) and all(
        sum(has_year_or_address(entry) for _number, entry in entries) * 2 <= len(entries)
        and not (len(entries) > 1 and all(_is_surely_a_reference(entry) for _number, entry in entries[:2]))
        for entries in lists)


def split_body_bibliography(text: str, meta=None) -> tuple[str, str, dict, int | None]:
    """``_split_at_the_list``, with a later section that holds no entry kept as text."""
    headings = meta.pop("_headings", None) if isinstance(meta, dict) else None
    at = section_below_list(text, headings) if headings else None
    if at is None:
        return _split_at_the_list(text, meta)
    lines = text.split("\n")
    body, biblio, debug, end = _split_at_the_list("\n".join(lines[:at]), meta)
    return body + "\n" + "\n".join(lines[at:]), biblio, debug, end


def _split_at_the_list(text: str, meta=None) -> tuple[str, str, dict, int | None]:
    """Markdown body/bibliography split — no post-biblio bleed detection.

    After the extractor strips ``##`` markers, the ``References`` heading
    is a plain line.  Markdown manuscripts don't have appendices,
    acknowledgments, or prose sections after the reference list that could
    leak into the body, so ``_find_biblio_end_index`` is unnecessary.

    Numbered steps below the list are the exception, in a text that cites by number: they go
    back to the body, where they cannot lend a reference their text or their DOI.

    When a number comes back in any other way, the section holds more than one
    list: the default split then says where the first ends, as in a .txt file.
    It also reads the lists headed "References for Chapter 1".
    """
    if isinstance(meta, dict) and _split_scoped_bibliographies(text) is not None:
        meta["_allow_scoped_bibliographies"] = True
        return default_split_body_bibliography(text, meta=meta)
    body, biblio, debug, _cut_idx = _cut_at_last_biblio_heading(text)
    plain = _with_plain_labels(with_plain_written_labels(biblio))
    if plain != biblio:
        biblio, text = plain, "\n".join([body, debug["heading"], plain])
    below = _entries_below_the_list(biblio) if isinstance(meta, dict) else []
    if _steps_below_the_list(below):
        returned = latex.return_restarted_lists(body, biblio, meta)
        missing = meta.pop("_typed_lists_below", None)
        # A clear reference that the text cites, and that goes on with the numbers, is not given away.
        if missing is not None and not any(
                number in missing and _is_surely_a_reference(entry)
                for entries in below for number, entry in entries):
            meta["_typed_lists_below"] = missing
            return *returned, debug, None
    if _a_number_comes_back(biblio) or _has_bare_labels(biblio):
        return default_split_body_bibliography(text, meta=meta)
    return body, biblio, debug, None


def parse_references(biblio: str, meta=None) -> list[dict]:
    """Markdown reference parsing with explicit bullet-list detection.

    Three parsing paths in priority order:

    1. **Numbered** — ``[1]``, ``1.`` markers (same logic as the default).
    2. **Bullet list** — ``-`` / ``*`` / ``+`` markers → structural split
       at each bullet boundary; one reference per list item.  This path
       fires **before** the author-year heuristic because markdown list
       items are unambiguous reference boundaries.
    3. **Author-year** — heuristic fallback when neither numbered nor
       bullet markers are present.

    The default reads a list of one chapter, one labelled "1 Smith J, ...", and one in
    which a number comes back: it refuses two lists instead of giving two entries the same number.
    """
    text = biblio.strip()
    if not text:
        return []
    one_of_several = isinstance(meta, dict) and meta.get("_preserve_numbered_entry_labels")
    if one_of_several or _a_number_comes_back(text) or _has_bare_labels(text):
        return default_parse_references(biblio, meta=meta)

    numbered = _parse_structured_numbered_references(text)
    if numbered is not None:
        return numbered

    refs: list[dict] = []
    # --- Bullet-list detection (before author-year fallback) ---
    bullet_matches = list(re.finditer(r"(?m)^[ \t]{0,3}[-*+][ \t]+", text))
    if len(bullet_matches) >= 2:
        for i, m in enumerate(bullet_matches):
            start = m.end()
            end = bullet_matches[i + 1].start() if i + 1 < len(bullet_matches) else len(text)
            raw = " ".join(text[start:end].split())
            refs.append(_make_reference(i + 1, raw))
        return _merge_standalone_doi_url(refs)

    # --- Author-year fallback ---
    ay_refs = _split_authoryear_references(text)
    if len(ay_refs) >= 2:
        # No _truncate_bleed — markdown references don't have prose tails.
        for i, raw in enumerate(ay_refs, 1):
            refs.append(_make_reference(i, raw))
        return _merge_standalone_doi_url(refs)
    # Last-resort: one entry per non-empty line.
    lines = [l for l in text.split("\n") if l.strip()]
    for i, line in enumerate(lines, 1):
        refs.append(_make_reference(i, line.strip()))
    return _merge_standalone_doi_url(refs)
