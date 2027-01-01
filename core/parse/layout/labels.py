#!/usr/bin/env python3
# core/parse/layout/labels.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Layout label recognition: numbered headings, float labels, layout labels and prose-completeness checks."""

import re

try:
    from core.parse.ranges import RANGE_DASHES, NUMBER_RUN
except ImportError:  # direct execution fallback
    from ranges import RANGE_DASHES, NUMBER_RUN
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list


_NUMBERED_HEADING_RE = re.compile(
    r"^\s*(?!(?:19|20)\d{2}\b)\d+(?:\.\d+)*\.?\s+[A-Z][^\n]{0,80}$"
)
_HEADING_NUMBER_ONLY_RE = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s*$")
# This vocabulary is used only by manuscript layout segmentation, never by
# verification or verdict logic. It deliberately preserves the certified
# two-line-heading behavior: widening it to every capitalized line turns
# numeric table cells into headings and changes real claim boundaries.
_HEADING_TITLE_HINT_RE = re.compile(
    r"\b(?:abstract|introduction|background|related|method(?:s|ology)?|"
    r"model|architecture|encoder|decoder|training|regularization|"
    r"experiment(?:s|al)?|evaluation|results?|discussion|conclusion|"
    r"appendix|references?|pre-?training|fine-?tuning|"
    r"feature(?:-based)?|data(?:set)?s?)\b",
    re.IGNORECASE,
)
_FLOAT_LABEL_RE = re.compile(r"^\s*(?:Figure|Table|Fig\.|Tab\.)\s*\d+", re.I)
_FLOAT_PROSE_SHOWS_RE = re.compile(
    r"^\s*(?:Figure|Table|Fig\.|Tab\.)\s*\d+\s+shows\b", re.I
)
_SHORT_UNPUNCT_RE = re.compile(r"^\s*\S+(?:\s+\S+){0,3}\s*$")
_LAYOUT_CONNECTORS = frozenset(word_list("manuscript_words", "small_words_in_headings"))
_TABLE_VALUE_LINE_RE = re.compile(
    r"^\s*[\d\s.,%+\-–—−·×/()]+(?:[A-Za-z]{0,3})?\s*$"
)


_CANDIDATE_LABEL_THEN_LOWER_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?|(?:Figure|Table|Fig\.|Tab\.)\s*\d+[A-Za-z]?)\s+[a-z]")
_CANDIDATE_SENTENCE_END_RE = re.compile(r"(?:[.!?]|\]|⟧)[\"'’”)]*$")
# A heading never ends on one of these: the line is cut off mid-phrase.
_DANGLING_WORDS = _LAYOUT_CONNECTORS | frozenset(word_list("manuscript_words", "heading_cut_off_after"))


# The line below starts like the rest of a sentence: a lowercase word of two or more
# letters or the article "a" ("were similar ...", "and the ...", "previously, and ...",
# "well-known ..."), not a gene or token that merely begins with a lowercase letter
# ("p53 status", "miR-21 expression", "mRNA", "pH was", "let-7", "eGFR").
_LOWERCASE_WORD_START_RE = re.compile(
    r"(?:[a-zà-ÿ]{2,}|a(?=\s))(?![A-Za-zÀ-ÿ0-9/]|-\d)")
# The strict form, for a bare section heading ("Results\nbeta-blockers reduced ...", where
# a hyphenated lowercase token opens the paragraph) and for a lone numbered line: a plain
# lowercase word or the article "a", punctuation after it allowed ("closely, at least"),
# but no hyphenated or alphanumeric token ("beta-blockers", "p53", "mRNA", "pH").
_STRICT_LOWERCASE_WORD_START_RE = re.compile(
    r"(?:[a-zà-ÿ]{2,}|a(?=\s))(?![A-Za-zÀ-ÿ0-9/-])")


def _starts_lowercase_word(text: str, strict: bool = False) -> bool:
    regex = _STRICT_LOWERCASE_WORD_START_RE if strict else _LOWERCASE_WORD_START_RE
    return regex.match(text) is not None


def _candidate_reads_as_continuation(lines: list[str], index: int,
                                     five_word_clause: bool = True,
                                     strict_lowercase: bool = False) -> bool:
    """True when the candidate line itself reads as the tail of a sentence.

    A real heading ("2 Methods", "Table 2 Baseline data") carries none of this:
    it ends without sentence punctuation or a citation marker (or a dangling
    connector), has no lowercase word right after its number/label, and the line
    below it starts a new sentence.  A wrapped prose line has at least one.
    """
    line = lines[index].strip()
    if _CANDIDATE_SENTENCE_END_RE.search(line):
        return True
    if _CANDIDATE_LABEL_THEN_LOWER_RE.match(line):
        return True
    last_word = re.findall(r"[A-Za-zÀ-ÿ]+", line)[-1:]
    if last_word and last_word[0] in _DANGLING_WORDS:
        return True
    following = lines[index + 1].strip() if index + 1 < len(lines) else ""
    # A line of sentence length that never closes, with the next line closing the
    # sentence ("... belonging to the national\nGIMEMA network [4]."), is a wrapped
    # piece: headings are short.  Only the wrapped-line guard asks for this; a
    # numbered line is judged without it (_is_numbered_list_item), because a long
    # numbered heading ("3. Results of the Primary Analysis") before a paragraph that
    # closes on its first line has exactly this shape.
    if (five_word_clause and len(re.findall(r"[A-Za-zÀ-ÿ]+", line)) >= 5
            and _CANDIDATE_SENTENCE_END_RE.search(following)):
        return True
    return _starts_lowercase_word(following, strict_lowercase)


def _continues_wrapped_sentence(lines: list[str], index: int) -> bool:
    """True when the line is the continuation of a prose line cut off mid-sentence.

    A hard-wrapped line that happens to open with "12 Italian centres ..." or
    "Table 2 of the original ..." has the shape of a numbered heading or a caption,
    but a heading never interrupts a sentence.  Two pieces of evidence are needed.
    The line above must be prose-sized (six words or more, mostly lowercase: a
    Title Case title is not) and end on a word or a comma, with no sentence-closing
    punctuation or colon; AND the candidate line itself must read as a sentence
    continuation (_candidate_reads_as_continuation), so that a real heading
    ("2 Methods") after an unterminated paragraph is still a heading.
    """
    if index <= 0:
        return False
    previous = lines[index - 1].strip()
    if not previous or not re.search(r"[a-zà-ÿ,]$", previous):
        return False
    words = re.findall(r"[A-Za-zÀ-ÿ]+", previous)
    lower = sum(1 for word in words if word[:1].islower())
    return (len(words) >= 6 and lower * 2 > len(words)
            and _candidate_reads_as_continuation(lines, index))


# A line that is exactly a section heading of a scientific paper, optionally
# numbered and optionally closed by a colon: "Background", "2. Methods",
# "RESULTS".  "Results were mixed [3]." is prose and does not match.
_SECTION_HEADING_RE = re.compile(
    r"^\s*(?:\d{1,2}(?:\.\d+)*[.)]?\s+)?(?=[A-Z])(?i:"
    + any_of(word_list("section_headings", "parts_of_an_abstract")) + r")\s*:?\s*$")
# A list item opens with "-", "*", an en dash or "1." / "1)" followed by text.  The
# Unicode bullet "•" is deliberately absent: its boundary rule is pinned narrow in
# default_segment_sentences (a "•" line after an unmarked sentence keeps its fold).
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*–]|\d{1,2}[.)])\s+\S")


_NUMBERED_ITEM_RE = re.compile(r"^\s*\d{1,2}[.)]\s+\S")


def _is_section_heading_line(line: str) -> bool:
    return bool(_SECTION_HEADING_RE.match(line))


def _is_section_heading_at(lines: list[str], index: int) -> bool:
    """A section-title line that is not the first word of a wrapped sentence.

    "...cohort [3].\nResults\nwere similar in the second cohort [4]." folds into one
    sentence: a heading is not followed by a lowercase word and does not continue
    a prose line cut off above it."""
    if not _is_section_heading_line(lines[index]):
        return False
    following = lines[index + 1].strip() if index + 1 < len(lines) else ""
    return (not _starts_lowercase_word(following, strict=True)
            and not _continues_wrapped_sentence(lines, index))


_NUMBER_PREFIX_RE = re.compile(r"^\s*\d{1,2}[.)]\s+")
_TRAILING_MARKERS_RE = re.compile(r"(?:\s*(?:\[[^\]\n]*\]|⟦SUP:[^⟧\n]*⟧))+$")


def _is_title_case_heading(line: str, following: str = "") -> bool:
    """A Title Case line with no closing stop: most of its content words (connectors
    aside) start with a capital.  A citation marker at its end belongs to the title
    ("2. Deep Learning for Citation Checking [3]"); a sentence ("1. Mortality fell
    [2].") closes with a stop, a list item ("2. Second item here [3]") is lowercase.
    A line whose next line starts with a lowercase word is the head of a wrapped
    sentence ("1. The National Cancer Institute\nreported a fall ..."), not a title."""
    if _starts_lowercase_word(following.strip()):
        return False
    text = _TRAILING_MARKERS_RE.sub("", _NUMBER_PREFIX_RE.sub("", line.strip(), count=1))
    if not text or text.endswith((".", "!", "?", ":", ";")):
        return False
    words = [w for w in re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’-]*", text)
             if w.lower() not in _LAYOUT_CONNECTORS]
    capitalised = sum(1 for w in words if w[:1].isupper())
    return len(words) >= 2 and capitalised * 5 >= len(words) * 4


_NUMBER_VALUE_RE = re.compile(r"^\s*(\d{1,2})[.)]\s+\S")


_LIST_SIBLING_REACH = 3


def _is_item_shaped_sibling(lines: list[str], at: int, number: int) -> bool:
    """The numbered line ``at`` carries ``number`` and is itself an item: not a section
    heading ("2. Methods") and not a Title Case line ("3. Statistical Analysis")."""
    own = _NUMBER_VALUE_RE.match(lines[at])
    if own is None or int(own.group(1)) != number:
        return False
    following = lines[at + 1] if at + 1 < len(lines) else ""
    return (not _is_section_heading_line(lines[at])
            and not _is_title_case_heading(lines[at], following))


def _has_list_context(lines: list[str], index: int) -> bool:
    """A numbered line is part of a list: a lead-in line ending in ":" right above it
    (across at most one blank line), or an item-shaped sibling numbered n-1 / n+1 within
    three non-blank lines (across at most one blank line).  A neighbouring numbered
    heading is no sibling: "2. Methods" and "3. Statistical Analysis" are two headings,
    not a list, and a numbered line far away in the block does not count."""
    above = index - 1
    if above >= 0 and not lines[above].strip():
        above -= 1
    if above >= 0 and lines[above].strip().endswith(":"):
        return True
    own = _NUMBER_VALUE_RE.match(lines[index])
    if own is None:
        return False
    number = int(own.group(1))
    for step in (-1, 1):
        at, seen, crossed_blank = index + step, 0, False
        while 0 <= at < len(lines) and seen < _LIST_SIBLING_REACH:
            if not lines[at].strip():
                if crossed_blank:
                    break
                crossed_blank = True
            else:
                seen += 1
                if _is_item_shaped_sibling(lines, at, number + step):
                    return True
            at += step
    return False


def _is_numbered_list_item(lines: list[str], index: int) -> bool:
    """A "1." / "1)" line whose text reads as a sentence, not a numbered heading.

    "1. First item ... wrap onto the\nnext line [2]." is an item (it ends dangling,
    on a marker or a full stop, or its next line continues it); "2. Methods" before
    a capitalised paragraph is a heading and stays one, and so is a Title Case line
    however long or however it ends ("4. Comparison with the State of the Art",
    "2. Deep Learning for Citation Checking [3]").  Two further readings apply only in
    list context (_has_list_context): a line whose next line starts lowercase is the head
    of a wrapped sentence, not a title ("1. The National Cancer Institute\nreported a
    fall ..."), and a line of five words or more is an item when the next line closes
    the sentence ("1. Mortality fell in the large trial\nSmith reported in JAMA [2].").
    A lone numbered line is judged by its own shape, so "3. Statistical Analysis\ndata
    were analysed in R [4]." and "3. Results of the primary analysis\nThe trial enrolled
    300 patients [1]." keep their heading."""
    if not _NUMBERED_ITEM_RE.match(lines[index]):
        return False
    if _has_list_context(lines, index):
        following = lines[index + 1] if index + 1 < len(lines) else ""
        return bool(not _is_title_case_heading(lines[index], following)
                    and _candidate_reads_as_continuation(lines, index))
    return bool(not _is_title_case_heading(lines[index])
                and _candidate_reads_as_continuation(
                    lines, index, five_word_clause=False, strict_lowercase=True))


_TRAILING_QUOTES_RE = re.compile(r"[\"'’”)]+$")
_ABBREVIATION_STOP_RE = re.compile(
    rf"(?i)(?:\bet\s+al|\b(?:{any_of(word_list('manuscript_words', 'abbreviations_at_a_line_end'))}))\.$")
# A next line that starts like the rest of a sentence about named authors: "Jones et al.",
# "Jones and Lee", "Jones [3]", "Jones, who ...".
_NAME_CONTINUATION_RE = re.compile(
    r"[A-ZÀ-Þ][\w'’-]+(?:\s+[A-ZÀ-Þ][\w'’-]+)?"
    r"(?P<kind>\s+et\s+al\b|\s+(?:and|&)\s+[A-ZÀ-Þ]|\s*(?:\[|⟦SUP:)|,\s+who\b)")
# "Mortality [4] was defined": an auxiliary right after the marker makes the capitalised
# word a sentence subject, not a cited surname that continues the item above.
_AUXILIARY_AFTER_MARKER_RE = re.compile(
    r"(?:\[[^\]\n]*\]|⟦SUP:[^⟧\n]*⟧)\s+"
    r"(?:was|were|is|are|has|have|had|will|would|can|could|may|might|should|shall|did|does|"
    r"be|been)\b")
_ABSTRACT_NOUN_RE = re.compile(r"[\w'’-]*(?:ity|ness|tion|sion)\b")


def _is_name_continuation(following: str) -> bool:
    """Whether the capitalised line below reads as the rest of a sentence about named
    authors.  "Strengths and Limitations" is a Title Case heading, not "Smith and Jones",
    and "Mortality [4] was defined" opens a sentence of its own."""
    found = _NAME_CONTINUATION_RE.match(following)
    if found is None:
        return False
    kind = found.group("kind").lstrip()
    if kind[:1] in ("a", "&"):  # "X and Y", "X & Y"
        return not _is_title_case_heading(following)
    if kind[:1] in ("[", "⟦"):  # "Jones [3] ..."
        if _ABSTRACT_NOUN_RE.match(following):
            return False
        return _AUXILIARY_AFTER_MARKER_RE.match(
            following, found.end("kind") - len(kind)) is None
    return True


_SENTENCE_OPENERS = frozenset(word_list("manuscript_words", "sentence_openers"))


def _item_closes_before(previous: str, following: str) -> bool:
    """Whether ``previous`` closes a list item that ``following`` does not continue:
    it ends on a real sentence stop (not "et al." or another abbreviation), or on a
    citation marker and the next capitalised line is not the rest of the sentence (a
    name continuation such as "Jones et al. [3] ...", or a line cut after a dangling
    word such as "in the trials of [2]").  An abbreviation stop with no marker closes
    only before a sentence-opening word."""
    if not following[:1].isupper():
        return False
    without_markers = _TRAILING_MARKERS_RE.sub("", previous)
    bare = _TRAILING_QUOTES_RE.sub("", without_markers).rstrip()
    if bare.endswith((".", "!", "?")) and not _ABBREVIATION_STOP_RE.search(bare):
        return True
    if not _CANDIDATE_SENTENCE_END_RE.search(previous):
        return False
    if without_markers == previous:  # an abbreviation stop, no citation marker
        first = re.match(r"[A-Za-zÀ-ÿ]+", following)
        return bool(first and first.group(0).lower() in _SENTENCE_OPENERS)
    last_word = re.findall(r"[A-Za-zÀ-ÿ]+", bare)[-1:]
    if last_word and last_word[0].lower() in _DANGLING_WORDS:
        return False
    return not _is_name_continuation(following)


def _list_item_end(lines: list[str], index: int) -> int:
    """End of the list item starting at ``index`` (exclusive), or ``index``.

    The item runs over its wrapped continuation lines up to a blank line, the
    next list item or a heading, so a wrapped item is not cut in two.  A numbered
    "N." line is an item only when it reads as a sentence (_is_numbered_list_item);
    "N)" and the "-", "*", en-dash markers always open one.
    """
    if not _LIST_ITEM_RE.match(lines[index]):
        return index
    if (_NUMBERED_HEADING_RE.match(lines[index].strip())
            and not _is_numbered_list_item(lines, index)):
        return index  # "2. Methods": a heading, which the caller isolates itself
    if _continues_wrapped_sentence(lines, index):
        return index
    end = index + 1
    # A line that closes on a real stop, or on a citation marker with a sentence-opening
    # word starting the next line, ends the item: "- Second item here [3]\nThe following
    # paragraph ... [4]."  A bare marker before a name ("... reported by Smith et al.
    # [2]\nJones et al. [3] ...") is a wrapped line.
    while (end < len(lines) and lines[end].strip()
           and not _item_closes_before(lines[end - 1].strip(), lines[end].strip())
           and not _LIST_ITEM_RE.match(lines[end])
           and not _is_section_heading_at(lines, end)
           and not _NUMBERED_HEADING_RE.match(lines[end].strip())):
        end += 1
    return end


def _is_float_label(value: str) -> bool:
    """Return whether a line is layout furniture rather than prose.

    ``Table/Figure N shows …`` is an authored sentence form in certified
    manuscripts, not a caption label.
    """
    return bool(
        _FLOAT_LABEL_RE.match(value)
        and not _FLOAT_PROSE_SHOWS_RE.match(value)
    )
_COMPLETE_PROSE_END_RE = re.compile(r"[.!?。！？][\"'’”)\]]*\s*$")


def _contains_complete_prose(lines: list[str]) -> bool:
    """Whether physical lines contain a complete prose-shaped sentence.

    This is deliberately citation-style blind: bracket, author-year,
    superscript, footnote and future marker encodings all receive the same
    treatment. The checklist detector may isolate repeated label rows, but it
    must not suppress a punctuated prose island merely because PDF columns
    placed that island between or immediately after labels.
    """
    joined = " ".join(line.strip() for line in lines if line.strip())
    return bool(
        any(char.isalpha() for char in joined)
        and _COMPLETE_PROSE_END_RE.search(joined)
    )


def _contains_complete_physical_sentence(lines: list[str]) -> bool:
    """Whether any one observed line is already a complete prose sentence.

    This narrower helper is used at a checklist's outer edges, where unrelated
    prose can be followed by unpunctuated column furniture. Checking only the
    concatenated gap would let that furniture hide the sentence terminator.
    """
    return any(
        any(char.isalpha() for char in line)
        and _COMPLETE_PROSE_END_RE.search(line.strip())
        for line in lines
    )


def _split_numbered_heading(lines: list[str], index: int) -> int:
    """Return the end of a two-line numbered heading, or ``index``.

    Scholarly PDFs frequently extract ``3.1`` and ``Pre-training BERT`` on
    separate lines. Restrict the second line to the established parser-layout
    heading vocabulary: accepting every capitalized line also accepts numeric
    result-table cells and silently changes certified claim boundaries. This
    classifier inserts a boundary only; it never affects semantic verification.
    """
    if index + 1 >= len(lines):
        return index
    number = lines[index].strip()
    title = lines[index + 1].strip()
    if not _HEADING_NUMBER_ONLY_RE.fullmatch(number):
        return index
    if not title or len(title) > 80 or title.endswith((".", "!", "?", ":", ";")):
        return index
    if re.search(r"\[[^\]]+\]|\b(?:19|20)\d{2}[a-z]?\b", title):
        return index
    return index + 2 if _HEADING_TITLE_HINT_RE.search(title) else index


def _looks_like_layout_label(line: str) -> bool:
    """True for compact figure/diagram labels, not wrapped prose."""
    stripped = line.strip()
    if not stripped or len(stripped) > 80:
        return False
    if stripped.endswith((".", "!", "?", ":", ";")):
        return False
    if re.search(r"\b(?:19|20)\d{2}[a-z]?\b|\[[^\]]+\]", stripped):
        return False
    tokens = re.findall(r"[A-Za-zÀ-ÿ0-9]+|\.{3}|\[[A-Za-z]+\]", stripped)
    if not tokens or len(tokens) > 8:
        return False
    words = re.findall(r"[A-Za-zÀ-ÿ]+", stripped)
    if not words:
        return True
    title_like = all(
        word.lower() in _LAYOUT_CONNECTORS
        or word[:1].isupper()
        or word.isupper()
        for word in words
    )
    symbolic = bool(re.search(r"\[[A-Za-z]+\]|\b[A-Z]\d+\b|\.{3}", stripped))
    return title_like or symbolic


def _is_post_table_heading(lines: list[str], index: int) -> bool:
    """Recognize an unnumbered prose heading immediately after numeric rows."""
    if index <= 0 or index + 1 >= len(lines):
        return False
    heading = lines[index].strip()
    if not _looks_like_layout_label(heading):
        return False
    if len(re.findall(r"[A-Za-zÀ-ÿ]+", heading)) > 5:
        return False
    before = lines[index - 1].strip()
    after = lines[index + 1].strip()
    return bool(
        _TABLE_VALUE_LINE_RE.fullmatch(before)
        and len(re.findall(r"[A-Za-zÀ-ÿ]+", after)) >= 5
        and after[:1].isupper()
    )


_POSTFIX_MARKER_LINE_RE = re.compile(
    rf"[.!?]\s*(?:\[(?:{NUMBER_RUN})\]|"
    rf"⟦SUP:[\d,{RANGE_DASHES}]+⟧)\s*[.!?]?\s*$"
)


def _is_heading_after_postfix_marker(lines: list[str], index: int) -> bool:
    """Recognize a short physical heading after a completed cited line.

    The marker remains on the preceding physical line; isolating the following
    title before newline folding lets the existing marker-only repair preserve
    that ownership.  This uses only layout and grammar: no paper title,
    bibliography identity, or source content participates.
    """
    if index <= 0 or index + 1 >= len(lines):
        return False
    previous = lines[index - 1].strip()
    heading = lines[index].strip()
    following = lines[index + 1].strip()
    if (
        not _POSTFIX_MARKER_LINE_RE.search(previous)
        or len(re.findall(r"[A-Za-zÀ-ÿ]+", previous)) < 2
        or not heading
        or len(heading) > 80
        or heading.endswith((".", "!", "?", ":", ";"))
        or re.search(r"\[[^\]]+\]", heading)
    ):
        return False
    tokens = re.findall(r"[A-Za-zÀ-ÿ]+|\d{4}", heading)
    if not 2 <= len(tokens) <= 7:
        return False
    if any(
        token.isalpha()
        and token.lower() not in _LAYOUT_CONNECTORS
        and not token[:1].isupper()
        for token in tokens
    ):
        return False
    following_words = re.findall(r"[A-Za-zÀ-ÿ]+", following)
    return bool(
        len(following_words) >= 5
        and following[:1].isupper()
        and not _TABLE_VALUE_LINE_RE.fullmatch(following)
    )
