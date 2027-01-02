#!/usr/bin/env python3
# core/parse/extractors/tex_typed_items.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
r"""A reference list typed by hand with ``enumerate``: LaTeX prints its numbers.

They were lost with the markup, so that ``\cite{3}`` was checked against the work that the
order of citation gave it, and the entries were looked for by the names that open them.
"""

from __future__ import annotations

import re

try:
    from core.parse import parser_text
    from core.parse.format_handlers.latex import is_isotope, share_of_references
    from core.parse.parsing_common import _structured_numbered_labels
    from core.parse.reference_list_notices import _is_reference, looks_like_a_source
except ImportError:  # pragma: no cover - standalone execution
    import parser_text
    from format_handlers.latex import is_isotope, share_of_references
    from parsing_common import _structured_numbered_labels
    from reference_list_notices import _is_reference, looks_like_a_source

# What a line says once its commands are gone; an environment can open on the same line.
_LINE_RE = re.compile(r"(?m)^(.*?)(?=\\begin\{|$)")
_NOT_PRINTED_RE = re.compile(
    r"\\(?:label|addcontentsline|setlength|setcounter|addtocounter)\*?(?:\s*\{[^{}]*\})+"
    r"|\\[a-zA-Z]+\*?(?:\[[^\]]*\])?|[{}~]")
_LISTS = "enumerate|compactenum|itemize|compactitem|description|list|trivlist"
_OPTION = r"\[((?:[^\[\]{}]|\{(?:[^{}]|\{[^{}]*\})*\}|\[[^\[\]]*\])*)\]"
_TOKEN_RE = re.compile(
    rf"\\begin\{{(?P<begin>{_LISTS})\*?\}}\s*(?:{_OPTION})?|(?P<end>\\end\{{(?:{_LISTS})\*?\}})"
    rf"|\\(?P<counter>setcounter|addtocounter)\s*\{{enumi\}}\s*\{{(?P<value>[^{{}}]*(?:\{{[^{{}}]*\}})?)\}}"
    rf"|(?P<item>\\item(?![a-zA-Z]))\s*(?:{_OPTION}|(?P<open>\[))?")
_LETTERS_RE = re.compile(r"\\(?:alph|Alph|roman|Roman)\b")
# The same for every list of the document.
_ALL_LETTERS_RE = re.compile(r"\\(?:labelenumi|theenumi|setlist)\b[^\n]*\\(?:alph|Alph|roman|Roman)\b")
_LABEL_RE = re.compile(r"[\s\[($^]*(\d{1,4})[\s\]).:$]*")
_BEFORE_LABEL = r"(?m)^([ \t]*(?:\\(?:noindent|par)\b[ \t]*|\{)*)"
_RAISED_LABEL_RE = re.compile(_BEFORE_LABEL + r"\\textsuperscript\s*\{\s*(\d{1,3})\s*\}")
# "$^{3}$ Smith", or "3. Smith", "[3] Smith" and "(3) Smith".
_PRINTED_LABEL_RE = re.compile(
    _BEFORE_LABEL + r"(?:\$\s*\^\s*\{?\s*(\d{1,3})\s*\}?\s*\$|[\[(]?(\d{1,4})[\]).]+(?=\s))")


def _before_first(options: str | None, last: int | None) -> int | None:
    """The count above the first item; None when the items do not print plain numbers.

    ``last`` is where the enumerate above ended, which "resume" goes on from."""
    options = options or ""
    if _LETTERS_RE.search(options) or re.search(r"\bseries\b|\bresume\*?\s*=", options):
        return None
    start = re.search(r"\bstart\s*=\s*\{?\s*(\S+?)\s*\}?\s*(?:,|$)", options)
    if start:
        return int(start[1]) - 1 if start[1].isdigit() else None
    if re.search(r"\bresume\b", options):
        return last
    # "[(1)]" or "[a)]" of the enumerate package is a sample of the label; "[noitemsep]" is an option.
    sample = options.strip()
    if sample and "=" not in sample and not re.search(r"\d|[^\W\d_]{4}", sample):
        return None
    return 0


def _numbered_lists(text: str, last: int | None = 0) -> tuple[list[tuple[int, int, str | None]], int | None]:
    r"""Each outer list of ``text`` as (start, end, what it prints), None for a list in which an
    item prints no number; and where the last enumerate ended.  ``last``: the same above ``text``."""
    found: list[tuple[int, int, str | None]] = []
    depth = start = 0
    count: int | None = None
    items: list[tuple[int | None, int, int]] = []  # number, start and end of its \item
    for token in _TOKEN_RE.finditer(text):
        if token["begin"]:
            depth += 1
            if depth == 1:
                start, items = token.start(), []
                count = _before_first(token[2], last) if "enum" in token["begin"] else None
        elif depth == 0:
            continue
        elif token["end"]:
            depth -= 1
            if depth:
                continue
            printed = None
            if items and all(number is not None for number, _start, _end in items):
                ends = [item_start for _number, item_start, _end in items[1:]] + [token.start()]
                printed = "".join(
                    # On one line: "2015. Lancet" that opens a line would be a label.
                    f"\n\n{number}. " + " ".join(text[item_end:end].split())
                    for (number, _start, item_end), end in zip(items, ends)) + "\n\n"
            found.append((start, token.end(), printed))
            last = count if "enum" in token["end"] else last
        elif depth > 1:
            continue
        elif token["counter"]:
            value = token["value"].strip()
            count = int(value) if token["counter"] == "setcounter" and value.isdigit() else None
        else:
            typed = token[7]
            number = None
            if typed is not None:
                label = _LABEL_RE.fullmatch(_NOT_PRINTED_RE.sub(" ", typed))
                number = int(label[1]) if label else None
            elif count is not None and not token["open"]:
                count += 1
                number = count
            items.append((number, token.start(), token.end()))
    return found, None if depth else last


def _with_raised_labels(text: str) -> str:
    r"""Type a label \textsuperscript{3} as $^{3}$, which stays raised in the text."""
    labels = list(_RAISED_LABEL_RE.finditer(text))
    typed, end, last = "", 0, 0
    for index, label in enumerate(labels):
        opens = index == 0 or bool(re.search(r"\n[ \t]*\n\Z", text[max(0, label.start() - 80):label.start()]))
        if is_isotope(text, labels, 2, index, last, opens):
            continue
        typed += f"{text[end:label.start()]}{label[1]}$^{{{label[2]}}}$ "
        end, last = label.end(), int(label[2])
    return typed + text[end:]


def _printed_lists(text: str) -> list[tuple[bool, dict[int, str]]]:
    """The lists that ``text`` prints, each with its entries by number, and whether their labels are raised."""
    labels = list(_PRINTED_LABEL_RE.finditer(text))
    numbers = [int(label[2] or label[3]) for label in labels]
    found: list[tuple[bool, dict[int, str]]] = []
    for index, (number, label) in enumerate(zip(numbers, labels)):
        following = numbers[index + 1:index + 2]
        if not found or (number == 1 and following in ([2], [])):
            found.append((bool(label[2]), {}))
        end = labels[index + 1].start() if following else len(text)
        entry = re.split(r"\n[ \t]*\n", text[label.end():end].strip(), maxsplit=1)[0]
        found[-1][1].setdefault(number, " ".join(_NOT_PRINTED_RE.sub(" ", entry).split()))
    return found


def _compete(before: str, after: str, cited: set[int]) -> bool:
    """Whether the numbers given to ``before`` make two lists of what was read as one.

    Two lists that print the same number stop the document, or one is taken for notes.  That is right
    when the text cites this number, and nothing else can tell which list it means: not when a list
    typed with its numbers stands below items that read less like references."""
    typed = [next(iter(entries.values())) for raised, entries in _printed_lists(before) if not raised]
    lists = [(next(iter(entries.values())) in typed, entries) for _raised, entries in _printed_lists(after)]
    for index, (was_typed, entries) in enumerate(lists):
        works = list(entries.values())
        if not (any(map(_is_reference, works)) or 2 * sum(map(looks_like_a_source, works)) >= len(works)):
            continue  # steps
        for above_was_typed, above in lists[:index]:
            shared = above.keys() & entries.keys()
            if shared and not (was_typed and above_was_typed) and (not shared & cited or (
                    was_typed and share_of_references(above.values()) < share_of_references(works))):
                return True
    return False


def _with_two_raised_lists_typed(text: str, cited: set[int]) -> str:
    r"""Type "$^{3}$ Smith" as "3. Smith" in two lists of references that both print a ``cited`` number.

    So they are told, or stop the document, as two lists typed "1. ..." do.  Read as one list, their
    entries would get numbers that neither prints."""
    labels: list[re.Match] = []
    raised = [label for label in _PRINTED_LABEL_RE.finditer(text) if label[2]]
    for index, label in enumerate(raised):
        opens = index == 0 or bool(re.search(r"\n[ \t]*\n\Z", text[max(0, label.start() - 80):label.start()]))
        if not is_isotope(text, raised, 2, index, int(labels[-1][2]) if labels else 0, opens):
            labels.append(label)
    numbers = [int(label[2]) for label in labels]
    first = numbers.index(1, 1) if 1 in numbers[1:] else len(numbers)
    second = numbers[first:]
    if numbers[:first] != list(range(1, first + 1)) or second != list(range(1, len(second) + 1)) or (
            not cited & set(numbers[:first]) & set(second)):
        return text
    ends = [label.start() for label in labels[1:]] + [len(text)]
    entries = [text[label.end():end].strip() for label, end in zip(labels, ends)]
    if not share_of_references(entries[:first]) or not share_of_references(entries[first:]):
        return text  # notes
    for label in reversed(labels):
        text = f"{text[:label.start()]}{label[1]}{label[2]}. {text[label.end():].lstrip(' ')}"
    return text


def number_items(body: str, source: str, cited: set[int]) -> str:
    r"""Type "3. " in the place of each \item that prints 3, in the lists below a references heading.

    Only where the first of them stands right below the heading: with words in between, the
    references are typed without numbers, and a list further down holds steps.  ``source`` is the
    whole document: its preamble can turn the numbers into letters.  Nothing changes when the
    numbers would give two lists to a text that cites none of those that both print (``cited``)."""
    letters = _ALL_LETTERS_RE.search(source)
    heading_re = parser_text.bibliography_heading_re()
    headings = [line for line in _LINE_RE.finditer(body) if heading_re.fullmatch(
        " ".join(_NOT_PRINTED_RE.sub(" ", line[1]).split()).lower().rstrip(":."))]
    numbered = body
    before, after = [], []
    for heading, end in reversed(list(zip(headings, [h.start() for h in headings[1:]] + [len(body)]))):
        old = body[heading.end():end]
        text = _with_two_raised_lists_typed(_with_raised_labels(old), cited)
        # "resume" goes on from the enumerate above, which can stand in the text.
        above = _numbered_lists(body[:heading.end()])[1] if re.search(r"\bresume\b", text) else 0
        lists = [] if letters else _numbered_lists(text, above)[0]
        # A short list from 21 on: the reader takes "21." for a part of the entry.
        if not _structured_numbered_labels("".join(printed or "" for _start, _end, printed in lists)):
            lists = []
        if lists and lists[0][2] is not None and not re.search(
                r"[^\W\d_]{3}", _NOT_PRINTED_RE.sub(" ", re.sub(r"\\begin\{[^{}]*\}", " ", text[:lists[0][0]]))):
            for start, stop, printed in reversed(lists):
                if printed is not None:
                    text = text[:start] + printed + text[stop:]
        numbered = numbered[:heading.end()] + text + numbered[end:]
        before.insert(0, old)
        after.insert(0, text)
    return body if _compete("\n\n".join(before), "\n\n".join(after), cited) else numbered
