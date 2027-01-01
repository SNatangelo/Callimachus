#!/usr/bin/env python3
# core/parse/sentence_segmentation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Default sentence segmentation of manuscript body text."""

import re

try:
    import core.parse.parser_text as parser_text
    from core.parse.raised_style import reads_new
except ImportError:  # direct execution fallback
    import parser_text
    from raised_style import reads_new

if __package__:
    from .provenance.sentences import SegmentedSentences, _lineage_for_sentences
else:  # direct execution: match parsing_common's class identity
    from provenance.sentences import SegmentedSentences, _lineage_for_sentences

try:
    from core.parse.layout.isolation import (
        _isolate_layout_lines,
    )
except ImportError:  # direct execution fallback
    from layout.isolation import (
        _isolate_layout_lines,
    )
try:
    from core.parse.ranges import (
        RANGE_DASHES,
    )
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from ranges import (
        RANGE_DASHES,
    )
    from word_lists import any_of, word_list


# A "(n)" right after one of these words is a structural cross-reference
# (equation/figure/table number), never a bibliography citation.
_PAR_STRUCTURE_RE = re.compile(
    rf"\b(?:{any_of(word_list('number_words', 'labels_before_a_number_in_brackets'))})\s*\.?\s*$",
    re.IGNORECASE,
)
_FORMULA_FUNCTION_RE = re.compile(
    rf"\b(?:{any_of(word_list('number_words', 'functions_in_formulas'))})\b", re.IGNORECASE)


def _par_in_equation_context(lead: str) -> bool:
    """True when '(n)' directly follows an equation: 'E = mc2 (1)'.
    A relational operator shortly before the marker, with no clause punctuation
    in between, marks the parenthesised number as an equation label."""
    tail = lead[-40:]
    idx = max(tail.rfind(op) for op in "=≈≤≥")
    if idx == -1:
        return False
    return not re.search(r"[,.;:!?)]", tail[idx + 1:])


def _brk_in_formula_context(sentence: str, start: int) -> bool:
    """True when '[n]' is attached to a multi-letter identifier in formula context.

    The AND gate requires BOTH:
    1. A multi-letter identifier adjacent to the bracket (zero spaces), OR a
       closing parenthesis right before the bracket; AND
    2. Mathematical operators, function names, or subscripts in the ~60-char
       window around the bracket (before AND after — formula context often
       follows the indexed expression, e.g. ``head[1] + bias``).

    A single signal alone (e.g. ``model[1]`` without formula context, or ``=``
    followed by ``transformer [1]`` with a space) is NOT enough.  This mirrors
    ``_par_in_equation_context`` for the bracket citation style.

    An operator BEHIND the marker only counts when it applies to the marked
    expression — "head[1] + bias" — and clause punctuation says it does not:
    "RAxML v8⁴², considering a GTR + G4 model" is a sentence that happens to
    contain a plus sign, and the comma is where the formula would have to end.
    Same reading as ``_par_in_equation_context`` makes on the other side.
    """
    end_pos = min(len(sentence), start + 60)
    window_before = sentence[max(0, start - 60):start]
    window_after = sentence[start:end_pos]
    # The marker is not its own context: its sentinel form carries a ':'.
    tail = re.sub(rf"^⟦SUP:[\d,{RANGE_DASHES}]+⟧", "", window_after)
    op_after = re.search(r"[=+÷×⋅∑]", tail)
    has_formula = bool(
        re.search(r"[=+÷×⋅∑]", window_before)
        or (op_after and not re.search(r"[,;:!?]", tail[:op_after.start()]))
        or _FORMULA_FUNCTION_RE.search(window_before + " " + window_after)
        or re.search(r"\b[a-zA-Z]_\{?\d", window_before)
        or re.search(r"\b[a-zA-Z]_\{?\d", window_after)
    )
    if not has_formula:
        return False
    before = sentence[:start]
    # Closing-paren right before bracket:  f(x)[i], Softmax(x)[1]
    if before.rstrip().endswith(")"):
        return True
    # Multi-letter identifier adjacent to bracket: head[1], W_O[1]
    mb = re.search(r"([A-Za-z_][A-Za-z0-9_]*)$", before)
    if not mb:
        return False
    return len(mb.group(1)) > 1


# An initial ("J.", "M. A.") that opens a name running to a YEAR — see
# default_segment_sentences, where those periods are protected from the split.
#
# The year is the discriminator, and there is no other: "J. Smith and K. Jones (2020)"
# and "the answer is A. The next question" are the same shape — a capital, a period, a
# space, a capital — and only one of them is a citation.  So the lookahead walks what
# follows (surnames, further initials, "and"/"&", a co-author run) and protects the
# initial ONLY where that walk reaches a year.  Prose keeps its sentence ends; a
# citation keeps its first author.
_INITIAL_IN_CITE_RE = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9])((?:[A-ZÀ-Þ]\.\s*)+)"
    r"(?=(?:[A-ZÀ-Þ]\.\s*|[A-ZÀ-Þ][\w'’‐-]*[\s,]*|(?:and|&|e)\s+){0,8}"
    r"\(?(?:19|20)\d{2})")


# A run of two or more initials before a capitalised surname ("D. R. Cox") is a
# name whatever follows; one initial ("A. Vaswani") is a name only when the surname
# is followed by "et al." or a citation marker AND the initial sits where a name
# can start (_initial_has_name_context).  "vitamin D. The next ..." has neither, so
# it keeps its sentence end.  The word after the initial(s) must not be a common
# sentence opener: "... approved in the U.S. The trial enrolled 300 patients [1]."
# and "... deficient in vitamin D. Studies [3, 4] have shown ..." end a sentence.
_OPENER_WORDS = any_of(word_list("manuscript_words", "sentence_openers_after_initials"))
_SENTENCE_OPENER = rf"(?!(?:{_OPENER_WORDS})\b)"
_INITIAL_RUN_RE = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9])((?:[A-ZÀ-Þ]\.\s*){2,})(?="
    + _SENTENCE_OPENER + r"[A-ZÀ-Þ][a-zà-ÿ'’-]{2,})")
_INITIAL_ET_AL_RE = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9])([A-ZÀ-Þ]\.)(?=\s+" + _SENTENCE_OPENER + r"[A-ZÀ-Þ][\w'’-]+"
    r"(?:\s+et\s+al|\s*\[\d|\s*⟦SUP:))")
# An opener word is also a real surname ("S. H. An et al. [3]", "J. In [4]"): when
# it is followed directly by "et al." or a citation marker, and the initials sit
# where a name can start, the initials are protected.  "... vitamin D. Studies [3]"
# has no name context before the initial, so it keeps its sentence end.
#
# One initial before an opener word and a bare marker is NOT enough ("... domain A to
# B. In [4], the authors ...", "hepatitis B and C. As [7] shows"): it needs two or
# more initials, or "et al.", or a byline ("reported by J. In [4]"), or the word "An":
# no sentence opens with "An [3]", so "J. An [3]" / "S. An [3] showed" is a surname.
_INITIAL_OPENER_SURNAME_RE = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9])((?:[A-ZÀ-Þ]\.\s*)+)"
    r"(?=(?P<word>" + _OPENER_WORDS + r")(?P<after>\s+et\s+al|\s*\[\d|\s*⟦SUP:))")
# What may precede a name: the text start, a sentence end/newline, a comma or
# bracket, "by"/"of"/"and"/"with"/"to"/"from"/"&", or another initial.
_NAME_CONTEXT_RE = re.compile(
    r"(?:^|[.!?,;(\[\n]|\b(?:by|of|and|with|to|from)|&)\s*$", re.IGNORECASE)


def _initial_has_name_context(text: str, start: int) -> bool:
    return bool(_NAME_CONTEXT_RE.search(text[:start]))


def _protect_opener_surname(m) -> str:
    """The initials of "S. H. An et al. [3]" / "by J. In [4]" with their periods
    protected, or the match unchanged when it is not a name."""
    initials = m.group(1)
    if not _initial_has_name_context(m.string, m.start()):
        return m.group(0)
    lone = initials.count(".") < 2
    if lone and not (m.group("after").lstrip().startswith("et")
                     or m.group("word") == "An"
                     or re.search(r"\bby\s*$", m.string[:m.start()], re.IGNORECASE)):
        return m.group(0)
    return initials.replace(".", "․") + m.group(0)[len(initials):]


# Only at the start of a block (the text start or after a blank line): _isolate_layout_lines
# puts a blank line before every numbered heading and list item it isolates, while the
# "12." of a wrapped continuation ("... at week\n12. Response rates ...", "... in
# Table\n2. The hazard ratio ...") has none, and ends its sentence.
_LINE_NUMBER_RE = re.compile(
    r"((?:\A\s*|\n[ \t]*\n)[ \t]*\d{1,2})\.(?=[ \t]+[A-ZÀ-Þ])")

# A completed sentence whose citation marker sits AFTER the full stop
# ("...lung cancer.¹ We therefore ..." - AMA, NEJM, Lancet, Nature): the marker
# stays with the sentence it closes and the boundary falls after it.  Only a marker
# glued to the period counts; "cancer. [1] We" keeps the historical handling.
_MARKER_AFTER_STOP_RE = re.compile(
    rf"([.!?](?:⟦SUP:[\d,{RANGE_DASHES}]+⟧|\[\d{{1,3}}(?:\s*[,{RANGE_DASHES}]\s*\d{{1,3}})*\])"
    rf"(?:\s?(?:⟦SUP:[\d,{RANGE_DASHES}]+⟧|\[\d{{1,3}}(?:\s*[,{RANGE_DASHES}]\s*\d{{1,3}})*\]))*)"
    r"[ \t]+(?=[A-ZÀ-ſ\"'(])")
# "p53", "mRNA", "miR-21" open a sentence too; a plain lowercase word does not, nor a number
# ("Trans.⁴ 12 of the society", "equiv.⁴ 5-fold").  Only after a lowercase word of five
# letters or more, or no word: anything else may be an abbreviation the sentence goes on from.
_NAME_AFTER_STOP_RE = re.compile(
    rf"((?:(?<=[a-zà-ÿ]{{5}})|(?<![^\W\d_]))[.!?](?:⟦SUP:[\d,{RANGE_DASHES}]+⟧\s?)*⟦SUP:[\d,{RANGE_DASHES}]+⟧)"
    r"[ \t]+(?=[a-z]+[A-Z0-9])")
# A sentence that is one parenthesis, "(Table 2 shows the details.) Toxicity ...".
_PARENTHESIS_SENTENCE_RE = re.compile(
    r"((?:\A|\n|[.!?][ \t])[ \t]*\([A-Z][^()\n]*[a-z]{2}\.\))[ \t]+(?=[A-Z])")


# Protected abbreviations that may also close a sentence (the unit abbreviations
# h, hr, s, wk, mo, yr, mg, ml, kg are not protected at all, so they already split).
_SENTENCE_FINAL_ABBREVIATIONS = frozenset(
    word_list("manuscript_words", "abbreviations_that_may_end_a_sentence"))


def _abbreviation_ends_sentence(m, abbr: str) -> bool:
    """True when the matched abbreviation closes its sentence ("... for 30 min. The
    supernatant ...", "... diarrhoea, etc. These events ...").

    "etc." in any case and a lowercase "min."/"sec." qualify, and only before a common
    sentence opener; "Sec. A [3]" and "Min. Sci." keep their protection."""
    if abbr not in _SENTENCE_FINAL_ABBREVIATIONS:
        return False
    if m.group(0) != abbr and not (abbr == "etc." and m.group(0).lower() == abbr):
        return False
    return re.match(rf"\s+(?:{_OPENER_WORDS})\b", m.string[m.end():]) is not None


def default_segment_sentences(text: str, meta=None) -> list[str]:
    """Sentence segmentation that is aware of protected abbreviations.

    The returned object is list-compatible and carries ``lineage`` derived
    exclusively from physical layout and the deterministic rewrites below.
    """
    # Protect abbreviations by replacing the period with a sentinel.
    # Mandatory word boundary before: without it, "p." would match inside
    # "relationship." and "no." inside "Marino.", merging adjacent sentences.
    protected, layout_trace = _isolate_layout_lines(text, with_trace=True)
    lineage_text = protected
    for abbr in sorted(parser_text.PROTECTED_ABBREVIATIONS, key=len, reverse=True):
        protected = re.sub(
            r"(?<![A-Za-zÀ-ÿ0-9])" + re.escape(abbr),
            lambda m: (m.group(0) if _abbreviation_ends_sentence(m, abbr)
                       else m.group(0).replace(".", "․")),
            protected,
            flags=re.IGNORECASE,
        )
    # An author's initials are a name, not a sentence end.  APA names its authors in
    # full in an abstract — "M. A. Conway and C. W. Pleydell-Pearce's (2000) model" —
    # and a capital, a period, a space, a capital is exactly the shape this splits on.
    # Cut there, the citation loses its first author and the fragment left behind
    # ("Pleydell-Pearce's (2000) …") keys on the SECOND: an orphan no bibliography can
    # answer, and the tool reporting a fault of its own as the manuscript's.
    #
    # Only where a year follows (see _INITIAL_IN_CITE_RE): that is what separates the
    # name from prose that merely looks like one.  The error it can still make is to
    # join two real sentences when a year happens to sit just past the boundary ("the
    # answer is A. The 2020 election …") — a worse sentence, but every citation in it
    # still resolves, where the other way round loses one outright.
    protected = _INITIAL_IN_CITE_RE.sub(
        lambda m: m.group(1).replace(".", "․") + m.group(0)[len(m.group(1)):], protected)
    protected = _INITIAL_RUN_RE.sub(
        lambda m: m.group(1).replace(".", "․"), protected)
    protected = _INITIAL_OPENER_SURNAME_RE.sub(_protect_opener_surname, protected)
    protected = _INITIAL_ET_AL_RE.sub(
        lambda m: (m.group(1).replace(".", "․")
                   if _initial_has_name_context(m.string, m.start()) else m.group(0)),
        protected)
    # The "1." / "2." that opens a numbered item or heading line belongs to it:
    # "2. Methods" is one segment, not "2." and "Methods".
    protected = _LINE_NUMBER_RE.sub(lambda m: m.group(1) + "․", protected)
    # PDF extractors preserve visual line wraps. A single newline inside a paragraph
    # is usually not a sentence boundary; blank lines still separate blocks/headings.
    protected = re.sub(r"[ \t]*\n[ \t]*", "\n", protected)
    protected = re.sub(r"(?<!\n)\n(?!\n)", " ", protected)
    protected = _MARKER_AFTER_STOP_RE.sub(r"\1\n\n", protected)
    if reads_new():  # only a paper citing by raised numbers is cut here
        protected = _NAME_AFTER_STOP_RE.sub(r"\1\n\n", protected)
        protected = _PARENTHESIS_SENTENCE_RE.sub(r"\1\n\n", protected)
    # Split on .?! followed by space + uppercase/opening, on the observed
    # numeric-citation sentence followed by a PDF Unicode bullet, or on
    # paragraph breaks. Keep the bullet rule narrow so ordinary list layout
    # does not silently redefine unrelated claim boundaries.
    # A full stop that follows a citation marker ("... response [1]. p53 mutations
    # ...", "[2]. 5-fluorouracil ...") ends the sentence even when the next one
    # starts in lowercase or with a digit: a marker is never part of an abbreviation.
    # A short lowercase token ending in a period ("pp. 4-6", "vs.") is not an opener.
    pieces = re.split(
        r"(?<=[.!?])[\s]+(?=[A-ZÀ-ſ\"'(\[])|(?<=\][.!?])[\s]+(?=•)|\n{2,}"
        r"|(?<=[\]⟧][.!?])[\s]+(?=[0-9]|[a-z](?![a-z]{0,3}[.․]))",
        protected,
    )
    out = []
    for piece in pieces:
        sub = piece.replace("․", ".").strip()
        if sub:
            out.append(sub)
    return SegmentedSentences(
        out,
        lineage=_lineage_for_sentences(out, lineage_text, layout_trace),
    )
