# tests/test_parse_closed_journal_title_extent.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import copy

import pytest

from core.parse.citation_coordinates import (
    _has_closed_parenthesized_journal_tuple,
    extract_cited_coordinates,
)
from core.parse.parsing_common import _closed_journal_title_extent, _make_reference


ARXIV_DOI_PREFIX = "10.48550/arXiv."
LOCATOR_KINDS = {
    "article_locator", "article_page_range", "article_number", "elocator",
}


PUBLISHED_CASES = [
    pytest.param(
        "X. Roca-Maza, X. Viñas, M. Centelles, B.K. Agrawal, G. Colo’, N. Paar, "
        "J. Piekarewicz, D. Vretenar, Phys. Rev. C 92, 064304 (2015).  "
        "arXiv:1510.01874 [nucl-th]",
        None, 2015, "Phys. Rev. C", "92", "article_number", "064304",
        id="titleless-before-arxiv-annotation",
    ),
    pytest.param(
        "H. Hirai and S. Sugishita, Conservation laws from asymptotic symmetry and "
        "subleading charges in QED, JHEP 07 (2018) 122 "
        "[arXiv:1805.05651] [INSPIRE].",
        "Conservation laws from asymptotic symmetry and subleading charges in QED",
        2018, "JHEP", "07", "article_locator", "122", id="given-initial-jhep-07",
    ),
    pytest.param(
        "T. Takayanagi, Holographic Spacetimes as Quantum Circuits of "
        "Path-Integrations, JHEP 12 (2018) 048 "
        "[arXiv:1808.09072] [INSPIRE].",
        "Holographic Spacetimes as Quantum Circuits of Path-Integrations",
        2018, "JHEP", "12", "article_locator", "048", id="given-initial-jhep-12",
    ),
    pytest.param(
        "O.J.C. Dias, J.E. Santos and B. Way, Localised AdS5 × S5 Black Holes, "
        "Phys. Rev. Lett. 117 (2016) 151101 [arXiv:1605.04911] [INSPIRE].",
        "Localised AdS5 × S5 Black Holes", 2016, "Phys. Rev. Lett", "117",
        "article_locator", "151101", id="comma-initial-article-title",
    ),
    pytest.param(
        r"C.-W. Chiang, X.-G. He, J. Tandean and X.-B. Yuan, $$ {R}_{K^{\left(\ast \right)}} $$ and related $$ b\to s\ell \overline{\ell} $$ anomalies in minimal flavor violation framework with Z? boson, Phys. Rev. D 96 (2017) 115022 [arXiv:1706.02696] [INSPIRE].",
        r"$$ {R}_{K^{\left(\ast \right)}} $$ and related $$ b\to s\ell \overline{\ell} $$ anomalies in minimal flavor violation framework with Z? boson",
        2017, "Phys. Rev. D", "96", "article_locator", "115022",
        id="hyphenated-initials-tex-title-is-literal",
    ),
    pytest.param(
        "N. Chen, T. Li, Y. Wu and L. Bian, Complementarity of the future e+e? "
        "colliders and gravitational waves in the probe of complex singlet "
        "extension to the standard model, Phys. Rev. D 101 (2020) 075047 "
        "[arXiv:1911.05579] [INSPIRE].",
        "Complementarity of the future e+e? colliders and gravitational waves in "
        "the probe of complex singlet extension to the standard model",
        2020, "Phys. Rev. D", "101", "article_locator", "075047",
        id="charge-like-symbol-remains-literal",
    ),
    pytest.param(
        "Hachinger, S. et al. How much H and He is ‘hidden’ in SNe Ib/c? - I. "
        "Low-mass objects. Mon. Not. R. Astron. Soc. 422, 70–88 (2012).",
        "How much H and He is ‘hidden’ in SNe Ib/c? - I. Low-mass objects",
        2012, "Mon. Not. R. Astron. Soc", "422", "article_page_range", "70–88",
        id="roman-numeral-period-is-internal-title-punctuation",
    ),
    pytest.param(
        "Mould, J. R. et al. The Hubble Space Telescope Key Project on the "
        "extragalactic distance scale. XXVIII. Combining the constraints on the "
        "Hubble constant. Astrophys. J. 529, 786–794 (2000).",
        "The Hubble Space Telescope Key Project on the extragalactic distance "
        "scale. XXVIII. Combining the constraints on the Hubble constant",
        2000, "Astrophys. J", "529", "article_page_range", "786–794",
        id="multi-sentence-title-boundary-control",
    ),
    pytest.param(
        "A. Researcher and B. Scientist, An independent title. II. A continued "
        "result. Journal of Exact Studies 18, 123–145 (2022).",
        "An independent title. II. A continued result", 2022,
        "Journal of Exact Studies", "18", "article_page_range", "123–145",
        id="synthetic-given-initial-roman-title-full-venue",
    ),
]


AMBIGUOUS_VENUE_PREFIX_CASES = [
    pytest.param(
        "Lepiller, S. et al. Imaging of nitric oxide in a living vertebrate using a diamino-fluorescein probe. Free Radic. Biol. Med. 43, 619–627 (2007).",
        "Imaging of nitric oxide in a living vertebrate using a diamino-fluorescein probe",
        id="free-radic-abbreviation-prefix",
    ),
    pytest.param(
        "Hu, A. J. et al. An artificial hybrid interphase for an ultrahigh-rate and practical lithium metal anode. Energy Environ. Sci. 14, 4115–4124 (2021).",
        "An artificial hybrid interphase for an ultrahigh-rate and practical lithium metal anode",
        id="energy-environ-abbreviation-prefix",
    ),
    pytest.param(
        "Bock, M. et al. A gas chromatography/pyrolysis/isotope ratio mass spectrometry system for high‐precision δD measurements of atmospheric methane extracted from ice cores. Rapid Commun. Mass Spectrom. 24, 621–633 (2010).",
        "A gas chromatography/pyrolysis/isotope ratio mass spectrometry system for high‐precision δD measurements of atmospheric methane extracted from ice cores",
        id="rapid-commun-abbreviation-prefix",
    ),
    pytest.param(
        "Wendt, K. A. et al. Three-phased Heinrich Stadial 4 recorded in NE Brazil stalagmites. Earth Planet. Sci. Lett. 510, 94–102 (2019).",
        "Three-phased Heinrich Stadial 4 recorded in NE Brazil stalagmites",
        id="earth-planet-abbreviation-prefix",
    ),
    pytest.param(
        "Naseem, U., Khushi, M., Dunn, A. G. & Kim, J. K-PathVQA: knowledge-aware multimodal representation for pathology visual question answering. IEEE J. Biomed. Health Inf. 28, 1886–1895 (2024).",
        "K-PathVQA: knowledge-aware multimodal representation for pathology visual question answering",
        id="ieee-j-abbreviation-prefix",
    ),
    pytest.param(
        "Vonrhein, C. et al. Data processing and analysis with the autoPROC toolbox. Acta Crystallogr. D Biol. Crystallogr. 67, 293–302 (2011).",
        "Data processing and analysis with the autoPROC toolbox",
        id="acta-crystallogr-abbreviation-prefix",
    ),
    pytest.param(
        "Tibocha-Bonilla, J. D. et al. Predicting stress response and improved protein overproduction in Bacillus subtilis. NPJ Syst. Biol. Appl. 8, 1–12 (2022).",
        "Predicting stress response and improved protein overproduction in Bacillus subtilis",
        id="npj-syst-abbreviation-prefix",
    ),
    pytest.param(
        "Hoffman, M. K. The great obstetrical syndromes and the placenta. BJOG: Int. J. Obstet. Gynaecol. 130, 8–15 (2023).",
        "The great obstetrical syndromes and the placenta",
        id="bjog-colon-abbreviation-prefix",
    ),
    pytest.param(
        "Lou, L., Bilbao-Sainz, C., Wood, D. & Rubinsky, B. Temperature controlled cryoprinting of food for dysphagia patients. Innovative Food Sci. Emerg. Technol. 86, 103362 (2023).",
        "Temperature controlled cryoprinting of food for dysphagia patients",
        id="innovative-food-abbreviation-prefix",
    ),
    pytest.param(
        "Natarajan, A. & Hasler, J. Hodgkin–huxley neuron and FPAA dynamics. IEEE Trans. Biomed. Circ. Syst. 12, 918–926 (2018).",
        "Hodgkin–huxley neuron and FPAA dynamics",
        id="ieee-trans-abbreviation-prefix",
    ),
    pytest.param(
        "Cardiel, A. C., Taitt, B. J. & Choi, K.-S. Stabilities, regeneration pathways, and electrocatalytic properties of nitroxyl radicals for the electrochemical oxidation of 5-hydroxymethylfurfural. ACS Sustain. Chem. Eng. 7, 11138–11149 (2019).",
        "Stabilities, regeneration pathways, and electrocatalytic properties of nitroxyl radicals for the electrochemical oxidation of 5-hydroxymethylfurfural",
        id="acs-sustain-abbreviation-prefix",
    ),
    pytest.param(
        "Zhou, Y. et al. Defect-less formamidinium Sn–Pb perovskite grown on a fluorinated substrate with top-down crystallization control for efficient and stable photovoltaics. Energy Environ. Sci. 17, 2845–2855 (2024).",
        "Defect-less formamidinium Sn–Pb perovskite grown on a fluorinated substrate with top-down crystallization control for efficient and stable photovoltaics",
        id="second-energy-environ-abbreviation-prefix",
    ),
]


def _coordinate(reference: dict, kind: str) -> dict:
    rows = [row for row in reference.get("cited_coordinates", []) if row["kind"] == kind]
    assert len(rows) == 1
    return rows[0]


def _assert_literal_coordinate_spans(raw: str, coordinates: list[dict]) -> None:
    for row in coordinates:
        spans = row.get("spans")
        assert isinstance(spans, list) and spans
        assert "".join(raw[span["raw_start"]:span["raw_end"]] for span in spans) == row["raw_value"]


@pytest.mark.parametrize(
    ("raw", "title", "year", "container", "volume", "locator_kind", "locator"),
    PUBLISHED_CASES,
)
def test_closed_journal_span_bounds_the_literal_title(
    raw: str,
    title: str | None,
    year: int,
    container: str,
    volume: str,
    locator_kind: str,
    locator: str,
) -> None:
    reference = _make_reference(1, raw)
    coordinates = reference["cited_coordinates"]

    assert reference["title"] == title
    assert reference["year"] == year
    assert _coordinate(reference, "container")["raw_value"] == container
    assert _coordinate(reference, "volume")["raw_value"] == volume
    assert _coordinate(reference, locator_kind)["raw_value"] == locator
    _assert_literal_coordinate_spans(raw, coordinates)

    if locator_kind == "article_page_range":
        # Keep the existing arXiv-DOI suppression predicate's narrower scope.
        assert not _has_closed_parenthesized_journal_tuple(raw, coordinates, year)
    else:
        assert _has_closed_parenthesized_journal_tuple(raw, coordinates, year)
        assert reference["doi"] is None


@pytest.mark.parametrize(("raw", "title"), AMBIGUOUS_VENUE_PREFIX_CASES)
def test_partial_coordinate_container_does_not_extend_title_into_venue(
    raw: str, title: str,
) -> None:
    reference = _make_reference(1, raw)

    assert reference["title"] == title


def test_compact_titlecase_venue_prefix_is_detected_without_a_name_dictionary() -> None:
    raw = (
        "Doe, J. et al. A synthetic source title. Global Research. Letters "
        "18, 21–29 (2022)."
    )
    reference = _make_reference(1, raw)

    assert reference["title"] == "A synthetic source title"


@pytest.mark.parametrize(
    "title",
    ["A Capitalized Source Title", "A Capitalized Source Title. A Capitalized Subtitle"],
)
def test_compact_capitalization_cannot_certify_title_truncation_or_absence(title: str) -> None:
    raw = f"J. Doe and R. Roe, {title}. Phys. Rev. D 24, 3456–3460 (2021)."
    coordinates = extract_cited_coordinates(raw, title)

    # Capitalization also occurs in ordinary titles. An ambiguous venue-prefix
    # heuristic must decline a certificate, not trim a real title to a prefix
    # or make it disappear at the leading author/title comma.
    assert _closed_journal_title_extent(raw, 2021, coordinates) is None


def test_modern_phys_rev_e_prefix_is_not_promoted_into_the_title() -> None:
    raw = (
        "G. Dimonte, Dependence of turbulent Rayleigh-Taylor instability on "
        "initial perturbations, Phys. Rev. E 69, 056305 (2004)."
    )
    reference = _make_reference(1, raw)

    # A5 L20-L23 reads the closed APS initials-first shape: the title is the sentence
    # between the authors and the journal, and the "Phys. Rev. E" prefix is not in it.
    assert reference["title"] == (
        "Dependence of turbulent Rayleigh-Taylor instability on initial perturbations"
    )
    extent = _closed_journal_title_extent(raw, 2004, reference["cited_coordinates"])
    assert extent is not None and extent[0] == reference["title"]


def test_incomplete_author_list_is_not_promoted_into_title_extent() -> None:
    raw = (
        "Orth, J. D., Thiele, I., Palsson & B, Ø. What is flux balance analysis? "
        "Nat. Biotechnol. 28, 245–248 (2010)."
    )
    reference = _make_reference(1, raw)

    assert reference["title"] == "Palsson & B, Ø"


@pytest.mark.parametrize("dash", ["–", "—", "−", "‑"])
def test_unicode_dash_between_given_initials_stays_in_author_head(dash: str) -> None:
    raw = (
        f"Cheng, X. {dash}F. et al. A synthetic title. Adv. Mater. "
        "34, 2205767 (2022)."
    )
    reference = _make_reference(1, raw)

    assert reference["title"] == "A synthetic title"


def test_real_unicode_dash_initial_author_does_not_leak_into_title() -> None:
    raw = (
        "Cheng, X. –F. et al. Coordination symmetry breaking of single–atom "
        "catalysts for robust and efficient nitrate electroreduction to ammonia. "
        "Adv. Mater. 34, 2205767 (2022)."
    )
    reference = _make_reference(1, raw)

    assert reference["title"] == (
        "Coordination symmetry breaking of single–atom catalysts for robust and "
        "efficient nitrate electroreduction to ammonia"
    )


def test_preprint_only_and_explicit_doi_keep_existing_identity_behavior() -> None:
    preprint = _make_reference(1, "Smith, J. arXiv preprint arXiv:1605.04911.")
    assert preprint["doi"] == ARXIV_DOI_PREFIX + "1605.04911"

    raw = (
        "J. Doe and R. Roe, A synthetic published work. Journal of Exact Studies "
        "24, 3456 (2021) doi:10.1234/journal-work [arXiv:2101.01234]."
    )
    assert _make_reference(1, raw)["doi"] == "10.1234/journal-work"


def test_conflicting_title_year_does_not_validate_a_journal_title_boundary() -> None:
    raw = (
        "J. Doe and R. Roe, A synthetic work (2020). Journal of Exact Studies "
        "24, 3456 (2021) [arXiv:2101.01234]."
    )
    reference = _make_reference(1, raw)
    assert reference["year"] == 2020
    assert reference["doi"] == ARXIV_DOI_PREFIX + "2101.01234"
    assert not _has_closed_parenthesized_journal_tuple(
        raw, reference.get("cited_coordinates", []), reference["year"],
    )


@pytest.mark.parametrize(
    "raw",
    [
        "Smith, J. The study discusses 12 (2020) 7 in detail [arXiv:1605.04911].",
        "J. Doe and R. Roe, A synthetic work. In: Collected Studies "
        "24 (2021) 7 [arXiv:2101.01234].",
        "J. Doe and R. Roe, A synthetic work. Journal of Exact Studies "
        "24, 3456 (2021) an additional note [arXiv:2101.01234].",
    ],
    ids=["title-internal-number-tuple", "chapter-container", "unclosed-trailing-prose"],
)
def test_numeric_or_unclosed_nonjournal_tail_keeps_arxiv_alias(raw: str) -> None:
    reference = _make_reference(1, raw)
    assert reference["doi"] == ARXIV_DOI_PREFIX + (
        "1605.04911" if "1605.04911" in raw else "2101.01234"
    )
    assert not _has_closed_parenthesized_journal_tuple(
        raw, reference.get("cited_coordinates", []), reference["year"],
    )


def test_page_range_title_certificate_requires_unique_literal_coordinate_spans() -> None:
    raw = (
        "J. Doe and R. Roe, A synthetic title with enough words, Journal of Exact "
        "Studies 24, 3456–3460 (2021)."
    )
    coordinates = extract_cited_coordinates(raw, "A synthetic title with enough words")
    assert _closed_journal_title_extent(raw, 2021, coordinates) is not None

    forged = copy.deepcopy(coordinates)
    container = next(row for row in forged if row["kind"] == "container")
    container["spans"][0]["raw_end"] += 1
    assert _closed_journal_title_extent(raw, 2021, forged) is None

    duplicated = copy.deepcopy(coordinates)
    volume = copy.deepcopy(next(row for row in duplicated if row["kind"] == "volume"))
    volume["rule_id"] = "duplicate_coordinate"
    duplicated.append(volume)
    assert _closed_journal_title_extent(raw, 2021, duplicated) is None


def test_arxiv_identifier_before_page_tuple_does_not_shift_source_span_checks() -> None:
    title = "A synthetic study citing arXiv:1911.05579"
    raw = (
        f"J. Doe and R. Roe, {title}, Journal of Exact Studies "
        "24, 2019–2020 (2021)."
    )
    coordinates = extract_cited_coordinates(raw, title)

    boundary = _closed_journal_title_extent(raw, 2021, coordinates)

    assert boundary is not None
    assert boundary[0] == title


@pytest.mark.parametrize(
    ("raw", "year"),
    [
        pytest.param(
            "A synthetic title, Journal of Exact Studies 24, 3456–3460 (2021).",
            2021, id="missing-author-head",
        ),
        pytest.param(
            "Smith, J., and A synthetic title, Journal of Exact Studies "
            "24, 3456–3460 (2021).",
            2021, id="ambiguous-author-continuation",
        ),
        pytest.param(
            "J. Doe and R. Roe, A synthetic title, Journal of Exact Studies "
            "24, 3456–3460 (2021).",
            2020, id="selected-year-disagrees-with-journal-tail",
        ),
        pytest.param(
            "J. Doe and R. Roe, A synthetic title (2020), Journal of Exact "
            "Studies 24, 3456–3460 (2021).",
            2021, id="conflicting-source-year",
        ),
        pytest.param(
            "J. Doe and R. Roe, A synthetic title, Journal of Exact Studies "
            "24, 3456–3460 (2021) extra note.",
            2021, id="unclosed-trailing-prose",
        ),
        pytest.param(
            "J. Doe and R. Roe, A synthetic chapter. In: Collected Studies "
            "24, 3456–3460 (2021).",
            2021, id="chapter-container",
        ),
    ],
)
def test_page_range_title_certificate_fails_closed_on_ambiguous_boundaries(
    raw: str, year: int,
) -> None:
    assert _closed_journal_title_extent(raw, year) is None


def test_lowercase_prefix_venue_recovers_complete_question_and_accented_subtitle():
    from core.resolve.providers.crossref_metadata import _crossref_metadata_match_profile

    title = (
        "Do surrogate models outperform physics- based reliable regional weather forecasts? "
        "A quantitative assessment of Árboles"
    )
    raw = f"Researcher, A. J. et al. {title}. qzx Mod. Stud. 8, 94 (2024)."
    reference = _make_reference(1, raw)
    assert reference["raw_entry"] == raw
    assert reference["title"] == title
    coordinates = reference["cited_coordinates"]
    container = next(row for row in coordinates if row["kind"] == "container")
    assert container["raw_value"] == "qzx Mod. Stud"
    assert _closed_journal_title_extent(raw, 2024, coordinates)[0] == title
    for row in coordinates:
        assert "".join(
            raw[span["raw_start"]:span["raw_end"]] for span in row["spans"]
        ) == row["raw_value"]

    native = {
        "title": [title.replace("- ", "-")],
        "type": "journal-article",
        "author": [{"family": "Researcher"}],
        "published": {"date-parts": [[2024]]},
        "container-title": ["qzx Modern Studies"],
        "volume": "8",
        "article-number": "94",
    }
    profile = _crossref_metadata_match_profile(reference, native)
    assert profile["title_overlap"] >= 0.85
    assert profile["author_match"] is True
    assert profile["year_match"] is True


def test_lowercase_prefix_title_closure_requires_unique_literal_coordinates():
    raw = (
        "Researcher, A. J. et al. Can models predict unusual storms? "
        "A quantitative assessment of Árboles. qzx Mod. Stud. 8, 94 (2024)."
    )
    coordinates = extract_cited_coordinates(raw, "Can models predict unusual storms")
    assert _closed_journal_title_extent(raw, 2024, coordinates) is not None
    forged = copy.deepcopy(coordinates)
    next(row for row in forged if row["kind"] == "container")["spans"][0]["raw_end"] += 1
    assert _closed_journal_title_extent(raw, 2024, forged) is None
    duplicated = copy.deepcopy(coordinates)
    duplicated.append(copy.deepcopy(next(row for row in duplicated if row["kind"] == "volume")))
    assert _closed_journal_title_extent(raw, 2024, duplicated) is None


@pytest.mark.parametrize("tail", [
    "qzx Mod. Stud. 8, 94.",
    "qzx Mod. Stud. 8, 94 (2024) additional prose.",
    "qzx Mod. Stud. 8, 94 (2024). Other Venue 9, 95 (2024).",
])
def test_lowercase_prefix_title_closure_rejects_unclosed_or_ambiguous_tuples(tail):
    raw = f"Researcher, A. J. et al. Can models predict storms? A study of Árboles. {tail}"
    assert _closed_journal_title_extent(raw, 2024) is None
