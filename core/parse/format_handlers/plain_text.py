#!/usr/bin/env python3
# core/parse/format_handlers/plain_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Format handler for plain-text manuscripts — PDF, TXT, DOCX.

All three extractors produce space-aligned text.  Table detection here
uses three conservative layout signals:

* **Decimal density** — benchmark tables have many floating-point
  numbers crammed into one "sentence" with very little prose.
* **Compact percentage row** — a line-preserving backend may expose one
  model/citation/score row at a time, with one decimal but very little prose.
* **One study per row** — a summary table of the included studies has no
  scores at all, only author, year, citation and whole numbers or names.

``&`` column separators are **not** a plain-text table signal (they
indicate LaTeX markup or prose like "Smith & Jones"); plain-text tables
are detected by the signals above only.  The ``&`` signal lives exclusively
in the LaTeX format handler, where it is a reliable artefact of the
extractor output.
"""

from __future__ import annotations

import re
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

FORMATS = ["pdf", "txt", "docx"]

# Two or more decimal numbers like 28.4, 91.5, 0.123 — common in benchmark
# tables, rare in prose sentences.
_DECIMAL_RE = re.compile(r"\b\d+\.\d+\b")
_FINITE_PREDICATIVE_VERB_RE = re.compile(
    rf"\b(?:{any_of(word_list('manuscript_words', 'verbs_of_a_sentence'))})\b",
    re.IGNORECASE,
)
_BASE_PREDICATIVE_VERB_RE = re.compile(
    rf"\b(?:{any_of(word_list('manuscript_words', 'verbs_of_a_sentence_after_an_auxiliary'))})\b",
    re.IGNORECASE,
)
_COMPACT_SCORE_HEADER_RE = re.compile(
    r"^\s*[A-Z][A-Za-z0-9_-]*\s+"
    rf"(?:{any_of(word_list('manuscript_words', 'measures_in_table_headers'))})\b"
)


# A results sentence ("The hazard ratio for death was 0.56 in A [3], ...") has a run
# of lowercase words AND a lowercase finite verb.  Deliberately narrower than
# _has_predicative_verb/_fragment_is_prose: column headers such as "Method Dev scores
# Test scores BiLSTM [3] 91.2 ..." hold lowercase nouns ("scores") that
# those read as verbs, and the row must stay suppressed.
# Present-tense forms count too ("Smith (2019) reports 44.8% ..."); "scores" does
# not, being the usual column-header noun ("Dev scores Test scores").  "reports" is
# a verb here on purpose: a column header naming reports is rarer than a sentence.
_PROSE_FINITE_VERB_RE = re.compile(
    rf"\b(?:{any_of(word_list('manuscript_words', 'verbs_of_a_results_sentence'))})\b")
# A lowercase past-tense "-ed" word is a finite verb too ("differed", "ranged",
# "remained") unless it is a participle that typically heads a table column
# ("adjusted", "pooled", "observed", ...).  "-eed" words (speed, need) are no verb.
# After a determiner the "-ed" word is attributive ("the proposed network"), no verb;
# so is a hyphenated compound modifier ("attention-based", "pre-trained", "fine-tuned",
# "placebo-controlled", "double-blinded").
_PROSE_PAST_TENSE_RE = re.compile(
    r"(?<!-)(?<!\b[Tt]he )(?<!\b[Aa] )(?<!\b[Aa]n )(?<!\b[Oo]ur )(?<!\b[Tt]his )(?<!\b[Ii]ts )"
    r"\b(?![a-z]*eed\b)[a-z]{3,}ed\b")
_HEADER_PARTICIPLES = frozenset(word_list("manuscript_words", "participles_in_table_headers"))
# A header participle right after a marker or "et al." is a verb ("the first study [3]
# controlled 12.5 of 20.1 variables"), not a column header.
_AFTER_MARKER_RE = re.compile(r"(?:\]|⟧|\bet\s+al\.?)\s+$")


def reads_as_result_prose(sentence: str) -> bool:
    """True for a stated result, not a flattened table row, whatever its decimals.

    Needs a run of five lowercase words AND a lowercase finite verb (the closed
    list above, or a past-tense "-ed" word that is not a header participle).  A row
    of names, scores and a few labels has neither.  Public: the one predicate for
    plain-text and author-year table suppression (this module is loadable
    standalone, so it imports nothing from the citation schemes).
    """
    words = [w for w in re.findall(r"[A-Za-zÀ-ÿ]{3,}", sentence)
             if w.islower() and w not in {"and", "vs"}]
    if len(words) < 5:
        return False
    if _PROSE_FINITE_VERB_RE.search(sentence):
        return True
    return any(m.group(0) not in _HEADER_PARTICIPLES
               or _AFTER_MARKER_RE.search(sentence[:m.start()])
               for m in _PROSE_PAST_TENSE_RE.finditer(sentence))


def _has_predicative_verb(sentence: str) -> bool:
    if _COMPACT_SCORE_HEADER_RE.search(sentence):
        return False
    if _FINITE_PREDICATIVE_VERB_RE.search(sentence):
        return True
    base = _BASE_PREDICATIVE_VERB_RE.search(sentence)
    first_word = re.search(r"[A-Za-z]+", sentence)
    # A compact table label commonly begins with "Score" or "Report".
    # The same word after an explicit subject ("models score ...") is a verb.
    return bool(base and first_word and base.start() != first_word.start())


# "Wei, 1980[10] China 121 27 94 Papazoglou, 1994[11] Greece 310": what stands between
# two citations is the rest of one row and the author who opens the next.
_AUTHOR_OPENING_A_ROW_RE = re.compile(
    r"(?:\bet\s+al\.?|\bal\.|\b[^\W\d_][\w'\u2019-]+,?\s+(?:19|20)\d\d[a-z]?)\s*$")


def _lists_one_study_per_row(sentence: str, markers: list) -> bool:
    """True when most citations are separated by table cells, never by a sentence.

    A sentence that cites several studies joins them with punctuation or with a
    lowercase word ("Smith et al. [5], Jones et al. [6] and ..."): neither may
    stand between two rows, "et al." apart.  A word of a script without capitals
    counts as lowercase.
    """
    if len(markers) < 4:
        return False
    ordered = sorted(marker.span for marker in markers)
    rows = 0
    for (_, end), (start, _) in zip(ordered, ordered[1:]):
        cells = sentence[end:start]
        rows += bool(
            re.match(r"\s+[^\W_]", cells)
            and re.search(r"\d", cells)
            and _AUTHOR_OPENING_A_ROW_RE.search(cells[-80:])
            and all(word in {"et", "al"} for word in re.findall(r"\b[^\W\d_]+\b", cells)
                    if word == word.lower())
        )
    return rows >= 3 and 2 * rows >= len(ordered) - 1


def is_table_row(sentence: str, markers: list) -> bool:
    """Plain-text table row: score layout, or one study per row.

    ``&`` column separators are **not** a plain-text table signal — they
    indicate LaTeX markup or prose like "Smith & Jones".  The ``&`` signal
    lives exclusively in the LaTeX format handler.

    **Decimal density** — at least two floating-point numbers (``28.4``,
    ``91.5``) with low alphabetic content:
    * **< 30 % alpha** — sparse text (few labels, mostly numbers):
      a single marker is enough.
    * **30–65 % alpha** — moderate text load (PDF mush): requires **≥ 3
      citation markers** as a second confirmation, and is never applied to a
      sentence that reads as prose (lowercase words and a finite verb).
    * **≥ 65 % alpha** — prose; never suppressed.
    """
    if not markers:
        return False

    alpha = sum(1 for c in sentence if c.isalpha())
    total = len(sentence) or 1
    ratio = alpha / total

    # Signal: decimal density (benchmark tables)
    decimals = len(_DECIMAL_RE.findall(sentence))
    if decimals >= 2:
        if ratio < 0.30:
            return True
        # PDF mush: moderate alpha from concatenated labels but many markers
        # A results sentence ("The hazard ratio was 0.56 in A [3], 0.64 in B [4]
        # and ...") is prose, not a flattened row: it has lowercase running text
        # and a finite verb (reads_as_result_prose).  A row of labels and
        # numbers has neither, and stays suppressed.
        if (len(markers) >= 3 and ratio < 0.65
                and not reads_as_result_prose(sentence)):
            return True

    if decimals >= 1 and "%" in sentence and _COMPACT_SCORE_HEADER_RE.search(sentence):
        return True

    # A line-preserving PDF backend can expose one compact benchmark row per
    # sentence instead of folding the whole table together.  Such rows often
    # contain only a model label, one citation and one percentage
    # (``ResNet50 [16] 77.15%``), so decimal *density* never gets a chance to
    # fire.  Keep this deliberately narrow: a percentage is mandatory and the
    # row must remain mostly non-alphabetic.  Ordinary prose that reports one
    # score has a much higher alphabetic ratio and stays verifiable.
    if (
        decimals >= 1
        and "%" in sentence
        and ratio < 0.40
        and not _has_predicative_verb(sentence)
    ):
        return True

    return _lists_one_study_per_row(sentence, markers)
