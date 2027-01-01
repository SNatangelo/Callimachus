# tests/test_bibliography_heading_selection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import pytest

from core.parse.extractors import pdf
from core.parse.parsing_common import default_split_body_bibliography


_NUMERIC_ENTRIES = """[1] Alpha, A. (2020). First synthetic entry. Journal Alpha, 12(1), 10-20. https://doi.org/10.5555/alpha.2020
[2] Beta, B. (2021). Second synthetic entry. Journal Beta, 13(2), 21-30. https://doi.org/10.5555/beta.2021"""

_AUTHORYEAR_ENTRIES = """Alpha, A. (2020). First synthetic entry. Journal Alpha, 12(1), 10-20.
Beta, B. (2021). Second synthetic entry. Journal Beta, 13(2), 21-30.
Gamma, G. (2022). Third synthetic entry. Journal Gamma, 14(3), 31-40.
Delta, D. (2023). Fourth synthetic entry. Journal Delta, 15(4), 41-50.
Epsilon, E. (2024). Fifth synthetic entry. Journal Epsilon, 16(5), 51-60."""

_OPAQUE_ENTRIES = """[Group-A] Alpha, A. (2020). First synthetic entry. Journal Alpha, 12(1), 10-20.
[Group-B]
Beta, B. (2021). Second synthetic entry. Journal Beta, 13(2), 21-30."""


def _pdf_split(text: str):
    body, cut, bibliography = pdf._split_body_bibliography(text)
    return body, cut, "\n".join(bibliography)


def _common_split(text: str):
    return default_split_body_bibliography(text, meta={})


def test_generic_references_cited_heading_is_recognized_by_both_splits():
    text = f"Introduction text.\n\nREFERENCES CITED\n{_AUTHORYEAR_ENTRIES}"
    heading_index = text.splitlines().index("REFERENCES CITED")

    pdf_body, pdf_cut, pdf_bibliography = _pdf_split(text)
    common_body, common_bibliography, _debug, _end = _common_split(text)

    assert pdf_cut == heading_index
    assert "REFERENCES CITED" not in pdf_body
    assert "Fifth synthetic entry" in pdf_bibliography
    assert "REFERENCES CITED" not in common_body
    assert "Fifth synthetic entry" in common_bibliography


def test_numeric_spine_suppresses_a_later_unsupported_footer_in_both_splits():
    text = (
        "Introduction text.\n\nREFERENCES AND NOTES\n"
        + _NUMERIC_ENTRIES
        + "\n\nREFERENCES\nPublisher rights footer without entries."
    )
    lines = text.splitlines()
    true_heading = lines.index("REFERENCES AND NOTES")
    footer_heading = lines.index("REFERENCES", true_heading + 1)

    pdf_body, pdf_cut, pdf_bibliography = _pdf_split(text)
    common_body, common_bibliography, _debug, _end = _common_split(text)

    assert pdf_cut == true_heading
    assert "[2] Beta" in pdf_bibliography
    assert "Publisher rights footer" in pdf_body
    assert "Publisher rights footer" not in pdf_bibliography
    assert "[2] Beta" in common_bibliography
    assert "Publisher rights footer" in common_body
    assert "Publisher rights footer" not in common_bibliography
    assert footer_heading > true_heading


def test_five_author_year_entries_suppress_a_later_unsupported_footer():
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        + _AUTHORYEAR_ENTRIES
        + "\n\nREFERENCES\nPublisher rights footer without entries."
    )
    lines = text.splitlines()
    true_heading = lines.index("REFERENCES CITED")

    body, cut, bibliography = _pdf_split(text)

    assert cut == true_heading
    assert "Fifth synthetic entry" in bibliography
    assert "Publisher rights footer" in body


def test_valid_opaque_key_spine_suppresses_a_later_unsupported_footer():
    text = (
        "Introduction text.\n\nREFERENCES AND NOTES\n"
        + _OPAQUE_ENTRIES
        + "\n\nREFERENCES\nPublisher rights footer without entries."
    )
    lines = text.splitlines()
    true_heading = lines.index("REFERENCES AND NOTES")

    body, cut, bibliography = _pdf_split(text)

    assert cut == true_heading
    assert "[Group-A]" in bibliography
    assert "[Group-B]" in bibliography
    assert "Publisher rights footer" in body


def test_numbered_continuation_after_repeated_heading_keeps_the_full_list():
    first_entries = _NUMERIC_ENTRIES + (
        "\n[3] Gamma, G. (2022). Third synthetic entry. Journal Gamma, 14(3), 31-40."
    )
    continued_entries = """[4] Delta, D. (2023). Fourth synthetic entry. Journal Delta, 15(4), 41-50.
[5] Epsilon, E. (2024). Fifth synthetic entry. Journal Epsilon, 16(5), 51-60."""
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        + first_entries
        + "\n\nREFERENCES\n"
        + continued_entries
    )
    first_heading = text.splitlines().index("REFERENCES CITED")

    pdf_body, pdf_cut, pdf_bibliography = _pdf_split(text)
    common_body, common_bibliography, _debug, _end = _common_split(text)

    assert pdf_cut == first_heading
    assert all(f"[{number}]" in pdf_bibliography for number in range(1, 6))
    assert "[5] Epsilon" not in pdf_body
    assert all(f"[{number}]" in common_bibliography for number in range(1, 6))


def test_short_author_year_list_after_repeated_heading_continues_the_list():
    # A5 follow-up: entries that go on alphabetically under a repeated heading are
    # the same list; selecting the later heading dropped the five entries above.
    continued_entries = """Zeta, Z. (2025). Sixth synthetic entry. Journal Zeta, 17(6), 61-70.
Eta, E. (2026). Seventh synthetic entry. Journal Eta, 18(7), 71-80."""
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        + _AUTHORYEAR_ENTRIES
        + "\n\nREFERENCES\n"
        + continued_entries
    )
    first_heading = text.splitlines().index("REFERENCES CITED")

    body, cut, bibliography = _pdf_split(text)

    assert cut == first_heading
    assert "Fifth synthetic entry" in bibliography
    assert "Seventh synthetic entry" in bibliography
    assert "Fifth synthetic entry" not in body


def test_later_numbered_list_restarting_after_a_two_entry_list_refuses_the_document():
    # Two numbered lists that both restart at 1 (the earlier one two whole entries):
    # a "[1]" in the text cannot be matched to either (A5 P4); no longer "later wins".
    second_list = """[1] Gamma, G. (2022). Third synthetic entry. Journal Gamma, 14(3), 31-40.
[2] Delta, D. (2023). Fourth synthetic entry. Journal Delta, 15(4), 41-50."""
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        + _NUMERIC_ENTRIES
        + "\n\nREFERENCES\n"
        + second_list
    )

    with pytest.raises(ValueError, match="restart their numbering"):
        _pdf_split(text)


def test_later_author_year_bibliography_continuing_the_alphabet_is_one_list():
    # Alphabetically it goes on from the list above (Epsilon, then Lambda): no way to
    # tell it from the same list, so both are read; the earlier one is not dropped.
    later_entries = """Lambda, L. (2025). Sixth synthetic entry. Journal Lambda, 17(6), 61-70.
Mu, M. (2026). Seventh synthetic entry. Journal Mu, 18(7), 71-80.
Nu, N. (2027). Eighth synthetic entry. Journal Nu, 19(8), 81-90.
Xi, X. (2028). Ninth synthetic entry. Journal Xi, 20(9), 91-100.
Omicron, O. (2029). Tenth synthetic entry. Journal Omicron, 21(10), 101-110."""
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        + _AUTHORYEAR_ENTRIES
        + "\n\nBIBLIOGRAPHY\n"
        + later_entries
    )
    first_heading = text.splitlines().index("REFERENCES CITED")

    pdf_body, pdf_cut, pdf_bibliography = _pdf_split(text)
    common_body, common_bibliography, _debug, _end = _common_split(text)

    assert pdf_cut == first_heading
    assert "First synthetic entry" not in pdf_body
    assert "First synthetic entry" in pdf_bibliography
    assert "Tenth synthetic entry" in pdf_bibliography
    assert "First synthetic entry" in common_bibliography
    assert "Tenth synthetic entry" in common_bibliography


def test_later_independent_opaque_key_bibliography_remains_selected():
    later_entries = """[Section-X] Lambda, L. (2025). Third synthetic entry. Journal Lambda, 17(6), 61-70.
[Section-Y] Mu, M. (2026). Fourth synthetic entry. Journal Mu, 18(7), 71-80."""
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        + _OPAQUE_ENTRIES
        + "\n\nBIBLIOGRAPHY\n"
        + later_entries
    )
    later_heading = text.splitlines().index("BIBLIOGRAPHY")

    pdf_body, pdf_cut, pdf_bibliography = _pdf_split(text)
    common_body, common_bibliography, _debug, _end = _common_split(text)

    assert pdf_cut == later_heading
    assert "[Group-A]" in pdf_body
    assert "[Group-A]" not in pdf_bibliography
    assert "[Section-Y]" in pdf_bibliography
    assert "[Group-A]" in common_body
    assert "[Section-Y]" in common_bibliography


def test_later_single_numeric_entry_after_an_author_year_list_refuses_the_document():
    # A second list of any size under a second heading used to replace the first
    # silently (the first list's entries were lost); A5 P4: refuse, never choose.
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        + _AUTHORYEAR_ENTRIES
        + "\n\nREFERENCES\n"
        "[1] Zeta, Z. (2025). Sixth synthetic entry. Journal Zeta, 17(6), 61-70."
    )

    with pytest.raises(ValueError, match="numbered and an author-year"):
        _pdf_split(text)


def test_later_single_author_year_entry_after_a_numbered_list_refuses_the_document():
    # The later heading used to replace the two numbered entries silently (A5 P4).
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        + _NUMERIC_ENTRIES
        + "\n\nREFERENCES\n"
        "Zeta, Z. (2025). Sixth synthetic entry. Journal Zeta, 17(6), 61-70."
    )

    with pytest.raises(ValueError, match="numbered and an author-year"):
        _pdf_split(text)


def test_later_single_opaque_entry_after_a_numbered_list_refuses_the_document():
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        + _NUMERIC_ENTRIES
        + "\n\nREFERENCES\n"
        "[Group-C] Zeta, Z. (2025). Sixth synthetic entry. Journal Zeta, 17(6), 61-70."
    )

    with pytest.raises(ValueError, match="numbered and an author-year"):
        _pdf_split(text)


def test_prose_mentions_and_contents_rows_are_not_heading_candidates():
    prose = (
        "The phrase References Cited describes a section in this synthetic paper."
    )
    contents = "Contents\nReferences and Notes ........ 14\nMain text follows."

    assert _pdf_split(prose)[1] is None
    assert _pdf_split(contents)[1] is None
    assert _common_split(prose)[3] is None
    assert _common_split(contents)[3] is None


def test_one_off_numbered_prose_does_not_prove_an_earlier_heading_spine():
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        "1. In 2020, one numbered example appears in this paragraph.\n"
        "The surrounding lines are ordinary discussion without a reference run.\n\n"
        "REFERENCES\nPublisher rights footer without entries."
    )
    lines = text.splitlines()
    legacy_last_heading = lines.index("REFERENCES", lines.index("REFERENCES CITED") + 1)

    body, cut, bibliography = _pdf_split(text)

    assert cut == legacy_last_heading
    assert "Publisher rights footer" in bibliography
    assert "In 2020" in body


def test_two_numbered_prose_lines_with_years_do_not_prove_an_earlier_spine():
    text = (
        "Introduction text.\n\nREFERENCES CITED\n"
        "1. During 2020, the committee discussed an example in the report.\n"
        "2. During 2021, the committee revisited that example in the report.\n\n"
        "REFERENCES\nPublisher rights footer without entries."
    )
    lines = text.splitlines()
    legacy_last_heading = lines.index("REFERENCES", lines.index("REFERENCES CITED") + 1)

    body, cut, bibliography = _pdf_split(text)

    assert cut == legacy_last_heading
    assert "Publisher rights footer" in bibliography
    assert "During 2020" in body
