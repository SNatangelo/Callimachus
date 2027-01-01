#!/usr/bin/env python3
# core/parse/extractors/tex_typed_citations.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
r"""Citation numbers typed by hand, "[1]" or "[4-6]", in a project without a citation command.

A number in brackets is a formula as often as a citation, so it is read only where the project
cites by no command at all, the numbered list of references exists and holds the number, and the
brackets stand in running text.  What may be something else (a label, an interval, an index, an
affiliation mark) stays masked, and the "possible citations left out" notice counts it.
"""

from __future__ import annotations

import re
from pathlib import Path

try:
    from core.parse.extractors.tex_typed_keys import _printed_numbers
    from core.parse.format_handlers.latex import parse_references, split_body_bibliography
    from core.parse.parser_text import PROTECTED_ABBREVIATIONS
    from core.parse.sentence_segmentation import _PAR_STRUCTURE_RE
    from core.parse.word_lists import PARSE_LISTS, any_of, word_list
except ImportError:  # pragma: no cover - standalone execution
    from tex_typed_keys import _printed_numbers
    from format_handlers.latex import parse_references, split_body_bibliography
    from parser_text import PROTECTED_ABBREVIATIONS
    from sentence_segmentation import _PAR_STRUCTURE_RE
    from word_lists import PARSE_LISTS, any_of, word_list

_OPEN, _CLOSE, _LEFT_OPEN, _LEFT_CLOSE = "\ue002", "\ue003", "\ue004", "\ue005"
_MARKED_RE = re.compile("([\ue002\ue004])([^\ue003\ue005]*)[\ue003\ue005]")
_OPTION_RE = re.compile(r"[ \t]*\[[^\]\n]*\]")
_LANGUAGE_RE = re.compile(r"[ \t]*\{[^{}\n]*\}")
_BRACE_OR_BLANK_RE = re.compile(r"\\.|[{}]|\n[ \t]*\n", re.DOTALL)
_TOKEN_RE = re.compile(
    r"\\begin\{(?P<begin>[^{}]*)\}|\\end\{(?P<end>[^{}]*)\}"
    r"|(?P<math_open>\\[\[(])|(?P<math_close>\\[\])])"
    r"|(?P<command>\\(?:[A-Za-z@]+\*?|\\\*?))|(?P<escaped>\\.)"
    r"|(?P<dollar>\$\$?)|(?P<brace>\{)|(?P<unbrace>\})"
    r"|\[(?P<numbers>\s*\d[\d\s,;\u2013\u2014-]*)\]"
    r"|(?P<bracket>\[)|(?P<unbracket>\])|(?P<space>\s+)|(?P<text>.)", re.DOTALL)
# What ends a clause, other bracketed numbers aside.
_CLAUSE_END_RE = re.compile(
    r"(?:[ \t~]*\n?[ \t~]*\[[\d \t,;\u2013\u2014-]*\])*[ \t~]*(?:\Z|[.,;:!?)\]}\"]|---|''|\n[ \t]*\n"
    r"|\n?[ \t]*(?:\\\\|\\(?:end|item|section|subsection|subsubsection|paragraph|par|footnote|label)(?![A-Za-z])))")
_TEXT_AFTER_RE = re.compile(
    r"(?:[ \t~]|\\[ ,;])*\n?[ \t~]*(?:[^\W\d_]|\$|\\(?!(?:end|item|section|subsection|paragraph|par"
    r"|footnote|label)(?![A-Za-z]))[A-Za-z(])")
_AFTER_A_HEADING_RE = re.compile(
    r"\\(?:\\|item|noindent|par|maketitle|(?:begin|end)\{[^{}]*\}|(?:(?:sub)*section|paragraph)\*?\{[^{}]*\})\Z")
_BREAK_RE = re.compile(
    r"\n[ \t]*\n|\\\\|\\(?P<edge>begin|end)\{(?P<name>[^{}]*)\}|\\(?:maketitle|par)(?![A-Za-z])"
    r"|\\(?:part|chapter|(?:sub)*section|paragraph)\*?(?:\[[^\]\n]*\])?\{[^{}]*\}")
_ARGUMENT_AFTER_RE = re.compile(r"[ \t]*[{=]")  # "\renewcommand{\x} [3] {y}"
_SENTENCE_END_RE = re.compile(r"[.!?][\"'\u2019\u201d)}]*(?=[\s~]+[A-Z\\])|\n[ \t]*\n")


class _Rules:
    """The lists of ``config/latex_typed_citations.json`` and the patterns made of them."""

    def __init__(self, folder: Path = PARSE_LISTS) -> None:
        # Code and addresses, where a "$" or a "[1]" is a character like any other.
        environments = any_of(word_list("latex_typed_citations", "code_environments", folder))
        commands = any_of(word_list("latex_typed_citations", "code_commands", folder))
        self.code = re.compile(
            rf"\\begin\{{(?P<environment>{environments})\}}|\\(?P<command>{commands})(?![A-Za-z@])\*?")
        # Any command named after citing, known or not: \nocite, \upcite, \citeauthor, a \citestyle too.
        parts = any_of(word_list("latex_typed_citations", "citing_name_parts", folder))
        others = any_of(word_list("latex_typed_citations", "citing_commands", folder))
        self.citing = re.compile(rf"\\(?:[A-Za-z@]*(?:{parts})[A-Za-z@]*|(?:{others})(?![A-Za-z]))")
        # Files that are not inlined, so that nothing says what they cite.
        inputs = any_of(word_list("latex_typed_citations", "other_input_commands", folder))
        self.other_input = re.compile(rf"\\(?:{inputs})\*?\s*\{{")
        front = any_of(word_list("latex_typed_citations", "front_matter_commands", folder))
        self.front = re.compile(rf"\\(?:{front})(?![A-Za-z])")
        self.delimiter = frozenset(word_list("latex_typed_citations", "delimiter_commands", folder))
        self.language = frozenset(word_list("latex_typed_citations", "language_commands", folder))
        self.math = frozenset(word_list("latex_typed_citations", "math_environments", folder))
        self.centred = frozenset(word_list("latex_typed_citations", "centred_environments", folder))
        self.prose_environments = frozenset(word_list("latex_typed_citations", "prose_environments", folder))
        self.prose_commands = frozenset(word_list("latex_typed_citations", "prose_commands", folder))
        self.abbreviations = (*PROTECTED_ABBREVIATIONS,
                              *word_list("latex_typed_citations", "abbreviations", folder))
        # What says that the pair or range right after it is an interval or a scale: "ranged over [4, 6]".
        words = any_of(word_list("latex_typed_citations", "interval_words", folder))
        linking = any_of(word_list("latex_typed_citations", "interval_linking_words", folder))
        self.interval = re.compile(
            rf"(?i)(?<![\w-])(?:{words})(?:[\s~]+(?:{linking})){{0,2}}[\s~]*[:=]?[\s~]*\Z")
        joiners = any_of(word_list("latex_typed_citations", "item_joiners", folder))
        self.joined = re.compile(rf"(?i)(?:[,;]|(?<![\w-])(?:{joiners}))[\s~]*\Z")

    def is_math(self, environment: str) -> bool:
        return environment.removesuffix("*") in self.math


_RULES = _Rules()  # read at start: a broken list stops the program


def _cites_by_command(text: str, body: str, macros: list) -> bool:
    rules = _RULES
    if rules.citing.search(text) or rules.other_input.search(text):
        return True
    # A macro of a .sty or .cls that cites under another name.
    names = [name for name, _nargs, definition in macros if rules.citing.search(definition)]
    return any(re.search(rf"\\{re.escape(name)}(?![A-Za-z@])", body) for name in names)


def _opens_a_formula(body: str, macros: list) -> bool:
    r"""Whether ``body`` uses a macro that opens what it does not close: "\be" for an equation."""
    for name, _nargs, definition in macros:
        unclosed = (definition.count("\\begin{") != definition.count("\\end{")
                    or definition.count("\\[") != definition.count("\\]")
                    or definition.count("\\(") != definition.count("\\)")
                    or len(re.findall(r"(?<!\\)\$", definition)) % 2)
        if unclosed and re.search(rf"\\{re.escape(name)}(?![A-Za-z@])", body):
            return True
    return False


def _code_end(text: str, start: re.Match) -> int | None:
    """Where the code or address that ``start`` opens ends; None when it does not close."""
    if start["environment"]:
        closing = f"\\end{{{start['environment']}}}"
        found = text.find(closing, start.end())
        return None if found < 0 else found + len(closing)
    name, at = start["command"], start.end()
    option = _OPTION_RE.match(text, at)
    at = option.end() if option else at
    if name in _RULES.language:
        language = _LANGUAGE_RE.match(text, at)
        at = language.end() if language else at
    if text[at:at + 1] == "{":
        depth = 0
        for mark in _BRACE_OR_BLANK_RE.finditer(text, at):
            if mark[0].startswith("\n"):
                return None
            depth += {"{": 1, "}": -1}.get(mark[0], 0)
            if not depth:
                return mark.end()
        return None
    delimiter = text[at:at + 1]
    if name not in _RULES.delimiter or not delimiter or delimiter.isspace() \
            or delimiter.isalpha() or delimiter in "}]\\":
        return start.end()
    newline = text.find("\n", at + 1)
    found = text.find(delimiter, at + 1, len(text) if newline < 0 else newline)
    return None if found < 0 else found + 1


def _without_code(text: str) -> str | None:
    """``text`` with its code and addresses blanked, place for place; None when one does not close."""
    pieces, done = [], 0
    for start in _RULES.code.finditer(text):
        if start.start() < done:
            continue
        end = _code_end(text, start)
        if end is None:
            return None
        pieces += [text[done:start.start()], re.sub(r"[^\n]", "^", text[start.start():end])]
        done = end
    return "".join([*pieces, text[done:]])


def _dollars_pair(text: str) -> bool:
    """A formula ends in its paragraph, so an odd "$" there means the pairs cannot be told."""
    return all(re.sub(r"\\.", "", paragraph).count("$") % 2 == 0
               for paragraph in re.split(r"\n[ \t]*\n", text))


def _is_running(piece: str) -> bool:
    """A sentence or more of text: affiliation and author lines neither end nor run like one."""
    text = piece.strip()
    if "@" in text or _RULES.front.match(text):
        return False
    text = re.sub(r"\[[\d \t,;\u2013-]*\]|\\[A-Za-z]+\*?", " ", text).rstrip(" \t\n~}'\")")
    words = len(re.findall(r"[^\W\d_]{2,}", text))
    if text.endswith((".", "!", "?", ":")):
        return words >= 3
    return words >= 15 and bool(re.search(r"[a-z] *[.!?]\s", text))


def _prose_start(code: str) -> int:
    """Where the first running paragraph begins: above it stand titles, authors and affiliations."""
    at = centred = 0
    for mark in [*_BREAK_RE.finditer(code), None]:
        if not centred and _is_running(code[at:mark.start() if mark else len(code)]):
            return at
        if mark:
            if mark["name"] in _RULES.centred:
                centred += 1 if mark["edge"] == "begin" else -1
            at = mark.end()
    return len(code)


def _abbreviated(text: str) -> bool:
    """Whether the lower-case ``text`` ends with an abbreviation, whose stop ends no sentence."""
    return any(text.endswith(short) and not text[:-len(short)][-1:].isalpha() for short in _RULES.abbreviations)


def _opens_an_item(lead: str) -> bool:
    """Whether what follows ``lead`` begins a sentence, or what a colon or a semicolon announces."""
    text = lead.rstrip()
    if text.endswith("~") or (text.endswith("\\") and not text.endswith("\\\\")):
        return False  # a tie joins the number to the word before: "al.\ [1]"
    if not text or re.search(r"\n[ \t]*\n\s*\Z", lead) or _AFTER_A_HEADING_RE.search(text):
        return True
    text = text.rstrip("\"'\u2019\u201d)}").lower()
    if text.endswith((":", ";")):
        return True
    return text.endswith((".", "!", "?")) and not _abbreviated(text)


def _next_item(code: str, token: re.Match, item: tuple[int, int] | None) -> tuple[bool, tuple[int, int] | None]:
    r"""Whether ``token`` is a further label of an announced list, and what the list expects next.

    "were: [1] age, [2] stroke, and [3] consent": after the label that a colon or a semicolon
    announces, n+1 of the same sentence is a label too when it opens its item the same way.
    ``item`` is (the next label, where the last one ends)."""
    text = token["numbers"].strip()
    if not text.isdigit() or not _TEXT_AFTER_RE.match(code, token.end()):
        return False, item
    number, lead = int(text), code[max(0, token.start() - 300):token.start()]
    further = False
    if item and number == item[0] and _RULES.joined.search(lead):
        between = code[item[1]:token.start()]
        further = all(_abbreviated(between[:end.end()].lower()) for end in _SENTENCE_END_RE.finditer(between))
    announced = lead.rstrip().rstrip("\"'\u2019\u201d)}").endswith((":", ";"))
    return further, (number + 1, token.end()) if further or announced else item


def _is_a_citation(code: str, token: re.Match, prose_start: int) -> bool:
    """Whether a group in running text is clearly a citation, not a label or an interval."""
    lead = code[max(0, token.start() - 300):token.start()]
    spaced = re.sub(r"~|\\[ ,;]", " ", lead)
    if token.start() < prose_start or _PAR_STRUCTURE_RE.search(spaced):
        return False
    if _opens_an_item(lead) and _TEXT_AFTER_RE.match(code, token.end()):
        return False
    pair = re.fullmatch(r"\s*(\d+)\s*(?:[,;]|[-\u2013\u2014]{1,3})\s*(\d+)\s*", token["numbers"])
    if not (pair and int(pair[1]) < int(pair[2])):
        return True
    return bool(_CLAUSE_END_RE.match(code, token.end())) and not _RULES.interval.search(spaced)


def _bracket_groups(code: str, theorems: set[str]) -> list[tuple[re.Match, bool]]:
    r"""The bracketed numbers of ``code`` that may cite, each with whether it clearly does.

    Left out altogether: formulas, the option of a command ("\item[1]", "\begin{enumerate} [1]")
    and indices ("a[1]", "arr[2]").  None at all when formulas, braces and environments do not
    close, or a formula crosses a brace: then nothing is certain."""
    found: list[tuple[re.Match, bool]] = []
    rules = _RULES
    prose = rules.prose_environments | theorems
    environments: list[str] = []
    braces: list[str | None] = []  # the command that owns each
    foreign = formulas = 0  # open environments and braces that are not prose; open math environments
    math = ""  # the token that opened the formula
    depth = 0  # the braces open around it
    last = ""  # the last token but space: "command", "group", "cited" or the character
    owner: str | None = None  # the command whose arguments are being read
    options: list[str | None] = []  # owners of the open "[" of options
    spaced = verdict = False
    item: tuple[int, int] | None = None
    prose_start = _prose_start(code)
    for token in _TOKEN_RE.finditer(code):
        kind = token.lastgroup
        if kind == "space":
            spaced = True
            continue
        current = ""
        if kind == "begin":
            environments.append(token["begin"])
            foreign += token["begin"] not in prose
            formulas += rules.is_math(token["begin"])
            owner, current = "begin", "command"  # "{cc}" after it is no prose
        elif kind == "end":
            if not environments or environments.pop() != token["end"]:
                return []
            foreign -= token["end"] not in prose
            formulas -= rules.is_math(token["end"])
            owner, current = None, "command"
        elif kind == "math_open" and not math:
            math, depth = token[0], len(braces)
        elif kind == "math_close":
            if math != {"\\]": "\\[", "\\)": "\\("}[token[0]] or depth != len(braces):
                return []
            math, current = "", "group"
        elif kind == "dollar":
            if not math:
                math, depth = token[0], len(braces)
            elif math == token[0]:
                if depth != len(braces):
                    return []
                math, current = "", "text"
        elif kind == "command":
            name = token[0][1:].rstrip("*")
            owner, current = name, "command"
        elif kind == "brace":
            opens_argument = last == "command" or (last == "group" and not spaced)
            braces.append(owner if opens_argument else None)
            foreign += braces[-1] is not None and braces[-1] not in rules.prose_commands
        elif kind == "unbrace":
            if not braces or (math and len(braces) <= depth):
                return []
            owner = braces.pop()
            foreign -= owner is not None and owner not in rules.prose_commands
            current = "group" if owner is None or owner in rules.prose_commands else "command"
        elif kind == "bracket":
            options.append(owner if last == "command" or (last == "group" and not spaced) else None)
        elif kind == "unbracket":
            if options:
                opened = options.pop()
                if opened is not None:
                    owner, current = opened, "group"
        elif kind == "numbers":
            start = token.start()
            glued = code[start - 1:start]
            word = re.search(r"\w*\Z", code[max(0, start - 40):start])[0]
            adjacent = glued == "]" and last == "cited"
            option = last == "command" and (not spaced or owner in ("\\", "item", "begin"))
            if math or formulas or option or _ARGUMENT_AFTER_RE.match(code, token.end()):
                pass
            elif glued and (glued.isalnum() or glued in "_^\\*{})]") and not adjacent:
                # "Smith[1]" and "adults[1]." may cite; "x[1]" and "arr[2] of" are indices.
                array = glued in "_^\\*" or (word and not (word.isalpha() and len(word) > 1))
                if not array and (word[:1].isupper() or _CLAUSE_END_RE.match(code, token.end())):
                    found.append((token, False))
                    current, verdict = "cited", False
            else:
                if not adjacent:
                    further, item = _next_item(code, token, item)
                    verdict = (last != "command" and not foreign and not further  # "\\foo{a} [3]" may be its option
                               and _is_a_citation(code, token, prose_start))
                found.append((token, verdict))
                current = "cited"
        last = current or token[0][-1]
        spaced = False
    return [] if math or braces or environments else found


def _within(group: str, listed: set[int]) -> bool:
    """Whether every number of "1, 4-6" is one that the list prints."""
    for part in re.split(r"[,;]", group):
        ends = re.fullmatch(r"\s*(\d{1,3})(?:\s*[-\u2013\u2014]{1,3}\s*(\d{1,3}))?\s*", part)
        if not ends:
            return False
        first, last = int(ends[1]), int(ends[2] or ends[1])
        if last < first or any(number not in listed for number in range(first, last + 1)):
            return False
    return True


def _bibitem_numbers(blocks: list[str], entries: int) -> set[int]:
    r"""The numbers that one ``thebibliography`` prints; none when its labels are not 1, 2, 3."""
    if len(blocks) != 1 or "enumiv" in blocks[0]:
        return set()
    items = re.findall(r"\\bibitem(?![A-Za-z])\s*(\[)?((?(1)[^\]]*))", blocks[0])
    if len(items) != entries or any(
            bracket and label.strip() != str(place) for place, (bracket, label) in enumerate(items, 1)):
        return set()
    return set(range(1, entries + 1))


def _typed_list_numbers(biblio: str) -> set[int]:
    """The numbers of a list typed by hand, when each entry prints the number the parser gives it."""
    references = parse_references(biblio)
    printed = _printed_numbers(biblio, references)
    numbers = {number for number, ref_number in printed if number == ref_number}
    return numbers if len(numbers) == len(references) else set()


def _unmarked(lines: list[str], cut: int | None, left: list[str]) -> str:
    """The rendered text with read numbers in brackets, the others masked and noted in ``left``."""
    for index, line in enumerate(lines):
        pieces, done = [], 0
        below = cut is not None and index >= cut
        for found in _MARKED_RE.finditer(line):
            read = found[1] == _OPEN and not below
            pieces += [line[done:found.start()], f"[{found[2]}]" if read else f"\u27e6{found[2]}\u27e7"]
            done = found.end()
            if not read and not (below and not line[:found.start()].strip()):  # the list's own labels
                around = line[max(0, found.start() - 40):found.end() + 40]
                around = re.sub("[\ue002-\ue005]", "", _MARKED_RE.sub(lambda m: f"[{m[2]}]", around))
                left.append(f"typed [{found[2]}]: {' '.join(around.split())}")
        lines[index] = "".join([*pieces, line[done:]])
    return "\n".join(lines)


def read_typed_citations(out: str, body: str, *, render, project, macros: list, bib_source: str | None,
                         blocks: list[str], entries: int, meta: dict) -> str:
    """``out``, the text of a body without citation commands, with its typed citations unmasked.

    ``render(body)`` writes the text, ``project()`` gives every source file of the document.
    A typed list stays in ``out``: only what stands above its heading is read.  When some numbers
    are read, ``meta["possible_citations"]`` quotes the others that are within the list."""
    cut = None
    try:
        if bib_source == "thebibliography":
            listed = _bibitem_numbers(blocks, entries)
        elif bib_source is None:
            _body, biblio, debug, _end = split_body_bibliography(out, meta={"bib_source": None})
            cut = debug.get("cut_line_index")
            listed = _typed_list_numbers(biblio) if cut is not None else set()
        else:
            listed = set()
        if not listed:
            return out
        source = project()
        text, code = _without_code(source), _without_code(body)
        if (text is None or code is None or not _dollars_pair(text) or not _dollars_pair(code)
                or _cites_by_command(text, body, macros) or _opens_a_formula(body, macros)):
            return out
        theorems = set(re.findall(r"\\newtheorem\*?\s*\{([^{}]+)\}", source))
        pieces, done, any_read = [], 0, False
        for group, read in _bracket_groups(code, theorems):
            if not _within(group["numbers"], listed):
                continue
            opened, closed = (_OPEN, _CLOSE) if read else (_LEFT_OPEN, _LEFT_CLOSE)
            pieces += [body[done:group.start()], opened, group["numbers"], closed]
            done, any_read = group.end(), any_read or read
        if not any_read:  # the coverage notice speaks
            return out
        left: list[str] = []
        read = _unmarked(render("".join([*pieces, body[done:]])).split("\n"), cut, left)
        if cut is not None and split_body_bibliography(read, meta={"bib_source": None})[1] != biblio:
            return out
        if left:
            meta["possible_citations"] = left
        return read
    except ValueError:  # a list the parser refuses is refused by the parser
        return out
