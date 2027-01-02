# tests/test_numeric_bibliography_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for preserving explicit numeric bibliography identities."""

from unittest.mock import patch

import pytest

from core.parse import parse_manuscript
from core.parse.parsing_common import default_parse_references


_ENTRIES = (
    "Alpha, A. First synthetic policy. Journal Alpha 12, 11-14 (2020).",
    "Beta, B. Second synthetic policy. Journal Beta 13, 21-24 (2021).",
    "Gamma, G. Third synthetic policy. Journal Gamma 14, 31-34 (2022).",
)


def test_explicitly_numbered_doi_entry_keeps_its_own_source_identity():
    bibliography = (
        "[1] " + _ENTRIES[0] + "\n"
        "[2] https://doi.org/10.5555/beta.2021\n"
        "[3] " + _ENTRIES[2]
    )
    manuscript = (
        "Introduction\n"
        "This conclusion is supported by published research [1], [2], and [3].\n"
        "\nReferences\n" + bibliography
    )
    with patch.object(
        parse_manuscript, "extract_text", return_value=(manuscript, "txt", {})
    ), patch.object(
        parse_manuscript.manuscript_identity,
        "collect_local_evidence",
        return_value={},
    ):
        parsed, _ = parse_manuscript.parse(__file__, 1, citations_mode="numeric")

    refs = parsed["references"]
    assert [ref["ref_number"] for ref in refs] == [1, 2, 3]
    assert refs[0]["doi"] is None
    assert refs[1]["doi"] == "10.5555/beta.2021"
    assert refs[2]["doi"] is None
    citations = {citation["ref_number"]: citation for citation in parsed["citations"]}
    assert set(citations) == {1, 2, 3}
    assert all(citations[number]["ref_id"] == refs[number - 1]["id"]
               for number in (1, 2, 3))
    assert parsed["_debug"]["orphans"] == []


def test_duplicate_ordinary_label_fails_closed_with_its_label():
    bibliography = (
        "[1] " + _ENTRIES[0] + "\n"
        "[1] " + _ENTRIES[1] + "\n"
        "[2] " + _ENTRIES[2]
    )

    with pytest.raises(ValueError, match=r"duplicate.*label.*1"):
        default_parse_references(bibliography)


def test_compact_bracket_labels_preserve_explicit_numbers_and_entry_boundaries():
    examples = (
        (
            "compact ASCII author labels",
            "\n".join(
                f"[{number}]{entry}"
                for number, entry in enumerate(_ENTRIES, 1)
            ),
            [1, 2, 3],
            list(_ENTRIES),
        ),
        (
            "compact Unicode author label",
            "[1]Étoile, E. Synthetic Unicode source. Journal One 1, 1-2 (2020).",
            [1],
            ["Étoile, E. Synthetic Unicode source. Journal One 1, 1-2 (2020)."],
        ),
        (
            "compact quoted title label",
            "[1]“Synthetic quoted title.” Journal One 1, 1-2 (2020).",
            [1],
            ["“Synthetic quoted title.” Journal One 1, 1-2 (2020)."],
        ),
        (
            "space-delimited control",
            "\n".join(
                f"[{number}] {entry}"
                for number, entry in enumerate(_ENTRIES, 1)
            ),
            [1, 2, 3],
            list(_ENTRIES),
        ),
    )

    for label, bibliography, expected_numbers, expected_entries in examples:
        refs = default_parse_references(bibliography)
        assert [ref["ref_number"] for ref in refs] == expected_numbers, label
        assert [ref["raw_entry"] for ref in refs] == expected_entries, label


def test_auto_docx_compact_markers_bind_to_their_exact_references():
    bibliography = "\n".join(
        f"[{number}]{entry}"
        for number, entry in zip((2, 3, 4), _ENTRIES)
    )
    manuscript = (
        "Introduction\n"
        "The first synthetic finding supports [2].\n"
        "The second synthetic finding supports [3].\n"
        "The third synthetic finding supports [4].\n"
        "\nReferences\n" + bibliography
    )
    with patch.object(
        parse_manuscript, "extract_text", return_value=(manuscript, "docx", {})
    ), patch.object(
        parse_manuscript.manuscript_identity,
        "collect_local_evidence",
        return_value={},
    ):
        parsed, _ = parse_manuscript.parse(__file__, 1, citations_mode="auto")

    assert parsed["manuscript"]["citation_mode"] == "numeric"
    refs_by_number = {ref["ref_number"]: ref for ref in parsed["references"]}
    assert set(refs_by_number) == {2, 3, 4}
    assert [refs_by_number[number]["raw_entry"] for number in (2, 3, 4)] == list(_ENTRIES)
    citations_by_number = {
        citation["ref_number"]: citation for citation in parsed["citations"]
    }
    assert set(citations_by_number) == {2, 3, 4}
    for number in (2, 3, 4):
        assert citations_by_number[number]["ref_id"] == refs_by_number[number]["id"]
    assert parsed["_debug"]["orphans"] == []
    assert parsed["ambiguities"] == []


def test_complete_entries_preserve_literal_numbers_across_a_gap():
    refs = default_parse_references(
        "[1] " + _ENTRIES[0] + "\n"
        "[5] " + _ENTRIES[1] + "\n"
        "[6] " + _ENTRIES[2]
    )

    assert [ref["ref_number"] for ref in refs] == [1, 5, 6]
    assert [ref["title"] for ref in refs] == [
        "First synthetic policy",
        "Second synthetic policy",
        "Third synthetic policy",
    ]


def test_short_complete_list_starting_above_twenty_keeps_literal_numbers():
    refs = default_parse_references(
        "[21] " + _ENTRIES[0] + "\n"
        "[22] " + _ENTRIES[1] + "\n"
        "[23] " + _ENTRIES[2]
    )

    assert [ref["ref_number"] for ref in refs] == [21, 22, 23]


def test_single_complete_high_numbered_entry_preserves_and_binds_its_label():
    bibliography = "[21] " + _ENTRIES[0]
    manuscript = (
        "Introduction\n"
        "This conclusion is supported by published research [21].\n"
        "\nReferences\n" + bibliography
    )
    with patch.object(
        parse_manuscript, "extract_text", return_value=(manuscript, "txt", {})
    ), patch.object(
        parse_manuscript.manuscript_identity,
        "collect_local_evidence",
        return_value={},
    ):
        parsed, _ = parse_manuscript.parse(__file__, 1, citations_mode="numeric")

    reference = parsed["references"][0]
    citation = parsed["citations"][0]
    assert reference["ref_number"] == 21
    assert citation["ref_number"] == 21
    assert citation["ref_id"] == reference["id"]


def test_unnumbered_standalone_doi_continuation_still_merges():
    refs = default_parse_references(
        "Smith, J. A title without identifiers. Some Publisher, 2019.\n"
        "10.1038/s41586-022-05543-x"
    )

    assert len(refs) == 1
    assert refs[0]["doi"] == "10.1038/s41586-022-05543-x"


def test_non_bibliographic_high_number_candidates_do_not_open_entries():
    refs = default_parse_references(
        "[21] 2019. This is only a year line.\n"
        "[22] pp. 31-45 is only a locator.\n"
        "[23] Continued page furniture."
    )

    assert [ref["ref_number"] for ref in refs] != [21, 22, 23]


def test_wrapped_locator_marker_remains_inside_its_author_year_entry():
    bibliography = "\n".join(
        [
            "Alvarez, A. (2018). A first study. Journal of Examples, 12, 10-19.",
            "Bennett, B. (2019). A second study. Journal of Examples, 13, 20-29.",
            "Carter, C. (2020). A third study. Journal of Examples, 14, 30-39.",
            "Dawson, D. (2021). A fourth study. Journal of Examples, 15, 40-49.",
            "Elwood, A. (2015). A locator-continuation study. Neural Examples, 2:02-92-769-",
            "1. doi: 10.1000/example-locator",
            "Ito, I. (2022). A fifth study. Journal of Examples, 16, 50-59.",
            "Khan, K. (2023). A sixth study. Journal of Examples, 17, 60-",
            "239. doi: 10.1000/later-range",
        ]
    )

    refs = default_parse_references(bibliography)

    locator_entry = next(ref for ref in refs if "Elwood" in ref["raw_entry"])
    assert "1. doi: 10.1000/example-locator" in locator_entry["raw_entry"]
    assert not any(ref["raw_entry"].lstrip().startswith("1. doi:") for ref in refs)
    assert "239. doi: 10.1000/later-range" in refs[-1]["raw_entry"]


def test_numbered_page_range_tail_with_doi_is_not_an_independent_source():
    bibliography = (
        "[1] Alpha, A. First synthetic policy. Journal Alpha 293 (2203-\n"
        "2209) (2020). https://doi.org/10.5555/alpha\n"
        "[2] " + _ENTRIES[1]
    )
    refs = default_parse_references(bibliography)
    assert [ref["ref_number"] for ref in refs] == [1, 2]
    assert "2209) (2020). https://doi.org/10.5555/alpha" in refs[0]["raw_entry"]
    assert refs[0]["doi"] == "10.5555/alpha"
    assert refs[1]["raw_entry"] == _ENTRIES[1]


def test_unordered_high_locator_markers_do_not_truncate_author_year_entries():
    bibliography = "\n".join(
        f"{page_end}.\n{entry}"
        for page_end, entry in zip((340, 526, 396), _ENTRIES)
    )

    refs = default_parse_references(bibliography)

    assert len(refs) == 3
    assert [ref["ref_number"] for ref in refs] == [1, 2, 3]
    assert [ref["year"] for ref in refs] == [2020, 2021, 2022]
    for reference, surname in zip(refs, ("Alpha", "Beta", "Gamma")):
        assert surname + "," in reference["raw_entry"]
