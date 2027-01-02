#!/usr/bin/env python3
# tests/test_source_text_bibliography_regions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A "References" line opens a list only when an entry follows it.

Reviewer finding 2.5.  A page tab or menu line "References" before the body used
to open a region: introduction paragraphs carrying "Gandhi et al.1", a URL or a
year counted as reference lines and were removed, and numbered recommendations
counted as entries wholesale.  Prose with citations is not a reference list.
"""

from __future__ import annotations

import textwrap
import time

import pytest

from core.parse import source_text

_BODY = [
    f"Body paragraph {i}: patients in the experimental group had longer survival than "
    f"patients in the control group, and the benefit was consistent across the "
    f"prespecified subgroups that were examined in this analysis."
    for i in range(1, 25)
]
_REFS = [
    f"{i}. Author{i} A, Writer{i} B, et al. A study of treatment number {i} in advanced "
    f"disease. J Clin Stud. 20{10 + i % 10};{30 + i}({i % 12 + 1}):{100 + i}-{110 + i}. "
    f"doi:10.1000/jcs.{1000 + i}"
    for i in range(1, 31)
]
_RECS = [
    f"{i}. The panel recommends option {i} for adults with condition {i}: treatment should "
    f"start within {i + 2} weeks of diagnosis and be reviewed every {i + 5} months by the "
    f"treating team."
    for i in range(1, 41)
]
_INTRO = [
    "Lung cancer is the leading cause of cancer death worldwide. Gandhi et al.1 showed that "
    "adding drug X to chemotherapy prolonged survival in the first-line setting.",
    "A later analysis by Rodriguez-Abreu et al.2 confirmed the benefit at 5 years, with a "
    "5-year survival of 19.4% versus 11.3%.",
    "In 2019, 12-15% of patients in routine practice received the combination (2019), "
    "according to registry data at https://example.org/registry.",
    "Whether the benefit extends to patients with brain metastases is uncertain, because "
    "such patients were underrepresented in the pivotal trials and were followed for a "
    "shorter time than other patients in the trial.",
    "We therefore did a pooled analysis of individual patient data from three randomised "
    "trials, with overall survival as the primary end point and progression-free survival "
    "as a secondary end point of the analysis.",
]
_REVIEW = [
    "Immune checkpoint inhibitors have changed first-line treatment. Gandhi et al.1 reported "
    "a hazard ratio for death of 0.49 with the combination.",
    "Paz-Ares et al.3 reported similar results in squamous disease, with a median overall "
    "survival of 15.9 months versus 11.3 months.",
    "In the 5-year update (2023), survival was 19.4% versus 11.3%, and the benefit was seen "
    "irrespective of PD-L1 expression.",
    "Toxicity was manageable: grade 3 or higher adverse events occurred in 67.2% versus "
    "65.8% of patients (Table 2, 3-5).",
    "Reck et al.7 compared monotherapy with chemotherapy in patients with a tumor "
    "proportion score of 50% or greater.",
    "Registry data are available at https://example.org/registry and were last updated on "
    "June 30, 2022.",
    "Socinski et al.9 added an anti-angiogenic agent; the hazard ratio for death was 0.78 "
    "in the intention-to-treat population.",
]
_TABS = ["A pooled analysis of drug X in patients with brain metastases", "",
         "Abstract", "Full text", "References", "Figures", ""]
_ON_THIS_PAGE = ["A pooled analysis of drug X in patients with brain metastases", "",
                 "On this page", "Abstract", "Introduction", "Methods", "Results",
                 "Discussion", "References", ""]


def _shape(paragraphs: list[str], kind: str) -> str:
    if kind == "html":
        return "\n".join(paragraphs)
    return "\n".join(textwrap.fill(p, 80) for p in paragraphs)


def _hint(kind: str) -> str:
    return "html" if kind == "html" else "pdfminer"


def _flat(text: str) -> str:
    return " ".join(text.split())


def _kept(paragraphs: list[str], prepared: str) -> int:
    flat = _flat(prepared)
    return sum(1 for p in paragraphs if _flat(p) in flat)


def _page(head: list[str], paragraphs: list[str], kind: str) -> str:
    return "\n".join(head) + "\n" + _shape(paragraphs, kind) + "\n\nResults\n" + _shape(
        _BODY[:10], kind) + "\n\nReferences\n" + _shape(_REFS, kind)


def test_preparation_version_follows_the_changed_prepared_text():
    assert source_text.PREPARATION_VERSION == "source_prepare_v7"


@pytest.mark.parametrize("kind", ["html", "pdf"])
@pytest.mark.parametrize("head", [_TABS, _ON_THIS_PAGE], ids=["tabs", "on_this_page"])
def test_a_references_tab_before_the_body_removes_no_introduction(head, kind):
    text = _page(head, _INTRO, kind)

    prepared, meta = source_text.prepare_for_verify(text, format_hint=_hint(kind))

    assert _kept(_INTRO, prepared) == 5
    assert "19.4% versus 11.3%" in _flat(prepared)
    assert "Gandhi et al.1 showed" in _flat(prepared)
    assert "treatment number 17 in" not in _flat(prepared)
    boundary = meta["bibliography_boundary"]
    assert meta["bibliography_removed"] is True
    assert boundary["bibliography_regions_removed"] == 1
    assert boundary["bibliography_headings_without_list"] == 1


def test_dense_numeric_citations_after_a_references_tab_are_kept():
    text = _page(_TABS, _REVIEW, "html")

    prepared, meta = source_text.prepare_for_verify(text, format_hint="html")

    assert _kept(_REVIEW, prepared) == len(_REVIEW)
    assert meta["bibliography_boundary"]["bibliography_regions_removed"] == 1


@pytest.mark.parametrize("kind", ["html", "pdf"])
def test_numbered_recommendations_after_a_menu_references_line_are_kept(kind):
    text = "\n".join(
        ["Clinical guideline on condition management", "", "Overview", "Recommendations",
         "References", ""]
    ) + "\n" + _shape(_RECS, kind) + "\n\nEvidence\n" + _shape(_BODY[3:10], kind) \
        + "\n\nReferences\n" + _shape(_REFS, kind)

    prepared, meta = source_text.prepare_for_verify(text, format_hint=_hint(kind))

    assert _kept(_RECS, prepared) == 40
    assert _kept(_BODY[3:10], prepared) == 7
    assert "treatment number 17 in" not in _flat(prepared)
    assert meta["bibliography_removed"] is True
    assert meta["bibliography_boundary"]["bibliography_regions_removed"] == 1


def test_a_heading_followed_directly_by_a_cited_paragraph_removes_nothing():
    text = "\n".join(["Title", "References", _INTRO[0], _INTRO[1], _INTRO[2], ""]
                     + _BODY[:6])

    prepared, meta = source_text.prepare_for_verify(text, format_hint="html")

    assert prepared == text.strip()
    assert meta["bibliography_removed"] is False
    assert meta["bibliography_boundary"]["bibliography_headings_without_list"] == 1


def test_a_paragraph_length_line_with_only_weak_signals_is_prose():
    paragraph = (
        "Gandhi et al. showed that adding drug X to chemotherapy prolonged survival in the "
        "first-line setting, and the benefit was consistent across the prespecified "
        "subgroups that were examined in this pooled analysis (https://example.org/registry)."
    )
    assert len(paragraph) > source_text._PARAGRAPH_CHARS
    assert source_text._is_reference_line(paragraph) is False
    assert source_text._is_reference_line("Gandhi et al. showed a benefit in 2019.") is True


@pytest.mark.parametrize("line, expected", [
    ("1. The panel recommends option 3 for adults within 5 weeks of diagnosis.", False),
    ("[4] Smith J, Jones K. A study of thing. J Clin Stud. 2015;372:1-10.", True),
    ("7. Smith J, Jones K. A study of thing. J Clin Stud.", True),
])
def test_a_numbered_line_is_an_entry_only_with_bibliographic_furniture(line, expected):
    assert source_text._is_reference_line(line) is expected


def test_a_bracketed_line_is_an_entry_by_its_shape():
    assert source_text._reference_strengths(["[4] A cited work.", "4. A recommendation."]) == [1, 0]


def test_a_numbered_entry_is_read_with_its_continuation_lines():
    lines = ["1. Author A, Writer B. A study of treatment in advanced", "disease. J Clin Stud.",
             "2015;32(3):100-110.", "2. The panel recommends option 2 for adults."]
    assert source_text._reference_strengths(lines) == [2, 0, 2, 0]


# Cases the earlier rule already handled and that must stay handled.
_TABLE_1 = "\n".join([
    "Table 1. Baseline characteristics of the patients",
    "Characteristic Drug X (N=410) Placebo (N=206)",
    "Age, median (range), yr 65 (34-84), 63 (34-84)",
    "Male sex, no. (%) 254 (62), 109 (53)",
    "Current or former smoker, no. (%) 362 (88), 181 (88)",
])
_TABLE_2 = "\n".join([
    "Table 2. Efficacy outcomes",
    "Median overall survival, mo 22.0 vs 10.7",
    "Hazard ratio for death (95% CI) 0.56 (0.45-0.70)",
    "Objective response, no. (%) 195 (48), 39 (19)",
])
_LEGENDS = [
    "Figure 1. Kaplan-Meier estimates of overall survival in the intention-to-treat "
    "population. Tick marks indicate censored data.",
    "Figure 2. Overall survival in prespecified subgroups. The hazard ratio was 0.59 in "
    "patients with a tumor proportion score below 1%.",
]
_METHODS = [
    "Methods",
    "Patients. Eligible patients were 18 years of age or older, as described by Gandhi et "
    "al. in the original protocol.",
    "Randomisation was performed centrally in a 2:1 ratio, 410 to drug X and 206 to placebo.",
    "Drug X was given at 200 mg every 3 weeks; the dose was reduced to 100 mg in 12, 3-5% "
    "of patients.",
    "Analyses were done with R version 4.0.2 (https://www.r-project.org) and the survival "
    "package.",
    "The trial is registered with ClinicalTrials.gov, NCT02578680, approved on March 3, 2016.",
]


@pytest.mark.parametrize("kind", ["html", "pdf"])
@pytest.mark.parametrize("order", ["tables_first", "legends_first"])
def test_tables_and_legends_after_the_list_are_kept(order, kind):
    after = [_TABLE_1, _TABLE_2] + _LEGENDS if order == "tables_first" else \
        _LEGENDS + [_TABLE_1, _TABLE_2]
    text = "\n\n".join(
        ["A randomised trial of drug X", "Abstract", _shape(_BODY[:8], kind),
         "References", _shape(_REFS, kind)]
        + [_shape([t], kind) if "\n" not in t else t for t in after]
    )

    prepared, meta = source_text.prepare_for_verify(text, format_hint=_hint(kind))

    flat = _flat(prepared)
    for table in (_TABLE_1, _TABLE_2):
        assert all(_flat(row) in flat for row in table.splitlines())
    assert _kept(_LEGENDS, prepared) == 2
    assert "treatment number 17 in" not in flat
    assert meta["bibliography_removed"] is True


@pytest.mark.parametrize("kind", ["html", "pdf"])
def test_methods_printed_after_the_list_are_kept(kind):
    text = "\n\n".join(
        ["A randomised trial of drug X", "Abstract", _shape(_BODY[:8], kind),
         "References", _shape(_REFS, kind)] + [_shape([m], kind) for m in _METHODS]
    )

    prepared, _meta = source_text.prepare_for_verify(text, format_hint=_hint(kind))

    assert _kept(_METHODS, prepared) == len(_METHODS)
    assert "treatment number 17 in" not in _flat(prepared)


@pytest.mark.parametrize("kind", ["html", "pdf"])
def test_numbered_recommendations_after_a_contents_line_and_the_real_list(kind):
    toc = ["Clinical guideline on condition management", "", "Contents", "Summary",
           "Recommendations", "Evidence", "References", ""]
    text = "\n".join(toc) + "\nSummary\n" + _shape(_BODY[:3], kind) \
        + "\n\nRecommendations\n" + _shape(_RECS, kind) + "\n\nEvidence\n" \
        + _shape(_BODY[3:10], kind) + "\n\nReferences\n" + _shape(_REFS, kind)

    prepared, meta = source_text.prepare_for_verify(text, format_hint=_hint(kind))

    assert _kept(_RECS, prepared) == 40
    assert _kept(_BODY[:10], prepared) == 10
    assert "treatment number 17 in" not in _flat(prepared)
    assert meta["bibliography_boundary"]["bibliography_regions_removed"] == 1


# Lists whose first lines are not a plain journal entry (reviewer finding: the
# stricter opening rule removed nothing for these common shapes).
_APA = ["American Psychological Association. (2013). Diagnostic and statistical manual of "
        "mental disorders (5th ed.). Arlington, VA: American Psychiatric Publishing."] + [
    f"Author{i}, A. B., & Writer{i}, C. ({2000 + i}). A study of treatment number {i} in "
    f"advanced disease. Journal of Clinical Studies, {30 + i}({i % 12 + 1}), "
    f"{100 + i}-{110 + i}."
    for i in range(1, 20)
]
_CHICAGO = ["Acemoglu, Daron, and James A. Robinson. 2012. Why Nations Fail: The Origins of "
            "Power, Prosperity, and Poverty. New York: Crown."] + [
    f"Writer{i}, Given, and Other Person. {2000 + i}. \"Treatment number {i} and "
    f"institutions.\" Journal of Economic Studies {30 + i} ({i % 12 + 1}): "
    f"{100 + i}-{110 + i}. https://doi.org/10.1000/jes.{i}."
    for i in range(1, 20)
]
_NOTE_FIRST = ["References marked with an asterisk indicate studies included in the "
               "meta-analysis."] + [
    f"{'*' if i % 3 == 0 else ''}Author{i} A, Writer{i} B. A study of treatment number {i} "
    f"in advanced disease. J Clin Stud. {2000 + i};{30 + i}({i % 12 + 1}):"
    f"{100 + i}-{110 + i}."
    for i in range(1, 21)
]
_LABEL_ALONE = [
    part
    for i in range(1, 21)
    for part in (
        f"{i}.",
        f"Author{i} A, Writer{i} B. A study of treatment number {i} in advanced disease. "
        f"J Clin Stud. {2000 + i};{30 + i}:{100 + i}-{110 + i}.",
    )
]
_LONG_WEB_ENTRY = (
    "8. National Institute for Health and Care Excellence (2021) Chronic kidney disease: "
    "assessment and management, treatment number 8 guideline NG203, including "
    "recommendations on referral, monitoring, diagnosis and the use of pharmacological "
    "interventions. Available from: https://www.nice.org.uk/guidance/ng203/chapter/"
    "Recommendations [Accessed 12 March 2023]"
)
_LONG_WEB_LIST = [
    _LONG_WEB_ENTRY if i == 8 else
    f"{i}. Author{i} A, Writer{i} B. A study of treatment number {i} in advanced disease. "
    f"J Clin Stud. {2000 + i};{30 + i}:{100 + i}-{110 + i}."
    for i in range(1, 21)
]
_NO_FURNITURE_ENTRY = (
    "Committee on Standards of Reporting for Large Trials and Related Clinical Studies, "
    "Working Group on the Presentation of Results in Advanced Disease, Subcommittee on "
    "Terminology and Definitions for the Reporting of Treatment Outcomes in Adults, "
    "Final Report of the Committee to the General Assembly of Members"
)


def _list_page(entries: list[str], kind: str) -> str:
    return _shape(_BODY[:12], kind) + "\n\nReferences\n" + _shape(entries, kind)


@pytest.mark.parametrize("kind", ["html", "pdf"])
@pytest.mark.parametrize("entries", [_APA, _CHICAGO, _NOTE_FIRST, _LABEL_ALONE, _LONG_WEB_LIST],
                         ids=["apa_corporate_first", "chicago_book_first", "note_first",
                              "label_on_own_line", "long_web_entry"])
def test_a_list_with_an_unusual_first_or_long_entry_is_removed_whole(entries, kind):
    prepared, meta = source_text.prepare_for_verify(
        _list_page(entries, kind), format_hint=_hint(kind))

    flat = _flat(prepared)
    assert _kept(_BODY[:12], prepared) == 12
    assert "treatment number" not in flat
    assert "Why Nations Fail" not in flat
    assert "Diagnostic and statistical" not in flat
    assert "References marked" not in flat
    assert meta["bibliography_removed"] is True
    assert meta["bibliography_boundary"]["bibliography_regions_removed"] == 1


def test_a_label_on_its_own_line_is_read_with_the_entry_text():
    lines = ["1.", "Author A, Writer B. A study. J Clin Stud. 2015;32:100-110.", "2.",
             "The panel recommends option 2 for adults."]
    assert source_text._reference_strengths(lines) == [2, 2, 0, 0]


def test_one_entry_without_furniture_does_not_end_a_region_when_entries_resume():
    entries = _REFS[:6] + [_NO_FURNITURE_ENTRY] + _REFS[6:20]
    assert len(_NO_FURNITURE_ENTRY) > source_text._PROSE_RUN_CHARS

    prepared, _meta = source_text.prepare_for_verify(
        _list_page(entries, "html"), format_hint="html")

    assert _kept(_BODY[:12], prepared) == 12
    assert "treatment number" not in _flat(prepared)
    assert "Final Report of the Committee" not in _flat(prepared)


def test_prose_after_the_list_is_kept_when_no_entry_follows_it():
    prose = [
        "Discussion of the principal findings. " + _BODY[1],
        "Limitations of the analysis. " + _BODY[2],
    ]
    text = _list_page(_REFS[:20], "html") + "\n" + "\n".join(prose)

    prepared, _meta = source_text.prepare_for_verify(text, format_hint="html")

    assert _kept(prose, prepared) == 2
    assert "treatment number" not in _flat(prepared)


def test_a_long_line_with_an_unclosed_parenthesis_is_prepared_quickly():
    long_line = "(Smith and colleagues " + "reported a result in the cohort " * 750
    text = "\n".join(["Introduction", long_line, "References", long_line,
                      "1. " + long_line, _REFS[0]])

    started = time.perf_counter()
    source_text.prepare_for_verify(text, format_hint="html")

    assert time.perf_counter() - started < 1.0


# Body paragraphs printed after a list, or under a "References" tab.  One paragraph
# per line (HTML), each longer than a reference entry and each carrying a marker.
_FILL = (
    "patients in the experimental group had longer survival than patients in the "
    "control group and the benefit was consistent across the prespecified subgroups "
    "that were examined by the investigators during follow up of the trial"
)
_ACK = (
    "We thank the patients and their families for participating in this trial and the "
    "investigators at each site for their contributions to enrolment and follow up SENT1. "
    "Medical writing support was provided by the sponsor in accordance with good "
    "publication practice guidelines and was funded by the sponsor."
)
_SHARE = (
    "Individual participant data that underlie the results reported in this article SENT2 "
    "will be made available after de-identification, deposited under "
    "doi:10.5281/zenodo.1234567, to researchers who provide a methodologically sound "
    "proposal that is approved by the steering committee of the trial."
)
_CONTRIB = (
    "Gandhi L, Roe P and Keller M conceived the study SENT3 and wrote the first draft of "
    "the manuscript, and all the authors reviewed the manuscript, vouch for the accuracy "
    "of the data and agreed to submit the manuscript for publication in the journal."
)
_METH = [
    "Mice were housed under specific pathogen free conditions SENT1 with a twelve hour "
    "light and dark cycle and were given food and water without restriction, and all of "
    "the experiments were approved by the institutional animal care committee of the "
    "university.",
    "Sections were incubated overnight with primary antibodies diluted 1:100-1:200 in "
    "blocking buffer SENT2 and were then washed three times before incubation with the "
    "secondary antibody for one hour at room temperature in the dark.",
    "Sequencing reads were aligned to the reference genome SENT3 and deposited in the "
    "public archive under accession doi:10.5061/dryad.abc12, and differential expression "
    "was computed with the standard pipeline using default parameters throughout the "
    "analysis.",
    "Statistical analysis was performed with two sided tests SENT4 and a significance "
    "level of five percent, and no adjustment was made for multiple comparisons in the "
    "exploratory analyses that are reported in the supplementary tables.",
]
_ABSTRACT = (
    "First line therapy for advanced lung cancer that lacks targetable mutations is "
    "platinum based chemotherapy SENT1 and in patients with high expression of the ligand "
    "the antibody has replaced cytotoxic chemotherapy as the first line treatment of "
    "choice in most countries."
)
_RES = [
    "After a median follow up of 10.5 months the estimated rate of overall survival SENT2 "
    "at 12 months was higher in the combination group, as shown in Figure 1(a), 2 and in "
    "the supplementary appendix, and the benefit was seen in all the subgroups that were "
    "evaluated.",
    "The trial was registered and the full protocol is available SENT3 at the journal "
    "website under doi:10.1056/NEJMoa1801005 together with the statistical analysis plan "
    "and the data sharing statement that was provided by the authors of the study.",
    "The addition of the antibody to standard chemotherapy resulted in significantly "
    "longer overall survival SENT4 and progression free survival than chemotherapy alone "
    "in patients with previously untreated metastatic disease without targetable "
    "mutations.",
]


def _tagged(i: int, kind: str) -> str:
    extra = {
        "plain": "plain paragraph",
        "ratio": "antibodies were diluted 1:100-1:200 in blocking buffer",
        "doi": "the reads were deposited under doi:10.5281/zenodo.12345",
        "fig": "as shown in Figure 2(a), 3 and Figure 4 the response was durable",
    }[kind]
    return f"SENT{i} {extra} where {_FILL} and {_FILL}."


def _sentinels(prepared: str) -> int:
    return sum(1 for i in range(1, 10) if f"SENT{i}" in prepared)


_CHAIN = [_tagged(i, k) for i, k in enumerate(
    ["plain", "ratio", "doi", "plain", "fig", "doi", "plain", "plain"], 1)]
_APA_LIST = _APA[1:] + _APA[:1]
_F1_CASES = {
    "numbered_ack_share_contrib": (_REFS[:20], [_ACK, _SHARE, _CONTRIB], 3),
    "apa_ack_share_contrib": (_APA_LIST, [_ACK, _SHARE, _CONTRIB], 3),
    "methods_directly": (_REFS[:20], _METH, 4),
    "methods_after_heading_line": (_REFS[:20], ["Methods"] + _METH, 4),
    "methods_heading_glued": (_REFS[:20], ["Methods " + _METH[0]] + _METH[1:], 4),
    "eight_paragraph_chain": (_REFS[:20], _CHAIN, 8),
}


@pytest.mark.parametrize("name", list(_F1_CASES))
def test_body_paragraphs_with_strong_furniture_after_a_list_are_kept(name):
    entries, paragraphs, expected = _F1_CASES[name]
    text = "\n".join(_BODY[:12]) + "\n\nReferences\n" + "\n".join(entries + paragraphs)

    prepared, meta = source_text.prepare_for_verify(text, format_hint="html")

    assert _sentinels(prepared) == expected
    assert "treatment number" not in _flat(prepared)
    assert _kept(_BODY[:12], prepared) == 12
    assert meta["bibliography_removed"] is True


def test_one_entry_without_furniture_between_numbered_entries_is_still_removed():
    numbered = "8. " + _NO_FURNITURE_ENTRY
    entries = _REFS[:7] + [numbered] + _REFS[8:20]

    prepared, _meta = source_text.prepare_for_verify(
        _list_page(entries, "html"), format_hint="html")

    assert _kept(_BODY[:12], prepared) == 12
    assert "Final Report of the Committee" not in _flat(prepared)
    assert "treatment number" not in _flat(prepared)


def test_a_references_tab_with_a_citation_line_before_the_abstract_keeps_the_prose():
    text = "\n".join(
        ["Abstract", "Full text", "References",
         "Pembrolizumab plus Chemotherapy in Metastatic Lung Cancer",
         "Gandhi L, Rodriguez-Abreu D, Gadgeel S, et al.",
         "N Engl J Med 2018;378:2078-92.", _ABSTRACT] + _RES)

    prepared, _meta = source_text.prepare_for_verify(text, format_hint="html")

    assert _sentinels(prepared) == 4


def test_navigation_lines_before_a_paragraph_with_a_doi_do_not_open_a_list():
    paragraphs = [_RES[1], _ABSTRACT, _RES[2]]
    text = "\n".join(["Article", "References", "Figures", "Metrics"] + paragraphs)

    prepared, meta = source_text.prepare_for_verify(text, format_hint="html")

    assert _sentinels(prepared) == 3
    assert meta["bibliography_removed"] is False
    assert meta["bibliography_boundary"]["bibliography_headings_without_list"] == 1


def test_a_long_note_before_a_list_does_not_end_the_opening_window():
    note = ("References marked with an asterisk indicate studies included in the "
            "meta-analysis. ") * 4
    assert len(note) > source_text._PARAGRAPH_CHARS

    prepared, meta = source_text.prepare_for_verify(
        _list_page([note] + _APA[1:], "html"), format_hint="html")

    assert _kept(_BODY[:12], prepared) == 12
    assert "treatment number" not in _flat(prepared)
    assert meta["bibliography_boundary"]["bibliography_regions_removed"] == 1


def test_a_long_line_ending_in_an_address_and_a_dot_run_is_read_quickly():
    line = "x " * 130 + "see www.example.org" + "." * 2000 + " 12"
    assert len(line) > source_text._PARAGRAPH_CHARS

    started = time.perf_counter()
    strength = source_text._signal_strength(line)

    assert time.perf_counter() - started < 1.0
    assert strength == 0
    closing = "x " * 130 + "Available from: https://example.org/a [Accessed 3 May 2023]."
    assert source_text._signal_strength(closing) == 1


# Residual defects of the region reader (bounded fixes, source_prepare_v6; region ends refined in v7).
_SHORT_PROSE = {
    "doi": "Individual participant data SENTP are deposited under doi:10.5281/zenodo.1234567 "
           "and will be shared with researchers whose proposal has been approved by the "
           "committee.",
    "year": "The protocol SENTP was first described by the steering committee elsewhere "
            "(2019) and has not been changed since the trial started in the participating "
            "countries.",
    "pages": "Follow up SENTP was planned for a median of 12, 3-5 years in all the centres "
             "and was extended to the end of the study in the sites that agreed to it.",
}
_CLOSING_PROSE = [_ACK, _CONTRIB]
_SHORT_ENTRIES = [
    "World Health Organization. Guidelines on the management of chronic hepatitis B in "
    "adults and children with a high burden of disease. Geneva: WHO; 2020.",
    "Institute of Medicine. 2011. Clinical practice guidelines we can trust. Washington, "
    "DC: National Academies Press.",
    "Smith J, Jones K. A study of the thing in the clinic. J Clin Stud. 2015;32:100-110.",
]


@pytest.mark.parametrize("name", list(_SHORT_PROSE))
@pytest.mark.parametrize("entries", [_REFS[:20], _APA_LIST], ids=["numbered", "apa"])
def test_a_short_paragraph_with_furniture_right_after_the_list_is_kept(name, entries):
    paragraph = _SHORT_PROSE[name]
    assert len(paragraph) <= 245
    assert source_text._signal_strength(paragraph) > 0
    text = "\n".join(_BODY[:12]) + "\n\nReferences\n" + "\n".join(
        entries + [paragraph] + _CLOSING_PROSE)

    prepared, meta = source_text.prepare_for_verify(text, format_hint="html")

    assert "SENTP" in prepared
    assert "SENT3" in prepared
    assert "treatment number" not in _flat(prepared)
    assert _kept(_BODY[:12], prepared) == 12
    assert meta["bibliography_removed"] is True


def test_a_wrapped_paragraph_with_furniture_right_after_the_list_is_kept():
    paragraph = _SHORT_PROSE["doi"]
    text = "\n".join(_BODY[:12]) + "\n\nReferences\n" + _shape(_REFS[:20], "pdf") + "\n" \
        + _shape([paragraph] + _CLOSING_PROSE, "pdf")

    prepared, _meta = source_text.prepare_for_verify(text, format_hint="pdfminer")

    assert "doi:10.5281/zenodo.1234567" in prepared
    assert "treatment number" not in _flat(prepared)


@pytest.mark.parametrize("kind", ["html", "pdf"])
def test_short_entries_without_a_number_or_initials_are_still_removed(kind):
    entries = _REFS[:3] + _SHORT_ENTRIES * 3 + _APA[1:6] + _CHICAGO[:6]

    prepared, meta = source_text.prepare_for_verify(
        _list_page(entries, kind), format_hint=_hint(kind))

    flat = _flat(prepared)
    assert _kept(_BODY[:12], prepared) == 12
    for marker in ("treatment number", "Guidelines on the management", "we can trust",
                   "A study of the thing", "Why Nations Fail"):
        assert marker not in flat
    assert meta["bibliography_boundary"]["bibliography_regions_removed"] == 1


def test_only_running_text_reads_as_a_sentence():
    assert source_text._reads_as_sentence(_SHORT_PROSE["doi"]) is True
    # The wrapped rest of a paragraph or of an entry stays a continuation.
    assert source_text._reads_as_sentence("doi:10.5281/zenodo.1234567, to researchers who") \
        is False
    for entry in _SHORT_ENTRIES + [_CHICAGO[1], _APA[3], _REFS[0], "disease. J Clin Stud. 2015;32:1-2."]:
        assert source_text._reads_as_sentence(entry) is False


_WRAPPED_NOTE = textwrap.fill(
    "References marked with an asterisk indicate studies that were included in the "
    "quantitative synthesis of the meta-analysis, and those that were also used in the "
    "sensitivity analysis.", 42)


@pytest.mark.parametrize("kind", ["html", "pdf"])
def test_a_note_wrapped_over_five_lines_does_not_hide_the_list(kind):
    assert len(_WRAPPED_NOTE.splitlines()) == 5
    text = _shape(_BODY[:12], kind) + "\n\nReferences\n" + _WRAPPED_NOTE + "\n" \
        + _shape(_APA[1:], kind)

    prepared, meta = source_text.prepare_for_verify(text, format_hint=_hint(kind))

    flat = _flat(prepared)
    assert _kept(_BODY[:12], prepared) == 12
    assert "treatment number" not in flat
    assert "References marked" not in flat
    assert meta["bibliography_boundary"]["bibliography_regions_removed"] == 1


def test_a_note_longer_than_the_bound_does_not_open_a_list():
    lines = [("a note line that goes on and on %02d" % i) for i in range(9)] + ["end."]
    assert source_text._leading_note_end(lines, 0) == 0
    long_lines = ["x" * 100] * 6 + ["end."]
    assert source_text._leading_note_end(long_lines, 0) == 0


def test_a_menu_then_an_abstract_is_not_a_note_and_opens_no_list():
    paragraphs = [_RES[0], _ABSTRACT, _RES[1], _RES[2]]
    lines = ["Article", "References", "Figures", "Metrics"] + paragraphs
    assert source_text._leading_note_end(lines, 2) == 2
    text = "\n".join(["Article", "References", "Figures", "Metrics"] + paragraphs)

    prepared, meta = source_text.prepare_for_verify(text, format_hint="html")

    assert _sentinels(prepared) == 4
    assert meta["bibliography_removed"] is False


def test_a_wrapped_paragraph_after_the_heading_is_skipped_only_when_a_list_follows():
    wrapped = _shape(_INTRO[:2], "pdf")
    lines = ["References"] + wrapped.splitlines()
    assert source_text._leading_note_end(lines, 1) > 1
    prepared, meta = source_text.prepare_for_verify(
        "Title\n\nReferences\n" + wrapped + "\n" + _shape(_BODY[:6], "pdf"),
        format_hint="pdfminer")
    assert meta["bibliography_removed"] is False
    assert _kept(_INTRO[:2], prepared) == 2


def _pathological_line() -> str:
    return ("(" + "reported a result in the cohort " * 20) * 2000


def test_a_huge_line_with_many_parentheses_is_prepared_in_linear_time():
    line = _pathological_line()
    assert len(line) > 1_200_000
    assert line.count("(") == 2000
    text = "\n".join(["Introduction", line, "References", _REFS[0], "1. " + line, _REFS[1]])

    started = time.perf_counter()
    source_text._signal_strength(line)
    source_text._signal_strength("1. " + line)
    _kept_text, removed, _boundary = source_text._drop_bibliography(text)

    assert time.perf_counter() - started < 1.0
    assert removed is True
    assert line in _kept_text


def test_a_line_longer_than_an_entry_can_be_counts_as_prose():
    entry = _REFS[0]
    assert source_text._signal_strength(entry) == 2
    padded = entry + " " + "word " * (source_text._MAX_ENTRY_CHARS // 5)
    assert len(padded) > source_text._MAX_ENTRY_CHARS
    assert source_text._signal_strength(padded) == 0
    lines = ["1. " + padded, "2. " + entry]
    assert source_text._reference_strengths(lines) == [0, 2]
