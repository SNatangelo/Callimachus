#!/usr/bin/env python3
# core/parse/manuscript_claims.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Citation-marker grouping, fragment scoping and claim construction (moved verbatim from parse_manuscript)."""

import re
import uuid

try:
    from core.parse.ranges import RANGE_DASHES
    from core.parse.provenance.markers import (
        STRUCTURAL_TABLE_SENTINEL, STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
    )
except ImportError:  # direct file execution
    from ranges import RANGE_DASHES
    from provenance.markers import (
        STRUCTURAL_TABLE_SENTINEL, STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
    )
try:
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from word_lists import word_list


# Protected abbreviations: a period here does NOT end the sentence.
# Numeric citation marker. The sentinel ⟦SUP:...⟧ is injected for superscript runs
# (see _docx_text).
# Numbers limited to 1-3 digits: "(2020)" or "[2020]" is almost certainly a year,
# not a citation (bibliographies with >999 entries: out of scope, documented).
_DASH = RANGE_DASHES
MARKER_RE = re.compile(
    rf"(?P<brk>\[(?P<brk_n>\d{{1,3}}\]\s*[{_DASH}]\s*\[\d{{1,3}}|"
    rf"\d{{1,3}}(?:\s*[{_DASH}]\s*\d{{1,3}}|\s*[,;]\s*\d{{1,3}})*)\])"
    rf"|(?P<par>\((?P<par_n>\d{{1,3}}(?:\s*[{_DASH}]\s*\d{{1,3}}|\s*[,;]\s*\d{{1,3}})*)\))"
    rf"|(?P<sup>⟦SUP:(?P<sup_n>[\d,{_DASH}]+)⟧)"
)

# Fragment-level guards: when a sentence-fragment after marker removal starts
# with one of these syntactic glue words or phrases, the split is abandoned —
# the claim keeps the whole sentence as context.  They must be matched as
# tokens, never as raw prefixes: "in" must not catch "increased".
_FRAGMENT_CONJUNCTION_STARTS = frozenset(word_list("manuscript_words", "claim_continues_after"))

# Author-year builders may pre-cluster a subsequent marker group that begins
# in the middle of the same grammatical proposition ("..., which ... (B,
# 2021)" or "..., is ... (B, 2021)").  This is deliberately *not* a generic
# fragment fallback: numeric/MLA/DOI markers keep their historical per-group
# scoping even when the prose contains a relative clause.
_FRAGMENT_RELATIVE_STARTS = frozenset(word_list("manuscript_words", "relative_pronouns"))
_FRAGMENT_DEPENDENT_STARTS = _FRAGMENT_RELATIVE_STARTS | frozenset(
    word_list("manuscript_words", "claim_verbs_after_a_break"))


def _leading_fragment_phrases(text: str) -> frozenset[str]:
    """Return the first one- and two-token phrases in a fragment.

    Fragment fallback must use lexical tokens rather than raw string prefixes:
    ``in contrast`` is a dependent opener, while ``increased`` is a complete
    word that may begin an independently verifiable clause.
    """
    tokens = re.findall(r"[a-z]+(?:[-’'][a-z]+)*", text.lower())
    phrases = set(tokens[:1])
    if len(tokens) >= 2:
        phrases.add(" ".join(tokens[:2]))
    return frozenset(phrases)


_RELATIVE_COORDINATOR_RE = re.compile(
    r"\b(?:and|or|but|while|whereas)\b", re.IGNORECASE)


def _coalesce_dependent_marker_groups(sentence: str, groups: list[list],
                                      group_spans: list[tuple]) -> tuple[list[list], list[tuple]]:
    """Join adjacent author-year groups only for a direct dependent fragment.

    This conservative repair is for author-year parser splits where the next
    group begins with an exact relative/copular continuation.  Postposed
    numeric/MLA/DOI marker groups stay source-specific: a relative can modify
    an earlier noun phrase without making every later citation co-owned.
    """
    if len(groups) < 2 or len(groups) != len(group_spans):
        return groups, group_spans
    clustered_groups: list[list] = []
    clustered_spans: list[tuple] = []
    for index, (group, span) in enumerate(zip(groups, group_spans)):
        dependent = False
        if index:
            previous_end = group_spans[index - 1][1]
            fragment_end = span[1] if index < len(group_spans) - 1 else len(sentence)
            fragment = sentence[previous_end:fragment_end].strip().strip(",;:").strip()
            stripped = MARKER_RE.sub(" ", fragment).strip()
            lead = _leading_fragment_phrases(stripped)
            leading_relative = bool(_FRAGMENT_RELATIVE_STARTS.intersection(lead))
            leading_dependent = bool(_FRAGMENT_DEPENDENT_STARTS.intersection(lead))
            leading_continues = leading_dependent and (
                not leading_relative or not _RELATIVE_COORDINATOR_RE.search(fragment))
            dependent = leading_continues
        if dependent:
            clustered_groups[-1].extend(group)
            clustered_spans[-1] = (clustered_spans[-1][0], span[1])
        else:
            clustered_groups.append(list(group))
            clustered_spans.append(span)
    return clustered_groups, clustered_spans


class Marker:
    """One citation marker occurrence: raw text, numbers, span, marker kind."""
    __slots__ = ("raw", "nums", "span", "kind")

    def __init__(self, raw, nums, span, kind):
        self.raw, self.nums, self.span, self.kind = raw, nums, span, kind


def _display(sentence: str) -> str:
    """Converts superscript sentinels back to readable form for the report."""
    sentence = sentence.replace(STRUCTURAL_TABLE_SENTINEL, "").replace(
        STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL, ""
    )
    return re.sub(rf"⟦SUP:([\d,{_DASH}]+)⟧", r"[\1]", sentence)


# Glue between two markers that cite together: only punctuation/conjunctions
# ("[1], [2]", "[1] and [2]") — any real word in between separates the groups.
_MARKER_GLUE_RE = re.compile(r"^[\s,;&]*(?:(?:and|e|und|et)\s+)?[\s,;&]*$", re.IGNORECASE)


def _group_markers(sentence: str, markers: list) -> list[list]:
    """Adjacent markers (separated only by punctuation/'and') form one group:
    they cite the same statement. Markers with prose in between scope
    different fragments and become separate groups."""
    groups = [[markers[0]]]
    for mk in markers[1:]:
        between = sentence[groups[-1][-1].span[1]:mk.span[0]]
        if _MARKER_GLUE_RE.match(between):
            groups[-1].append(mk)
        else:
            groups.append([mk])
    return groups


# What may directly follow a marker group that CLOSES its clause: clause punctuation
# or a contrast/coordinating word.  Anything else ("that ...", "showed ...") means
# the group sits mid-clause and the assertion it cites comes AFTER it.
_CLAUSE_CLOSER_RE = re.compile(
    r"^\s*(?:[,;:.!?)\]\"'”’—–]|"
    r"(?:and|or|but|while|whilst|whereas|although|though|however|yet|"
    r"versus|vs)\b)", re.IGNORECASE)


# A capitalised word that is the start of a NAME ("Jones et al.", "Jones and Lee",
# "Jones,", "Jones's"), not of a new clause.
_NAME_AFTER_MARKER_RE = re.compile(
    r"\s*[A-ZÀ-Þ][\w'’-]*(?:\.|,|[’']s\b|\s+(?:et\s+al|and|&)\b)")


def _fragment_texts(sentence: str, group_spans: list[tuple], *,
                    exact_openers: bool = False) -> tuple[list[str], bool]:
    """One text fragment per marker group: from the end of the previous group
    to the end of this group (the last fragment runs to the end of the
    sentence). Returns (fragments, split_applied). Falls back to the whole
    sentence for EVERY group when any fragment would carry fewer than two
    words — the split must never produce a claim with no verifiable text."""
    if len(group_spans) == 1:
        return [sentence], False
    author_year_groups = any(
        re.search(r"\b(?:19|20)\d{2}[a-z]?\b", sentence[start:end], re.I)
        for start, end in group_spans
    )
    # Fail closed: a marker that precedes its claim ("It was reported [1] that ...")
    # makes the per-group cut hand the assertion to the NEXT group.  Split only when
    # every non-final group ends its clause; otherwise each group keeps the sentence.
    # The guard applies to every scheme (unlike the opener matching below, which is
    # tightened only for numeric/author-year).  A capital right after the marker
    # opens a new clause (a full stop the source dropped) UNLESS it starts a name:
    # "... by Smith [1] Jones et al. found harm [2]" is one proposition.
    for gi in range(len(group_spans) - 1):
        after = sentence[group_spans[gi][1]:group_spans[gi + 1][0]]
        dropped_stop = (re.match(r"\s*[A-ZÀ-Þ]", after)
                        and not _NAME_AFTER_MARKER_RE.match(after))
        if not (_CLAUSE_CLOSER_RE.match(after) or dropped_stop):
            return [sentence] * len(group_spans), False
    frags, start = [], 0
    for gi, (g_start, g_end) in enumerate(group_spans):
        end = g_end if gi < len(group_spans) - 1 else len(sentence)
        frags.append(sentence[start:end].strip().strip(",;:").strip())
        start = end
    for frag in frags:
        words = re.findall(r"[A-Za-zÀ-ÿ]{2,}", MARKER_RE.sub(" ", frag))
        if len(words) < 2:
            return [sentence] * len(group_spans), False
        # A short marker fragment cannot express a predicate safely.  In
        # particular, comparative openers ("Unlike X ...") are the left half
        # of one claim, not independent predicate-less claims.
        stripped = MARKER_RE.sub(" ", frag).strip().lower()
        # A short fragment is unsafe only when it is also predicate-less.
        # Ordinary coordinated prose ("while beta collapsed ...") must keep
        # the historical per-marker split; comparative shells such as
        # "Unlike Peters ..." are the fragments this guard is meant to merge.
        has_predicate = re.search(
            r"\b(?:is|are|was|were|be|been|use|used|apply|applied|"
            r"show|shows|make|makes|allow|allows|achieve|achieves|"
            r"increase|increased|decrease|decreased|collapse|collapsed|"
            r"rise|rose|fall|fell|drop|dropped|train|trained|describe|described)\w*\b",
            stripped, re.I)
        explicit_predicate = re.search(
            r"\b(?:am|is|are|was|were|has|have|had|do|does|did|"
            r"can|could|will|would|shall|should|may|might|must|"
            r"use|used|uses|apply|applied|applies|show|showed|shown|shows|"
            r"make|made|makes|allow|allowed|allows|achieve|achieved|achieves|"
            r"increase|increased|increases|decrease|decreased|decreases|"
            r"improve|improved|improves|report|reported|reports|"
            r"score|scored|scores|train|trained|trains|"
            r"describe|described|describes)\b",
            stripped,
            re.I,
        )
        if (
            len(words) < 8
            and not has_predicate
            and not (author_year_groups and explicit_predicate)
        ):
            return [sentence] * len(group_spans), False
        # M41 tightens opener matching only for the two affected parser
        # schemes (numeric and author-year).  MLA/DOI retain their historical
        # fallback so a grammar calibration cannot alter their certified
        # source-specific claim projection.
        if exact_openers:
            opener = bool(_FRAGMENT_CONJUNCTION_STARTS.intersection(
                _leading_fragment_phrases(stripped)))
        else:
            opener = any(stripped.startswith(conj)
                         for conj in _FRAGMENT_CONJUNCTION_STARTS)
        if opener:
            return [sentence] * len(group_spans), False
        if not re.search(r"[a-z]", MARKER_RE.sub(" ", frag)):
            return [sentence] * len(group_spans), False
    return frags, True


def _claim_structural_provenance(sentences, idx: int, sentence_text=None):
    """Return parser-owned layout lineage for a claim, when the segmenter has it.

    Citation schemes still receive a normal list of strings.  The default
    segmenter enriches that list with physical-layout lineage; custom segmenters
    may omit this observational field.  No content decision is
    made here.
    """
    lineage = getattr(sentences, "lineage", None)
    if not isinstance(lineage, list) or idx >= len(lineage):
        return None
    base = lineage[idx]
    if not isinstance(base, dict):
        return None
    out = dict(base)
    if sentence_text is not None:
        full = " ".join(str(sentences[idx]).split())
        fragment = " ".join(str(sentence_text).split())
        out["claim_text_alignment"] = (
            "exact_subspan" if fragment and fragment in full else "derived_fragment")
    else:
        out["claim_text_alignment"] = "full_segment"
    # Keep a direct data flag for consumers that cannot depend on a particular
    # status vocabulary.  It is purely a consequence of mixed layout kinds.
    out["structural_ambiguous"] = bool(
        out.get("crosses_incompatible_segments")
        or out.get("status") == "ambiguous")
    return out


def _new_claim(manuscript_id, sentences, idx, window, marker_raw, marker_numbers,
               multi, sentence_text=None, scope="sentence", *,
               marker_group_index=None, marker_group_count=None,
               marker_group_text=None):
    """Build one claim and attest the marker topology owned by this parser.

    The offsets are calculated while the parser still owns both the displayed
    claim and its selected marker.  Later verification must consume these
    facts, never rediscover a marker in prose as a repair step.

    ``marker_group_text`` is the group's text as the scheme read it from the
    sentence; ``marker_raw`` may be a joined form of the group's cites that is
    not a substring of the sentence.  The attested span is the group text when
    it occurs exactly once, else ``marker_raw`` when it does; the attested text
    is stored as ``marker_display`` so the span stays checkable by slice
    equality.  When neither is unique the offsets stay None.
    """
    lo = max(0, idx - window)
    hi = min(len(sentences), idx + window + 1)
    displayed_sentence = _display(sentence_text if sentence_text is not None
                                  else sentences[idx])
    displayed_marker = _display(marker_raw)
    marker_display = marker_start = marker_end = None
    for text in (marker_group_text, marker_raw):
        shown = _display(text) if isinstance(text, str) else ""
        if shown and displayed_sentence.count(shown) == 1:
            marker_display = shown
            marker_start = displayed_sentence.find(shown)
            marker_end = marker_start + len(shown)
            break
    claim = {
        "id": f"claim-{uuid.uuid4().hex[:10]}",
        "manuscript_id": manuscript_id,
        "sentence": displayed_sentence,
        "context_window": " ".join(_display(s) for s in sentences[lo:hi]),
        "section": None, "char_start": None, "char_end": None,
        "marker_raw": displayed_marker,
        "marker_numbers": marker_numbers,
        "is_multisource": multi,
        "claim_scope": scope,
        # Custom parser callers may omit group coordinates. Built-in schemes
        # always set the sentence/group facts below.
        "parser_sentence_index": idx,
        "marker_group_index": marker_group_index,
        "marker_group_count": marker_group_count,
        "marker_start": marker_start,
        "marker_end": marker_end,
        "marker_display": marker_display,
    }
    provenance = _claim_structural_provenance(sentences, idx, sentence_text)
    if provenance is not None:
        claim["structural_provenance"] = provenance
    return claim
