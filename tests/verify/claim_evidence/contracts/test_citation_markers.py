# tests/verify/claim_evidence/contracts/test_citation_markers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from core.verify.claim_evidence.contracts.citation_markers import (
    OTHER_REFERENCE,
    THIS_SOURCE,
    THIS_SOURCE_AND_OTHERS,
    annotate_jury1_markers,
)


def _row(claim_id, sentence, marker, *, numbers=(1,), at=None, context=None,
         display=None):
    shown = marker if display is None else display
    start = sentence.find(shown) if at is None else at
    known = start is not None and start >= 0
    return {
        "claim_id": claim_id,
        "sentence": sentence,
        "context_window": context or sentence,
        "marker_raw": marker,
        "marker_start": start if known else None,
        "marker_end": start + len(shown) if known else None,
        "marker_display": shown if known else None,
        "marker_numbers": list(numbers),
    }


def _annotate(row, rows, context=None):
    return annotate_jury1_markers(
        row["claim_id"], row["sentence"], context or row["context_window"],
        row["marker_raw"], rows)


def test_single_group_marks_this_source():
    row = _row("a", "Water boils at 100 C [1].", "[1]")
    out = _annotate(row, [row])
    assert out.claim == f"Water boils at 100 C {THIS_SOURCE}."
    assert out.claim_context == out.claim
    assert out.citation_marker == THIS_SOURCE


def test_multi_number_group_marks_this_source_and_others():
    row = _row("a", "Water boils [1, 2].", "[1, 2]", numbers=(1, 2))
    out = _annotate(row, [row])
    assert out.claim == f"Water boils {THIS_SOURCE_AND_OTHERS}."
    assert out.citation_marker == THIS_SOURCE_AND_OTHERS


def test_empty_marker_numbers_with_offsets_is_single():
    row = _row("a", "As shown (Smith, 2020).", "(Smith, 2020)", numbers=())
    assert _annotate(row, [row]).citation_marker == THIS_SOURCE


def test_author_year_group_with_unresolved_cite_marks_this_source_and_others():
    # "(Rossi 2020; Bianchi 2021)": only Rossi resolved, but the group cites two works.
    row = _row("a", "As shown (Rossi 2020; Bianchi 2021).", "(Rossi 2020; Bianchi 2021)", numbers=(1,))
    row["cite_count"] = 2
    out = _annotate(row, [row])
    assert out.claim == f"As shown {THIS_SOURCE_AND_OTHERS}."
    assert out.citation_marker == THIS_SOURCE_AND_OTHERS


def test_invalid_or_smaller_cite_count_keeps_marker_numbers_rule():
    sentence = "As shown (Rossi 2020; Bianchi 2021)."
    marker = "(Rossi 2020; Bianchi 2021)"
    for count in (None, "2", True, -1, 1, 0):
        row = _row("a", sentence, marker, numbers=(1,))
        row["cite_count"] = count
        assert _annotate(row, [row]).citation_marker == THIS_SOURCE
    row = _row("a", sentence, marker, numbers=(1, 2))
    row["cite_count"] = 1
    assert _annotate(row, [row]).citation_marker == THIS_SOURCE_AND_OTHERS


def test_two_groups_mark_this_and_other_right_to_left():
    sentence = "A is true [1] and B is true [2, 3] and C [4]."
    first = _row("a", sentence, "[1]")
    second = _row("b", sentence, "[2, 3]", numbers=(2, 3))
    third = _row("c", sentence, "[4]", numbers=(4,))
    rows = [first, second, third]
    out = _annotate(second, rows)
    assert out.claim == (
        f"A is true {OTHER_REFERENCE} and B is true {THIS_SOURCE_AND_OTHERS}"
        f" and C {OTHER_REFERENCE}.")
    assert out.citation_marker == THIS_SOURCE_AND_OTHERS
    assert _annotate(first, rows).claim == (
        f"A is true {THIS_SOURCE} and B is true {OTHER_REFERENCE}"
        f" and C {OTHER_REFERENCE}.")


def test_missing_offsets_stay_raw():
    sentence = "A [1] and B [2]."
    own = _row("a", sentence, "[1]")
    sibling = _row("b", sentence, "[2]", at=None)
    sibling["marker_start"] = sibling["marker_end"] = None
    out = _annotate(own, [own, sibling])
    assert out.claim == f"A {THIS_SOURCE} and B [2]."
    lost = dict(own, marker_start=None, marker_end=None)
    raw = _annotate(lost, [lost, sibling])
    assert raw == (sentence, sentence, "[1]")


def test_offsets_not_matching_marker_stay_raw():
    row = _row("a", "A [1] and B.", "[1]", at=5)
    assert _annotate(row, [row]) == ("A [1] and B.", "A [1] and B.", "[1]")


def test_sibling_with_different_sentence_is_ignored():
    own = _row("a", "A [1] first part.", "[1]")
    other = _row("b", "B [2] second part.", "[2]")
    out = _annotate(own, [own, other])
    assert out.claim == f"A {THIS_SOURCE} first part."


def test_payload_text_differing_from_row_stays_raw():
    row = _row("a", "A [1].", "[1]")
    out = annotate_jury1_markers("a", "A [1] edited.", "A [1] edited.", "[1]", [row])
    assert out == ("A [1] edited.", "A [1] edited.", "[1]")
    assert annotate_jury1_markers("a", "A [1].", "A [1].", "[1]", []) == (
        "A [1].", "A [1].", "[1]")


def test_context_annotated_once_with_offset_shift():
    sentence = "Mid claim [1] here."
    context = "Before [9]. Mid claim [1] here. After [8]."
    row = _row("a", sentence, "[1]", context=context)
    out = _annotate(row, [row])
    assert out.claim_context == (
        f"Before [9]. Mid claim {THIS_SOURCE} here. After [8].")


def test_context_with_duplicated_sentence_stays_raw():
    sentence = "Mid claim [1] here."
    context = f"{sentence} Again: {sentence}"
    row = _row("a", sentence, "[1]", context=context)
    out = _annotate(row, [row])
    assert out.claim == f"Mid claim {THIS_SOURCE} here."
    assert out.claim_context == context


def test_joined_author_year_marker_is_annotated_through_attested_display_text():
    sentence = "BERT builds on ELMo (Peters et al., 2018a; Radford et al., 2018)."
    joined = "(Peters et al., 2018a); (Radford et al., 2018)"
    row = _row("a", sentence, joined, numbers=(1, 2),
               display="(Peters et al., 2018a; Radford et al., 2018)")
    out = _annotate(row, [row])
    assert out.claim == f"BERT builds on ELMo {THIS_SOURCE_AND_OTHERS}."
    assert out.citation_marker == THIS_SOURCE_AND_OTHERS


def test_display_text_not_matching_slice_stays_raw():
    sentence = "BERT builds on ELMo (Peters et al., 2018a; Radford et al., 2018)."
    row = _row("a", "x", "(A); (B)", display="(A; B)")
    row.update(sentence=sentence, context_window=sentence,
               marker_start=0, marker_end=len("(A; B)"))
    assert _annotate(row, [row]) == (sentence, sentence, "(A); (B)")
