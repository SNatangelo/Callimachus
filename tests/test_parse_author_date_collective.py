# tests/test_parse_author_date_collective.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""APA's dots before the last author, and Chicago author-date organisations."""

import pytest

from core.parse.reference_builder import _make_reference

APA = [
    ("Harris, C. R., Millman, K. J., van der Walt, S. J., {} Oliphant, T. E. (2020). "
     "Array programming with NumPy. Nature, 585(7825), 357–362.", "Array programming with NumPy"),
    ("Kahneman, D., Slovic, P., {} Tversky, A. (1982). Judgment under uncertainty: "
     "Heuristics and biases. Cambridge University Press.",
     "Judgment under uncertainty: Heuristics and biases"),
]


@pytest.mark.parametrize("gap", [". . .", "..."])
@pytest.mark.parametrize(("entry", "title"), APA)
def test_apa_dots_read_like_the_one_character_ellipsis(entry, title, gap):
    expected = _make_reference(1, entry.format("…"))
    got = _make_reference(1, entry.format(gap))
    assert got["title"] == expected["title"] == title
    values = [{name: item["value"] for name, item in ref["bibliographic_parse"]["fields"].items()}
              for ref in (got, expected)]
    assert values[0] == values[1]
    assert values[0]["leading_authors"][0] == got["first_author"] + (", C. R." if "Harris" in entry else ", D.")


@pytest.mark.parametrize(("author", "title", "imprint"), [
    ("Intergovernmental Panel on Climate Change", "Climate Change 2021: The Physical Science Basis",
     "Cambridge: Cambridge University Press."),
    ("World Health Organization", "Global Tuberculosis Report 2022", "Geneva: WHO."),
    ("World Bank", "World Development Report 2020: Trading for Development in the Age of Global "
     "Value Chains", "Washington, DC: World Bank."),
    ("OECD", "Health at a Glance 2019: OECD Indicators", "Paris: OECD Publishing."),
    ("United Nations", "Transforming Our World: The 2030 Agenda for Sustainable Development",
     "New York: United Nations."),
    ("World Health Organization", "Global Tuberculosis Report 2022",
     "https://www.who.int/publications/i/item/9789240061729"),
])
def test_chicago_collective_author_and_whole_title(author, title, imprint):
    ref = _make_reference(1, f"{author}. 2022. {title}. {imprint}")
    assert (ref["title"], ref["authors"], ref["year"]) == (title, [author], 2022)


@pytest.mark.parametrize("entry", [
    "Beloved. 1987. New York: Knopf.",
    "The Affluent Society. 1998. 40th anniversary ed. Boston: Houghton Mifflin.",
    "The Theory of Social and Economic Organization. 1947. Translated by A. M. Henderson. "
    "New York: Free Press.",
    "Annual Report 2019. 2020. Geneva: WHO.",
    "Global Trends 2040. 2021. A More Contested World. Washington, DC: National Intelligence Council.",
])
def test_a_first_segment_that_may_be_a_title_is_no_author(entry):
    ref = _make_reference(1, entry)
    assert ref["bibliographic_parse"]["reader"] != "collective-author"
    assert "authors" not in ref


@pytest.mark.parametrize(("authors", "journal", "volume", "issue", "pages"), [
    ("Bianchi, L., & Verdi, G.", "Thorax", "69", "5", "409-417"),
    ("Rossi, M.", "European Journal of Heart Failure", "16", "5", "e0123456"),
    ("Rossi, M.", "J. Am. Coll. Cardiol.", "69", "5", "409–415"),
])
def test_apa_entry_without_a_title_reads_journal_and_numbers(authors, journal, volume, issue, pages):
    ref = _make_reference(1, f"{authors} (2014). {journal}, {volume}({issue}), {pages}. "
                             "https://doi.org/10.1136/thx.2014.409")
    assert ref["title"] is None
    assert (ref["journal"], ref["volume"], ref.get("issue"), ref["pages"]) == (journal, volume, issue, pages)
    found = {item["kind"]: item["raw_value"] for item in ref["cited_coordinates"]}
    assert (found["container"], found["volume"], found.get("issue")) == (journal, volume, issue)
    assert pages in (found.get("article_page_range"), found.get("elocator"))


@pytest.mark.parametrize(("body", "title"), [
    ("Editorial. Thorax, 69(5), 409-417.", "Editorial"),
    ("Vitamin D. Nutrients, 6(5), 409-417.", "Vitamin D"),
    ("Lung cancer. Lancet, 383, 12-14.", "Lung cancer"),
    ("A study of lungs. Thorax, 69(5), 409-417.", "A study of lungs"),
    ("Effects of smoking on lung function, 69, 409.", None),
    ("The Great War, 1914, 1918.", None),
    # Without an issue number these can be a volume and pages of a book.
    ("Capital in the Twenty-First Century, 1, 685.", None),
    ("Neuropsychology, 2, 100-150.", None),
    ("The Journal of Henry David Thoreau, 2, 100-150.", None),
    ("Handbook of Social Psychology, 2, 100-150.", None),
    ("Collected Works, 3, 200-250.", None),
])
def test_a_title_before_numbers_is_not_a_journal(body, title):
    ref = _make_reference(1, f"Rossi, M. (2014). {body}")
    assert ref["title"] == title
    assert ref.get("journal") != body.split(",")[0]
