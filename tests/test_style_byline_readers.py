# tests/test_style_byline_readers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author lists in the supported citation styles, read next to the generic title."""

from __future__ import annotations

import pytest

from core.parse.title_extraction import _extract_glued_byline_title
from core.parse import reference_readers as readers
from core.parse.reference_builder import _make_reference
from core.parse.reference_readers import (
    author_date, bluebook, colon_byline, plain_title, quoted_title,
)

TITLE = "Learning sparse maps of tidal basins"
FULL = ["Ada North", "Jean B. West", "Luca van der Berg"]
INVERTED = ["North, A.", "West, J. B.", "van der Berg, L."]
COMPACT = ["North A", "West JB", "van der Berg L"]


def _authors(raw: str, name: str = "authors") -> list[str] | None:
    record = readers.parse_entry(raw)
    assert readers.validate_parse(record, raw)
    item = record["fields"].get(name)
    return item["value"] if item else None


@pytest.mark.parametrize(("raw", "expected"), [
    pytest.param(f"North, A., West, J. B., & van der Berg, L. (2021). {TITLE}. "
                 "In Proceedings of the Tidal Conference (pp. 1–9).", INVERTED, id="apa"),
    pytest.param(f"Ada North, Jean B. West, and Luca van der Berg. 2021. {TITLE}. "
                 "In Proceedings of the Tidal Conference, pages 1–9.", FULL, id="acl"),
    pytest.param(f"North, Ada, Jean B. West, and Luca van der Berg. 2021. “{TITLE}.” "
                 "In Proceedings of the Tidal Conference, 1–9.",
                 ["North, Ada", "Jean B. West", "Luca van der Berg"], id="chicago-author-date"),
    pytest.param(f"A. North, J. B. West, and L. van der Berg, “{TITLE},” "
                 "in Proc. Tidal Conf., 2021, pp. 1–9.",
                 ["A. North", "J. B. West", "L. van der Berg"], id="ieee"),
    pytest.param(f"Ada North, Jean B. West, and Luca van der Berg. “{TITLE}”. "
                 "In: Tidal Letters 9.1 (2021), p. 212.", FULL, id="biblatex"),
    pytest.param(f"Ada North, Jean B. West, and Luca van der Berg. {TITLE}. "
                 "In Tidal Conference, pages 1–9, 2021.", FULL, id="neurips"),
    pytest.param(f"North A, West JB, van der Berg L. {TITLE}. "
                 "In: Proceedings of the Tidal Conference; 2021. p. 1–9.", COMPACT, id="vancouver"),
    pytest.param(f"North, A., West, J.B., van der Berg, L.: {TITLE}. "
                 "In: Tidal Conference, pp. 1–9. Springer (2021)",
                 ["North, A.", "West, J.B.", "van der Berg, L."], id="lncs"),
])
def test_author_list_is_read_in_each_style(raw, expected):
    assert _authors(raw) == expected


def test_list_closed_by_et_al_is_never_a_full_list():
    raw = f"Ada M. North, Jean B. West, et al. {TITLE}. In Tidal Conference, pages 1–9, 2021."
    assert _authors(raw) is None
    assert _authors(raw, "leading_authors") == ["Ada M. North", "Jean B. West"]
    # The reference keeps the partial list only with the first author it starts from.
    fields = _make_reference(1, raw)["bibliographic_parse"]["fields"]
    assert fields["first_author"]["value"] == "North"
    assert fields["leading_authors"]["value"] == ["Ada M. North", "Jean B. West"]


@pytest.mark.parametrize("raw", [
    pytest.param("OpenAI, Agarwal, S., & West, J. (2025). A model card for tides. "
                 "arXiv preprint.", id="group-then-person"),
    pytest.param("Gemma, Kamath, A., Ferret, J., & West, J. (2025). A tidal report. "
                 "arXiv preprint.", id="team-then-person"),
    pytest.param("north, ada, & West, J. P. (2025). Parsing tides with models. "
                 "arXiv preprint.", id="lowercase-name"),
    pytest.param("European Commission. (2025). Open tidal data. https://example.org/", id="organisation"),
    pytest.param("Ada North, Jean West Luca Berg. Reading tidal maps. In TIDES, 2026.", id="missing-separator"),
    pytest.param(f"Pérez, José Luis, and María García. {TITLE}. In Tidal Conference, "
                 "pages 1–9, 2021.", id="inverted-first-author-with-two-given-names"),
    pytest.param(f"Hugging Face. {TITLE}. In Tidal Conference, pages 1–9, 2021.", id="company"),
    pytest.param(f"Stability AI. {TITLE}. In Tidal Conference, pages 1–9, 2021.", id="company-acronym"),
    pytest.param(f"Diabetes UK. {TITLE}. In Tidal Conference, pages 1–9, 2021.", id="charity"),
    pytest.param(f"Reck Martin et al. 2016. {TITLE}. Tidal Letters.", id="family-first-et-al"),
    pytest.param(f"Reck Martin, Abreu Delvys, et al. 2016. {TITLE}. Tidal Letters.", id="family-first-list-et-al"),
    pytest.param(f"Hugging Face et al. 2025. {TITLE}. Tidal Letters.", id="company-et-al"),
    pytest.param(f"Mistral AI et al. 2025. {TITLE}. Tidal Letters.", id="company-acronym-et-al"),
    pytest.param(f"Keynote Investigators et al. 2016. {TITLE}. Tidal Letters.", id="study-group-et-al"),
    pytest.param(f"Merck Sharp and Dohme Corp. 2025. {TITLE}. Tidal Letters.", id="company-with-and"),
    pytest.param(f"Kim Min Jun, Lee Seo Yeon, and Park Ji Ho. 2021. {TITLE}. Tidal Letters.", id="family-first-three-words"),
    pytest.param(f"Mao Ze Dong and Zhou En Lai. {TITLE}. In Tidal Conference, pages 1–9, 2021.", id="family-first-pair"),
    pytest.param(f"Ayush Tewari, Mallikarjun B. R., et al. 2021. {TITLE}. Tidal Letters.", id="second-name-in-initials"),
    pytest.param(f"Rahul Sharma, Anoop K. 2021. {TITLE}. Tidal Letters.", id="second-name-in-one-initial"),
    pytest.param(f"García Márquez, Gabriel J., and Ann B. Lee. 2021. {TITLE}. Tidal Letters.", id="two-word-family"),
    pytest.param(f"Hugging Face and Google Brain. 2021. {TITLE}. Tidal Letters.", id="two-companies"),
    pytest.param(f"Stability AI and Runway ML. 2021. {TITLE}. Tidal Letters.", id="two-company-acronyms"),
    pytest.param(f"Smith John A. et al.: {TITLE}. Tidal Letters 9, 1–9 (2021)", id="full-name-then-et-al"),
    pytest.param(f"Van Gogh Vincent W. et al.: {TITLE}. Tidal Letters 9, 1–9 (2021)", id="longer-name-then-et-al"),
    pytest.param(f"World Bank, Washington. 2021. {TITLE}. Tidal Press.", id="bank-and-city"),
    pytest.param(f"Harvard University, Cambridge. 2021. {TITLE}. Tidal Press.", id="university-and-city"),
])
def test_doubtful_author_list_is_left_unread(raw):
    assert _authors(raw) is None
    assert _authors(raw, "leading_authors") is None


def test_authors_before_a_title_glued_to_the_last_name_are_read():
    raw = "Ada North, Jean West, and Luca B. Berg.Dynamic maps of tides. In Tidal Conference, pages 1–9, 2011."
    assert readers.parse_entry(raw)["fields"]["title"]["value"] == "Dynamic maps of tides"
    assert _authors(raw) == ["Ada North", "Jean West", "Luca B. Berg"]


@pytest.mark.parametrize("raw", [
    f"Ada North and Jean West. {TITLE}. TIDES Workshop. 2021.",
    f"Ada North and Jean West. {TITLE}. In TIDES 2021.",
])
def test_rendered_bibtex_shapes_keep_their_own_evidence(raw):
    assert set(readers.parse_entry(raw)["fields"]) == {"authors", "title"}


def _style(start: int, authors: list[str]) -> dict:
    return {"status": "parsed", "fields": {
        "title": {"spans": [{"start": start}]}, "authors": {"value": authors}}}


def test_byline_needs_both_readings_to_agree_on_the_title_start(monkeypatch):
    raw = f"Ada North and Jean West. {TITLE}. In Tidal Conference, pages 1–9, 2021."
    start = raw.index(TITLE)
    record = {"status": "parsed", "fields": {"title": {"spans": [{"start": start}]}}}
    monkeypatch.setattr(readers, "_parse_structural",
                        lambda *_args, **_kwargs: _style(start, ["Ada North", "Jean West"]))
    assert "authors" in readers._with_style_byline(raw, record)["fields"]
    monkeypatch.setattr(readers, "_parse_structural",
                        lambda *_args, **_kwargs: _style(start + 9, ["Ada North", "Jean West"]))
    assert readers._with_style_byline(raw, record) is record


def test_style_readers_never_claim_an_entry():
    raw = f"Ada North and Jean West. {TITLE}. In Tidal Conference, pages 1–9, 2021."
    assert all(module.BYLINE_ONLY for module in (author_date, quoted_title, colon_byline, plain_title))
    assert plain_title.parse_fields(raw)["status"] == "parsed"
    assert readers.parse_entry(raw, include_generic=False)["status"] == "unrecognized"
    record = readers.parse_entry(raw)
    assert record["reader"] == "generic-text"
    assert "year" not in record["fields"]


def test_coauthors_are_not_part_of_a_quoted_title():
    raw = (f"Ada North, Jean West, and Luca Berg. “{TITLE}”. "
           "In: Tidal Letters 9.1 (2022), p. 212. doi: 10.1234/tides.1")
    assert readers.parse_entry(raw)["fields"]["title"]["value"].strip("“”") == TITLE


def test_a_phrase_quoted_inside_a_legal_title_stays_in_the_title():
    title = "The Meaning of Privacy, “Dignity” and the Law of Tides"
    assert not bluebook._holds_swallowed_byline(title)
    assert not bluebook._holds_swallowed_byline("Reading the Crisis of 1929, 1930 and After")
    assert bluebook._holds_swallowed_byline(f"Jean West, and Luca Berg. “{TITLE}”")
    assert bluebook._holds_swallowed_byline(f"Jean West, and Luca Berg. 2021. {TITLE}")


@pytest.mark.parametrize("raw, title", [
    pytest.param("Di North, C., & West, I. (2025, October). Open tides: an infrastructure for tidal "
                 "research. https://doi.org/10.5281/zenodo.1", "Open tides: an infrastructure for tidal research",
                 id="initial-left-by-a-two-word-family"),
    pytest.param("Ada North, Jean West, and Luca Berg. Reading maps improves tidal generation. In Rita Sand, "
                 "Olga Reed,Fan Moss, and Rui Yard (eds.), Proceedings on \"Tides\" at TIDES 2023 Workshops, "
                 "volume 239 of Tidal Research, pp. 49–64. PMLR, 16 Dec 2023. URL https://example.org/n23a.html",
                 "Reading maps improves tidal generation", id="day-and-month-are-no-journal-volume"),
    pytest.param("Ada North, Jean West, and Luca B. Berg.Dynamic maps of tides. In Tidal Conference, "
                 "pages 1–9, 2011.", "Dynamic maps of tides", id="no-space-after-the-author-list"),
])
def test_title_next_to_a_misleading_boundary(raw, title):
    assert readers.parse_entry(raw)["fields"]["title"]["value"] == title


@pytest.mark.parametrize("raw", [
    "Ada North.Dynamic maps of tides. In Tidal Conference, 2011.",
    "Tidal Maps Group.Dynamic maps of tides. In Tidal Conference, 2011.",
    "Ada North, Jean West, and Luca Berg.Dynamic maps of tides. Second sentence here. In Tidal Conference, 2011.",
    "Ada North, Jean West, and Luca Berg.Dynamic maps of tides.In Tidal Conference, 2011.",
    "Ada North, Jean West, and Luca Berg.Dynamic maps of tides, 2011.",
    "Ada North, Jean West, and Luca Berg.Dynamic maps of tides, 2011. URL https://example.org/a.",
    "Ada North, Jean West, and Luca Berg.Journal of tidal research, 12(3):1-9, 2011.",
    "Ada North, Jean West, and Luca Berg.Dynamic maps of tides; a survey, pages 1-9, TIDES 2011",
])
def test_glued_title_needs_an_author_list_and_one_sentence(raw):
    assert _extract_glued_byline_title(raw) is None


@pytest.mark.parametrize("raw", [
    "John Smith, Tides Rise Again, N.Y. Times, 16 Mar. 2020, at A1.",
    "John Smith, Tides Rise Again, Fin. Times, 12 June 2020.",
    "John Smith, Reading Maps, PMLR, 139 Proc. Mach. Learn. Res. 49 (2021).",
])
def test_unclear_legal_anchor_never_yields_a_title(raw):
    assert "title" not in readers.parse_entry(raw)["fields"]
