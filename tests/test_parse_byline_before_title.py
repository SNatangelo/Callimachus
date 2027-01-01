# tests/test_parse_byline_before_title.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The author list is read from the text before the title, whatever follows the title."""

import time

import pytest

from core.parse.reference_readers import parse_entry, validate_parse

TITLE = "Measurement of particle noise in closed rooms"


def _values(entry):
    record = parse_entry(entry)
    assert validate_parse(record, entry)
    return {name: item["value"] for name, item in record["fields"].items()}


@pytest.mark.parametrize("entry, authors", [
    (f"Ada North, Bea West, and Carl H. East. {TITLE}, 2016. 3", ["Ada North", "Bea West", "Carl H. East"]),
    (f"Ada North, Bea West, and Carl H. East. {TITLE}. In NeurIPS. 2019.", ["Ada North", "Bea West", "Carl H. East"]),
    (f"North A, West BC. {TITLE}. Energy Health. (2009) 3:26–33.", ["North A", "West BC"]),
    (f"North, A., & West, B. C. (in press). {TITLE}. Memory.", ["North, A.", "West, B. C."]),
    (f"North AB. 2015. {TITLE}. J Morphol 276:961–90.", ["North AB"]),
    (f"North, Ada 2019 “{TITLE}.” Example Studies 45, no 12: 2213–26.", ["North, Ada"]),
    (f"North, Ada [1951] 1973 {TITLE}. New York: Harcourt.", ["North, Ada"]),
    (f"North, Ada, and Bea West 2017 “{TITLE}.” Antipode 43, no 1: 12–24.", ["North, Ada", "Bea West"]),
    (f"De North, Ada P. 2001 “{TITLE}.” Example Review 31: 419–47.", ["De North, Ada P."]),
    (f"North, A.; West, B. C.; East, D.-E.; van South, F. G. {TITLE}. Pap. Phys. 2011, 3, No. 030002.",
     ["North, A.", "West, B. C.", "East, D.-E.", "van South, F. G."]),
    (f"Ada North, Bea EH West, and Carl d'Easter. {TITLE}. arXiv preprint arXiv:2101.11986, 2021. 3",
     ["Ada North", "Bea EH West", "Carl d'Easter"]),
])
def test_a_full_list_is_read(entry, authors):
    values = _values(entry)
    assert values["authors"] == authors
    assert values["title"] == TITLE
    assert "leading_authors" not in values


@pytest.mark.parametrize("entry", [
    f"North AB, West FMH, East AFWC, South LR, et al. {TITLE}. Physiotherapy. (2023) 121:23–36.",
    f"North AB, West FMH, East AFWC, South LR, et al; Example Research Consortium. {TITLE}. Physiotherapy. (2023) 121:23–36.",
])
def test_a_cut_list_is_never_given_as_the_full_one(entry):
    values = _values(entry)
    assert "authors" not in values
    assert values["leading_authors"] == ["North AB", "West FMH", "East AFWC", "South LR"]
    assert values["first_author"] == "North"


@pytest.mark.parametrize("byline", [
    "Hugging Face. 2019.", "Google LLC. 2019.", "Office HR. 2019.", "World Health Organization. (2019).",
    "Health Canada. (2019).", "Procter & Gamble. 2019.", "Italy, France and Spain. 2019.", "New York Times. 2019.",
    "Deep Learning, Neural Networks.", "North AB, West C, Example Study Group. 2019.", "North, A. (Ed.). (2019).",
    "North, A., & West, B. (Eds.) (2019).", "Interview with Ada North. 2019.", "Review by Ada North and Bea West. 2019.",
    "See Ada B. North,", "Kim Min Jun and Lee Seo Yeon. 2019.", "East AFWC. 2019.", "Ada North 2.",
])
def test_what_may_not_be_a_list_of_persons_adds_nothing(byline):
    values = _values(f"{byline} {TITLE}. In press.")
    assert not {"authors", "leading_authors", "first_author"} & set(values)


@pytest.mark.parametrize("line_break", ["\n", "\r\n"])
def test_an_entry_broken_over_lines_reads_like_one_line(line_break):
    entry = f"North, A. B., & West, C. (2004). {TITLE}. Example Journal of Physics, 12(3), 405–419."
    wrapped = entry.replace("& West", f"&{line_break}West").replace("closed ", f"closed{line_break}")
    broken, whole = parse_entry(wrapped), parse_entry(entry)
    assert validate_parse(broken, wrapped)
    assert broken["fields"]["authors"]["value"] == whole["fields"]["authors"]["value"] == ["North, A. B.", "West, C."]
    assert set(broken["fields"]) == set(whole["fields"])
    for item in broken["fields"].values():
        assert all(wrapped[span["start"]:span["end"]] == span["raw_value"] for span in item["spans"])


@pytest.mark.parametrize("printed, name", [
    ("Elena Touta-\nnova", "Elena Toutanova"), ("Liang-\r\nChieh Chen", "Liang-Chieh Chen"),
])
def test_a_name_broken_at_the_end_of_a_line_is_whole(printed, name):
    entry = f"{printed} and Ada North. {TITLE}. In ICCV, 2019."
    record = parse_entry(entry)
    assert record["fields"]["authors"]["value"] == [name, "Ada North"]
    assert validate_parse(record, entry)


@pytest.mark.parametrize("entry, title", [
    ("Cass R. Suns-\ntein, On Analogical Reasoning, 106 Harv. L. Rev. 741 (1993).", "On Analogical Reasoning"),
    ("Mark A. Lem-\nley & Bryan Casey, Fair Learning, 99 Tex. L. Rev. 743 (2021).", "Fair Learning"),
])
def test_half_a_surname_is_never_an_author(entry, title):
    values = _values(entry)
    assert values["title"] == title
    assert "authors" not in values


@pytest.mark.parametrize("entry, title", [
    ("Doe, J. (2015). Borders and bodies [Doct-\noral dissertation, University of Chicago]. ProQuest Dissertations.",
     "Borders and bodies"),
    ("R Core Team. (2020). R: A language for computing [Computer soft-\nware]. R Foundation.",
     "R: A language for computing"),
])
def test_a_description_broken_at_the_end_of_a_line_stays_out_of_the_title(entry, title):
    assert _values(entry)["title"] == title


@pytest.mark.parametrize("printed, whole", [
    ("in closed\r\nrooms", "in closed rooms"), ("type-\n2 diabetes", "type-2 diabetes"),
    ("the DSM–\nIII–R", "the DSM–III–R"), ("pre-\nand post-operative care", "pre- and post-operative care"),
])
def test_the_end_of_a_line_leaves_one_blank_or_none(printed, whole):
    entry = f"North, A. B., & West, C. (2004). Measurement of {printed}. Example Journal of Physics, 12(3), 405–\n419."
    record = parse_entry(entry)
    assert validate_parse(record, entry)
    assert record["fields"]["title"]["value"] == f"Measurement of {whole}"
    assert record["fields"]["pages"]["value"] == "405–419"


@pytest.mark.parametrize("address", ["doi:10.1016/j.foo-\nbar.2", "https://example.org/some-\nthing"])
def test_a_broken_address_is_never_glued_without_its_hyphen(address):
    values = _values(f"Smith J, Jones K. {TITLE}. JAMA. 2020;3(4):10-20. {address}")
    assert {values.get("doi"), values.get("url")} & {"10.1016/j.foo-", "https://example.org/some-"}


def test_a_long_list_is_read_quickly():
    started = time.perf_counter()
    parse_entry("North, A.; " * 8000 + f"West, B. {TITLE}, 2019.")
    parse_entry(("Ada North, " * 40 + "\n") * 200 + f"and Bea West. {TITLE}, 2019.")
    assert time.perf_counter() - started < 3


def test_a_word_broken_at_the_end_of_a_line_is_whole_in_the_fields_and_split_in_the_proof():
    entry = ("Daele, S. V., & Bernasco, W. (2012). Exploring consistency in offend-\n"
             "ing: The case of burglary, pre- and post-war. Journal of Investi-\n"
             "gative Psychology, 9(2), 135-148.")
    record = parse_entry(entry)
    fields = record["fields"]
    assert fields["title"]["value"] == (
        "Exploring consistency in offending: The case of burglary, pre- and post-war")
    assert "offend-\ning" in fields["title"]["spans"][0]["raw_value"]
    assert fields["journal"]["value"] == "Journal of Investigative Psychology"
    assert validate_parse(record, entry)


def test_a_title_read_inside_the_author_list_gives_no_author():
    entry = "Ada M. Sol and Bora Iman. Example Study. ConfX. 2023. doi:10.1234/example."
    assert "authors" not in parse_entry(entry)["fields"]
    longer = "Ada M. Sol and Bora Iman. Example study of river ice. ConfX. 2023. doi:10.1234/example."
    assert parse_entry(longer)["fields"]["authors"]["value"] == ["Ada M. Sol", "Bora Iman"]


@pytest.mark.parametrize("dash", ["-", "–", "−", "—"])
def test_a_page_range_broken_after_its_dash_has_no_blank(dash):
    entry = f"Smith J, Jones K. {TITLE}. JAMA. 2020;3(4):335{dash}\n340."
    assert _values(entry)["pages"] == f"335{dash}340"
