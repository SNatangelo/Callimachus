#!/usr/bin/env python3
# core/parse/citation_schemes/_numeric_guards.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Narrow guards for numeric groups that are not citations.

* an interval or a range reported as a statistic, "(95% CI [11, 18])";
* an inline enumeration "(1) age over 18, (2) ECOG 0-1, and (3) measurable disease";
* a rating-scale range "[1-5] on the Likert scale".

All are pure functions of the sentence text; the caller records every suppression
with its reason, so nothing is dropped silently."""

from __future__ import annotations

import re

try:
    from core.parse.parsing_common import RANGE_DASHES
    from core.parse.raised_style import note_cited_interval
    from core.parse.superscript_exponent import is_unit_note
    from core.parse.word_lists import any_of, word_list
except ImportError:
    from parsing_common import RANGE_DASHES  # type: ignore[no-redef]
    from raised_style import note_cited_interval  # type: ignore[no-redef]
    from superscript_exponent import is_unit_note  # type: ignore[no-redef]
    from word_lists import any_of, word_list  # type: ignore[no-redef]

# Statistics reported in brackets ("median age 62 years (45-78)", "95% CI [11, 18]")
# are not citations.  Only an explicit interval label right before the group counts:
# "sensitivity of 95% [4, 5]", "examined by SEM [14, 15]" or "a wide range [3-5]"
# are ordinary sentences with real citations.
_STAT_KEYWORD_TAIL_RE = re.compile(
    rf"(?:\b(?:{any_of(word_list('number_words', 'interval_abbreviations'))})\b"
    rf"|(?i:\b(?:{any_of(word_list('number_words', 'interval_names'))})))"
    r"(?:\s+of\b)?\s*[:=]?\s*$")
# "median/mean ... <number> [unit]" right before a two-endpoint group.
_MEDIAN_NUMBER_TAIL_RE = re.compile(
    r"(?i)\b(?:median|mean)\b(?:\s+[A-Za-z]+(?:-[A-Za-z]+)*){0,3}\s+(\d+(?:\.\d+)?)"
    r"(?:\s*%|\s+[A-Za-z]+)?$")
# A dash range only: a comma pair ("[12, 14]") is citation notation, never an interval.
_TWO_ENDPOINTS_RE = re.compile(rf"^\s*(\d+)\s*[{RANGE_DASHES}]\s*(\d+)\s*$")


# The two values of an interval, printed right before the words that name it.
_PRINTED_INTERVAL_RE = re.compile(
    r"\d\.\d+\s*(?:[-–—]|to)\s*\d+\.\d+\)?[,;]?\s*(?:\d\d\s?%\s+)?(?:CI|(?i:confidence\s+interval))$")


def _cites_the_interval(lead: str, raw_n: str, tail: str | None) -> bool:
    """A list that closes a sentence after the interval's own values: "1.2 to 1.9 95% CI
    [4, 5]." cites.  With no values printed, the group is the interval."""
    return (tail is not None and bool(re.match(r"\s*(?:[.!?]|$)", tail))
            and not _TWO_ENDPOINTS_RE.match(raw_n)
            and lead.count("(") <= lead.count(")") and lead.count("[") <= lead.count("]")
            and bool(_PRINTED_INTERVAL_RE.search(lead)))


def is_statistic_range(lead: str, nums: list[int], raw_n: str = "",
                       tail: str | None = None) -> bool:
    """Whether a "(a-b)"/"[a, b]" group reads as a statistic, not a citation.

    Only multi-number groups, and only after an explicit statistic context: a
    single "(12)" after "normal range" or a "(3-5)" after "12 patients" may be a
    real citation, so a bare number before the group is not evidence enough.  The
    "median N" form additionally needs the group to be exactly two endpoints
    lo <= N <= hi ("median 62 (45-78)"): "median survival was 22 months [12, 13]"
    puts 22 outside [12, 13], so the group is a citation."""
    if len(nums) < 2:
        return False
    if _STAT_KEYWORD_TAIL_RE.search(lead):
        if not _cites_the_interval(lead, raw_n, tail):
            return True
        note_cited_interval()
        return False
    median = _MEDIAN_NUMBER_TAIL_RE.search(lead)
    ends = _TWO_ENDPOINTS_RE.match(raw_n)
    if not (median and ends):
        return False
    return int(ends.group(1)) <= float(median.group(1)) <= int(ends.group(2))


_PAREN_NUMBER_RE = re.compile(r"\((\d{1,2})\)")
# Words that introduce a list: "criteria were (1) ...", "including (1) ...", "as follows: (1)".
_LEAD_IN_RE = re.compile(
    rf"(?i)(?::|\b(?:{any_of(word_list('number_words', 'words_that_open_a_list'))}))\s*$")
_ITEM_START_RE = re.compile(r"\s+[A-Za-zÀ-ÿ]")
_ITEM_SEPARATOR_RE = re.compile(r"(?i)(?:[,;]|\b(?:and|or))\s*$")


def enumeration_starts(sentence: str) -> set[int]:
    """Start offsets of the "(n)" markers that form an inline enumeration.

    The markers must be the consecutive numbers 1, 2, ..., k (k >= 2) in order;
    each is immediately followed by the word that opens its item, the second and
    later ones are preceded by a list separator (comma, semicolon, "and", "or"),
    and what precedes the first is empty or a list lead-in.  A claim before the
    first marker ("Drug A reduced mortality (1), and drug B ... (2)") or a marker
    closing a clause (followed by punctuation) keeps its citation reading."""
    matches = list(_PAREN_NUMBER_RE.finditer(sentence))
    for first, match in enumerate(matches):
        if int(match.group(1)) != 1:
            continue
        chain = [match]
        for nxt in matches[first + 1:]:
            if int(nxt.group(1)) != len(chain) + 1:
                break
            chain.append(nxt)
        if len(chain) < 2:
            continue
        lead = sentence[:chain[0].start()].rstrip()
        if lead and not _LEAD_IN_RE.search(lead):
            continue
        if not all(_ITEM_START_RE.match(sentence, m.end()) for m in chain):
            continue
        if not all(
            _ITEM_SEPARATOR_RE.search(sentence[prev.end():cur.start()])
            for prev, cur in zip(chain, chain[1:])
        ):
            continue
        return {m.start() for m in chain}
    return set()


# "[1-5] on the Likert scale", "[1-5] on a visual analogue scale", "[1-5]-point
# scale", "[1-5] points on a scale".  The gluing "-point(s)" needs no lead; every other
# tail also needs a rating word in the lead (_RATING_LEAD_RE), because "shown [1-5] in
# large scale trials" and "studies [1-3] used a Likert scale" are ordinary citations
# with scale vocabulary nearby.
_SCALE_GLUED_RE = re.compile(r"(?i)^\s*-\s*points?\b")
# Up to two words may stand between "a" and "scale" ("a pain scale", "the Borg scale",
# "a numerical rating scale", "the GRADE scale"), except a magnitude or extent adjective:
# "on a national scale", "on a larger scale" and "on a large scale" are not rating scales.
_SLOT_WORD = (rf"(?!(?:{any_of(word_list('number_words', 'extents_not_ratings'))})\b)"
              r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
_SCALE_TAIL_RE = re.compile(
    r"(?i)^\s*(?:"
    rf"points\s+(?:(?:on|of)\s+)?(?:an?\s+|the\s+)?(?:{_SLOT_WORD}\s+){{0,2}}(?:scales?|Likert)\b"
    rf"|(?:on|of|using)\s+(?:an?\s+|the\s+)?(?:{_SLOT_WORD}\s+){{0,2}}(?:scales?|Likert)\b)")
# After "measured", "assessed" or "given" the scale is named by rating vocabulary only:
# "measured [1-3] on a genome-wide scale" and "assessed [1-5] on a massive scale" describe
# the extent of the work, not a rating instrument.  An acronym ("GRADE", "VAS") counts as a
# named instrument; a person's name ("the Hamilton scale") or a capitalised title ("the
# Clinical Frailty Scale") does not, because it may cite the studies that used it.
# "[A-Z]{2}[\w-]*" reads the same words as "[A-Z]{2,}[\w-]*" without the overlap of
# two quantifiers, which made a long capital run cost quadratic time.
_CLOSED_SLOT_WORD = (r"(?:(?-i:[A-Z]{2}[\w-]*)|"
                     + any_of(word_list("number_words", "names_of_rating_scales"))
                     + r"|(?:\d+|[a-z]+)-points?)")
_CLOSED_SCALE_TAIL_RE = re.compile(
    r"(?i)^\s*(?:"
    rf"points\s+(?:(?:on|of)\s+)?(?:an?\s+|the\s+)?(?:{_CLOSED_SLOT_WORD}\s+){{0,2}}(?:scales?|Likert)\b"
    rf"|(?:on|of|using)\s+(?:an?\s+|the\s+)?(?:{_CLOSED_SLOT_WORD}\s+){{0,2}}(?:scales?|Likert)\b)")
# The group sits inside the phrase: "rated on a [1-5] Likert scale".
_INSIDE_LEAD_RE = re.compile(r"(?i)\b(?:on|using)\s+(?:an?|the)\s*$")
_INSIDE_TAIL_RE = re.compile(rf"(?i)^\s*(?:{_SLOT_WORD}\s+)?Likert\b")
_RATING_LEAD_RE = re.compile(
    rf"(?i)\b(?:{any_of(word_list('number_words', 'rating_words'))})\b"
    r"(?:\s+[\w-]+){0,4}\s*$|\b(?:from|between|of)\s*$")
# Only these verbs (and their noun forms) open the scale slot to any word ("rated [1-5] on
# a pain scale"); every other rating word keeps the closed vocabulary (_CLOSED_SCALE_TAIL_RE).
_OPEN_RATING_LEAD_RE = re.compile(
    rf"(?i)\b(?:{any_of(word_list('number_words', 'rating_words_before_any_scale'))})\b"
    r"(?:\s+[\w-]+){0,4}\s*$")
# A study noun or adverb vetoes the scale reading only where the group cites that work:
# the noun (or "previously", "earlier") stands right before the group ("Previous work
# [1-5] using a Likert scale", "shown previously [1-5]"), or it is the subject of the verb
# that governs the group ("Studies have measured this [1-5] on a Likert scale").  A study
# noun elsewhere in the lead ("Risk of bias in the included trials was scored [1-5]")
# does not.
_STUDY_NOUNS = any_of(word_list("number_words", "works_that_are_cited"))
_STUDY_LEAD_RE = re.compile(rf"(?i)\b(?:{_STUDY_NOUNS})(?:\s+(?:of|in|from|by|on))?\s*$")
# The noun is the subject of the verb that governs the group: "Studies have measured this
# [1-5]", "Several studies measured this [1-5]", "Earlier trials assessed adherence [1-4]",
# "Studies that measured pain [1-5]", "Several studies have measured fatigue severity in
# patients [1-5]".  A passive ("trials ... were scored") or a preposition ("studies on pain")
# right after the noun leaves the noun as a patient or a modifier, not the subject.
_STUDY_SUBJECT_RE = re.compile(
    rf"(?i)\b(?:{any_of(word_list('number_words', 'works_that_did_something'))})\s+"
    r"(?:(?:that|which|who)\s+)?(?:(?:have|has|had)\s+)?(?:\w+ly\s+)?"
    rf"(?!(?:{any_of(word_list('number_words', 'not_a_verb_after_the_works'))})\b)"
    r"[a-z]+(?:\s+(?!(?:was|were|is|are|been|being)\b)[\w-]+){0,5}\s*$")
# "Participants in both surveys rated satisfaction [1-5]": a noun governed by a preposition
# is a modifier of the real subject, not the subject itself.
_PREPOSITION_BEFORE_RE = re.compile(
    rf"(?i)\b(?:{any_of(word_list('number_words', 'prepositions_before_the_works'))})"
    r"\s+(?:[\w-]+\s+)?$")


def _has_study_subject(lead: str) -> bool:
    at = 0
    while (found := _STUDY_SUBJECT_RE.search(lead, at)) is not None:
        if not _PREPOSITION_BEFORE_RE.search(lead[:found.start()]):
            return True
        at = found.start() + 1
    return False


# A study noun that is the OBJECT of a rating verb is what gets rated, not a cited work:
# "Two reviewers scored the trials [1-5] on the Jadad scale".
_RATED_OBJECT_RE = re.compile(
    rf"(?i)\b(?:{any_of(word_list('number_words', 'verbs_that_rate_a_work'))})\s+"
    rf"(?:\d+|{any_of(word_list('number_words', 'words_before_a_rated_work'))})\s+"
    rf"(?:[\w-]+\s+){{0,2}}(?:{_STUDY_NOUNS})\s*$")
# "Each item was awarded [1-3] points.": "points" right after the group, an award verb.
# "the evidence [1-5] points to harm" and "points out" are verbs, not a score unit; only
# "awarded"/"assigned" take "points to each answer".
_POINTS_TAIL_RE = re.compile(r"(?i)^\s*points?\b(?!\s+(?:to|towards?|out|in|at)\b)")
_POINTS_TO_TAIL_RE = re.compile(r"(?i)^\s*points\s+to\s+(?:each|every|all)\b")
# "points in|at" is a verb ("the support this view has received [1-3] points at a consensus")
# unless a passive scoring verb stands right before the group: "Each domain was scored
# [1-3] points in the final tally."
_POINTS_IN_TAIL_RE = re.compile(r"(?i)^\s*points\s+(?:in|at)\b")
_PASSIVE_SCORE_LEAD_RE = re.compile(
    rf"(?i)\b(?:was|were)\s+(?:{any_of(word_list('number_words', 'participles_that_award_points'))})\s*$")
_AWARD_LEAD_RE = re.compile(
    rf"(?i)\b(?:{any_of(word_list('number_words', 'verbs_that_award_points'))})(?:\s+[\w-]+){{0,2}}\s*$")
_AWARDED_LEAD_RE = re.compile(r"(?i)\b(?:awarded|assigned)(?:\s+[\w-]+){0,2}\s*$")
# "a scale of [1-5]", "scores from [1-5]".
_SCALE_LEAD_RE = re.compile(
    rf"(?i)\b(?:{any_of(word_list('number_words', 'names_of_a_scale'))})"
    r"\s+(?:of|from|between|ranging\s+from)\s*$")
_DASH_RANGE_RE = re.compile(rf"^\s*\d+\s*[{RANGE_DASHES}]\s*\d+\s*$")


def is_scale_range(lead: str, tail: str, raw_n: str) -> bool:
    """Whether a dashed "[a-b]"/"(a-b)" group is a rating-scale range.

    Only a plain two-endpoint dash range right before/after explicit scale
    vocabulary counts; "Several trials reported benefit [1-5]." stays a citation."""
    if not _DASH_RANGE_RE.match(raw_n):
        return False
    if _SCALE_LEAD_RE.search(lead) or _SCALE_GLUED_RE.match(tail):
        return True
    if ((_STUDY_LEAD_RE.search(lead) and not _RATED_OBJECT_RE.search(lead))
            or _has_study_subject(lead)):
        return False
    if _AWARD_LEAD_RE.search(lead) and (
            _POINTS_TAIL_RE.match(tail)
            or (_POINTS_IN_TAIL_RE.match(tail) and _PASSIVE_SCORE_LEAD_RE.search(lead))
            or (_POINTS_TO_TAIL_RE.match(tail) and _AWARDED_LEAD_RE.search(lead))):
        return True
    if not _RATING_LEAD_RE.search(lead):
        return False
    tail_re = _SCALE_TAIL_RE if _OPEN_RATING_LEAD_RE.search(lead) else _CLOSED_SCALE_TAIL_RE
    return bool(tail_re.match(tail)
                or (_INSIDE_LEAD_RE.search(lead) and _INSIDE_TAIL_RE.match(tail)))


_NAME_THEN_NOTE_RE = re.compile(rf"\b[A-Z][\w'’-]*⟦SUP:([\d,{RANGE_DASHES}]+)⟧")
_NOTE_RE = re.compile(r"⟦SUP:[^⟧]*⟧")
# A number raised at the start of a line, marked or still typed.
_OPENING_NOTE_RE = re.compile(r"\s*(?:⟦SUP:[\d,]+⟧|\^[\d,]+\^|[⁰¹²³⁴-⁹][⁰¹²³⁴-⁹,]*)")
_RAISED_TO_PLAIN = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def names_numbers(sentence: str) -> set:
    """Numbers raised right after a name, as on an author line."""
    return {int(n) for group in _NAME_THEN_NOTE_RE.findall(sentence) for n in re.findall(r"\d+", group)}


def affiliation_openers(sentence: str, markers: list, named: set, announced: bool) -> tuple[list, bool]:
    """(markers to drop, whether the next line is announced) for a line before the first
    heading.  An affiliation line opens with a number already raised after a name above,
    "¹Department of ...", or follows the line whose closing number announced it.  Only
    there is a number after the closing stop the next affiliation's, not a citation."""
    affiliation = announced or bool(
        (opens := _OPENING_NOTE_RE.match(sentence))
        and set(map(int, re.findall(r"\d+", opens[0].translate(_RAISED_TO_PLAIN)))) <= named)
    found, announces = [], False
    for mk in markers:
        lead = _NOTE_RE.sub("", sentence[:mk.span[0]]).strip()
        tail = _NOTE_RE.sub("", sentence[mk.span[1]:]).strip()
        if mk.kind != "sup" or not set(mk.nums) <= named:
            continue
        if not lead and affiliation:
            found.append(mk)
        elif not tail and lead.endswith(".") and affiliation:
            found.append(mk)
            announces = True
    return found, announces


def keep_title_block(sentence: str, index: int, suppressed: list) -> str:
    """A sentence that glues an author line to the body is read as printed: a unit note
    there ("600 mg³") would claim the title and the byline for a reference."""
    def printed(m: re.Match) -> str:
        unit = is_unit_note(sentence[:m.start()], sentence[m.end():])
        return "³" if unit else m[0]

    kept = re.sub("⟦SUP:3⟧", printed, sentence)
    if kept == sentence or not names_numbers(kept):
        return sentence
    suppressed.append({"marker_raw": "3", "sentence_index": index, "reason": "unit_in_title_block"})
    return kept
