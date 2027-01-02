#!/usr/bin/env python3
# tests/test_parse_numbering_ends.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A numbered reference list ends where its numbering ends.

Whatever follows the last entry — an appendix, a table dump, ViT's attention
visualisations — is not a reference.  While it sits inside the bibliography its
citations are invisible: ViLT's appendix cites twelve references that the parser
reported as "never cited", because it never read the sentences citing them.

The two existing detectors miss it: the appendix opens with "A. Variants", a
heading no list contains, and its two-column lines are too short to read as
prose.  The numbering is the structure that is actually there.

The guards matter more than the rule: cutting a reference list short *loses*
references, which is worse than the appendix bleed it fixes.
"""

from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse.parsing_common import _find_biblio_end_index, default_split_body_bibliography


def _entries(first: int, last: int) -> list[str]:
    """A numbered list in the two-column shape: short lines, wrapped entries."""
    out = []
    for n in range(first, last + 1):
        out.append(f"[{n}] A. Author, B. Author, and C. Author.")
        out.append(f"Some paper title number {n} for the venue.")
        out.append(f"In Proceedings of the Conference, 20{10 + n % 10}.")
    return out


def test_the_appendix_after_the_last_entry_is_not_bibliography():
    lines = _entries(1, 8) + [
        "",
        "A. Variants",
        "Within this appendix, we present architectural details of",
        "our variants in Tables 5 and 6.",
        "We used the timm package [43] for our experiments.",
    ]
    assert _find_biblio_end_index(lines) == lines.index("A. Variants")


def test_the_last_entry_is_not_cut_in_half():
    lines = _entries(1, 8) + ["", "Appendix", "prose"]
    end = _find_biblio_end_index(lines)
    kept = [ln for ln in lines[:end] if ln.strip()]
    # every line of entry [8] — its authors, its wrapped title, its venue — stays.
    assert kept[-3].startswith("[8]")
    assert kept[-2].startswith("Some paper title number 8")
    assert kept[-1].startswith("In Proceedings")


def test_a_list_that_runs_to_the_end_of_the_document_has_no_end():
    assert _find_biblio_end_index(_entries(1, 8)) is None


def test_nothing_is_cut_when_entries_could_still_follow():
    # The number tracker lost the sequence (a jump from 5 to 9): the rest of the
    # list is below the candidate cut, and dropping it would lose 4 references.
    lines = _entries(1, 5) + ["", "Some prose that is not an entry."] + _entries(9, 12)
    assert _find_biblio_end_index(lines) is None


def test_an_interposed_block_is_not_the_end():
    # A two-column PDF drops Acknowledgments in the middle of the list; the
    # references resume below, so the list is not over.
    lines = (_entries(1, 5)
             + ["", "Acknowledgments", "We thank the reviewers for their comments."]
             + _entries(6, 10))
    assert _find_biblio_end_index(lines) is None


def test_an_unnumbered_bibliography_is_left_to_the_other_detectors():
    lines = ["Author, A. (2020). A title. Journal, 1(2):3-4."] * 8 + ["", "Appendix A", "prose"]
    # No numbered spine: method C must not fire on its own.  (Method A still may,
    # on the heading — that is its job, not this rule's.)
    end = _find_biblio_end_index(lines)
    assert end is None or lines[end] == "Appendix A"


def _authoryear_entries() -> list[str]:
    return [f"Author{n}, A. (202{n % 5}). A reference title {n}. Journal."
            for n in range(1, 6)]


def test_authoryear_appendix_table_is_returned_to_body():
    text = "\n".join([
        "Claim in the manuscript (Author1 2021).",
        "References",
        *_authoryear_entries(),
        # ViT's column order puts the table before the APPENDIX heading.
        "Models", "Dataset", "Epochs", "Base LR", "LR decay", "Weight decay",
        "Dropout", "ViT-B/16", "JFT-300M", "12", "8e-4", "linear", "0.1",
        "Table 3: Hyperparameters for training.",
        "APPENDIX A",
    ])
    body, biblio, _debug, end = default_split_body_bibliography(text)
    assert end == 5
    assert "Models" not in biblio
    assert "Table 3: Hyperparameters for training." in body
    assert "APPENDIX A" in body


def test_authoryear_appendix_heading_cuts_at_the_heading_without_resuming_list():
    # An Appendix heading ends the author-year bibliography if no citations resume
    # below it. This guards the BERT regression: its "Appendix B" is prose
    # (GLUE-task descriptions) carrying citations found nowhere else, and cutting
    # at the heading restores them to the body.
    lines = _authoryear_entries() + ["APPENDIX A", "A caption mentions Table 1 only."]
    assert _find_biblio_end_index(lines) == 5


def test_authoryear_appendix_heading_resumes_if_list_continues_below():
    # When an Appendix token is present but an author-year bibliography genuinely
    # resumes below it (the token was inside a reference's title or venue, not
    # marking a real appendix), the cut does not fire early.
    lines = (_authoryear_entries()
             + ["APPENDIX A", "A caption mentions Table 1 only."]
             + _authoryear_entries())  # 5 more entries form a strong spine below
    assert _find_biblio_end_index(lines) is None


def test_authoryear_multiline_quoted_appendix_for_heading_ends_bibliography():
    for opening, closing in (("“", "”"), ('"', '"')):
        # This is BERT's actual three-line extraction shape.
        lines = _authoryear_entries() + [
            f"Appendix for {opening}BERT: Pre-training of",
            "Deep Bidirectional Transformers for",
            f"Language Understanding{closing}",
            "Supplementary details follow.",
        ]
        assert _find_biblio_end_index(lines) == len(_authoryear_entries())


def test_authoryear_quoted_appendix_for_heading_is_not_end_when_refs_resume():
    lines = _authoryear_entries() + [
        "Appendix for “BERT: Pre-training of",
        "Deep Bidirectional Transformers for",
        "Language Understanding”",
        "Author6, A. (2021). A later reference. Journal.",
    ]
    assert _find_biblio_end_index(lines) is None


def test_authoryear_quoted_appendix_for_heading_ignores_later_intext_citation():
    lines = _authoryear_entries() + [
        "Appendix for “BERT: Pre-training of",
        "Deep Bidirectional Transformers for",
        "Language Understanding”",
        "Dataset (Rajpurkar et al., 2016) which has been converted for evaluation.",
    ]
    assert _find_biblio_end_index(lines) == len(_authoryear_entries())


def test_authoryear_bibliographic_appendix_for_phrase_is_not_heading():
    lines = _authoryear_entries() + [
        'Author6, A. (2021). Appendix for "BERT" methods. Journal.',
    ]
    assert _find_biblio_end_index(lines) is None


def test_authoryear_quoted_appendix_for_without_close_is_not_heading():
    lines = _authoryear_entries() + [
        "Appendix for “BERT: Pre-training of",
        "Deep Bidirectional Transformers for",
        "Language Understanding",
    ]
    assert _find_biblio_end_index(lines) is None


def test_authoryear_quoted_appendix_for_with_bibliographic_continuation_is_not_heading():
    lines = _authoryear_entries() + [
        "Appendix for “BERT: Pre-training of",
        "Deep Bidirectional Transformers for",
        "Language Understanding” (2021). Journal.",
    ]
    assert _find_biblio_end_index(lines) is None
