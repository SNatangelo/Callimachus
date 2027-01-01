#!/usr/bin/env python3
# tests/test_latex_a5_reading.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""LaTeX reading defects of the A5 manuscript review (section 3.6).

Each test builds its own small project in ``tmp_path``.  S36a-h follow the
decisions taken for the review: biblatex written the old way, a biblatex .bbl
without a .bib, the cite commands nobody listed, ``\\input name`` without
braces, disabled text, numbers in brackets inside formulas, a .bib read whole
although BibTeX prints only what is cited, and accent macros in entries.
"""

from __future__ import annotations

from pathlib import Path
import re
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

import pytest

from core.parse import parse_manuscript
from core.parse.extractors import tex

_ENTRIES = {
    "k1": ("Siegel RL, Miller KD, Wagle NS, Jemal A", "Cancer statistics, 2023",
           "CA Cancer J Clin", "2023", "10.3322/caac.21763"),
    "k2": ("Herbst RS, Morgensztern D, Boshoff C", "The biology and management of "
           "non-small cell lung cancer", "Nature", "2018", "10.1038/nature25183"),
    "k3": ("Reck M, Rodriguez-Abreu D, Robinson AG", "Pembrolizumab versus "
           "chemotherapy for PD-L1-positive non-small-cell lung cancer",
           "N Engl J Med", "2016", "10.1056/NEJMoa1606774"),
    "k4": ("Gandhi L, Rodriguez-Abreu D, Gadgeel S", "Pembrolizumab plus chemotherapy "
           "in metastatic non-small-cell lung cancer", "N Engl J Med", "2018",
           "10.1056/NEJMoa1801005"),
}


def _bibitems(keys=("k1", "k2", "k3", "k4")) -> str:
    rows = [
        rf"\bibitem{{{k}}} {_ENTRIES[k][0]}. {_ENTRIES[k][1]}. {_ENTRIES[k][2]}. "
        f"{_ENTRIES[k][3]};1:1-9. doi:{_ENTRIES[k][4]}"
        for k in keys
    ]
    return "\\begin{thebibliography}{9}\n" + "\n".join(rows) + "\n\\end{thebibliography}\n"


def _bib(keys=("k1", "k2", "k3", "k4")) -> str:
    out = []
    for k in keys:
        authors, title, journal, year, doi = _ENTRIES[k]
        names = " and ".join(authors.split(", "))
        out.append(
            f"@article{{{k},\n  author = {{{names}}},\n  title = {{{title}}},\n"
            f"  journal = {{{journal}}},\n  year = {{{year}}},\n  doi = {{{doi}}}\n}}\n")
    return "\n".join(out)


def _project(tmp_path: Path, body: str, preamble: str = "", files: dict | None = None) -> Path:
    for name, content in (files or {}).items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    main = tmp_path / "main.tex"
    main.write_text(
        "\\documentclass{article}\n" + preamble + "\\begin{document}\n" + body
        + "\n\\end{document}\n", encoding="utf-8")
    return main


def _prose(main: Path) -> str:
    """The text the rest of the parser reads, without the reference list."""
    text, _meta = tex._tex_text(str(main))
    return text.split("\n\nReferences\n")[0]


def _refs(main: Path) -> list[str]:
    text, _meta = tex._tex_text(str(main))
    return text.split("\n\nReferences\n")[1].splitlines() if "\n\nReferences\n" in text else []


# --- S36a: biblatex written the old way ------------------------------------

def test_biblatex_with_bibliography_in_the_preamble_reads_the_bib(tmp_path):
    main = _project(
        tmp_path, "Text \\cite{k1}.\n\\printbibliography\n",
        preamble="\\usepackage[backend=bibtex]{biblatex}\n\\bibliography{refs}\n",
        files={"refs.bib": _bib()})
    _text, meta = tex._tex_text(str(main))
    assert meta["bib_source"] == "refs.bib"
    assert meta["unknown_cite_keys"] == {}
    assert len(_refs(main)) == 1  # only k1 is cited, see S36g


def test_a_preamble_bibliography_without_printbibliography_is_not_a_list(tmp_path):
    main = _project(tmp_path, "Text \\cite{k1}.\n",
                    preamble="\\bibliography{refs}\n", files={"refs.bib": _bib()})
    _text, meta = tex._tex_text(str(main))
    assert meta["bib_source"] is None


# --- S36b: a biblatex .bbl without the .bib --------------------------------

_BBL = r"""% $ biblatex auxiliary file $
% $ biblatex bbl format version 3.2 $
\begingroup
\makeatletter
\refsection{0}
  \datalist[entry]{none/global//global/global}
    \entry{k1}{article}{}
      \name{author}{2}{}{%
        {{hash=a}{%
           family={Siegel},
           familyi={S\bibinitperiod},
           given={Rebecca\bibnamedelima L.},
           giveni={R\bibinitperiod\bibinitdelim L\bibinitperiod}}}%
        {{hash=b}{%
           family={M{\"u}ller},
           familyi={M\bibinitperiod},
           given={Anna},
           giveni={A\bibinitperiod},
           prefix={von},
           prefixi={v\bibinitperiod}}}%
      }
      \list{publisher}{1}{%
        {Springer}%
      }
      \field{journaltitle}{CA Cancer J Clin}
      \field{title}{Cancer statistics, 2023}
      \field{number}{1}
      \field{volume}{73}
      \field{year}{2023}
      \field{pages}{17\bibrangedash 48}
      \verb{doi}
      \verb 10.3322/caac.21763
      \endverb
    \endentry
    \entry{k2}{article}{}
      \name{author}{1}{}{%
        {{hash=c}{%
           family={Herbst},
           familyi={H\bibinitperiod},
           given={Roy},
           giveni={R\bibinitperiod}}}%
      }
      \true{moreauthor}
      \field{journaltitle}{Nature}
      \field{title}{The biology and management of non-small cell lung cancer}
      \field{volume}{553}
      \field{year}{2018}
      \verb{doi}
      \verb 10.1038/nature25183
      \endverb
    \endentry
  \enddatalist
\endrefsection
\endgroup
"""


def test_a_biblatex_bbl_without_the_bib_is_read(tmp_path):
    main = _project(
        tmp_path, "Text \\cite{k1,k2}.\n\\printbibliography\n",
        preamble="\\usepackage{biblatex}\n\\addbibresource{refs.bib}\n",
        files={"main.bbl": _BBL})
    text, meta = tex._tex_text(str(main))
    assert meta["bib_source"] == "main.bbl"
    assert meta["unknown_cite_keys"] == {}
    first, second = _refs(main)
    assert first.startswith("[1] ")
    assert "Siegel RL" in first and "von M\u00fcller A" in first
    assert "Cancer statistics, 2023" in first and "CA Cancer J Clin" in first
    assert "73(1):17-48" in first and "doi:10.3322/caac.21763" in first
    assert "Herbst R, et al" in second and "doi:10.1038/nature25183" in second


def test_a_biblatex_bbl_reaches_the_references_end_to_end(tmp_path):
    main = _project(
        tmp_path, "Lung cancer is the leading cause of death \\cite{k1}.\n"
        "The biology is understood \\cite{k2}.\n\\printbibliography\n",
        preamble="\\usepackage{biblatex}\n\\addbibresource{refs.bib}\n",
        files={"main.bbl": _BBL})
    result, _ = parse_manuscript.parse(str(main), window=1)
    assert [r["doi"] for r in result["references"]] == [
        "10.3322/caac.21763", "10.1038/nature25183"]
    assert all(c.get("ref_id") for c in result["citations"])


def test_a_bbl_in_an_unknown_format_is_refused_with_its_name(tmp_path):
    main = _project(
        tmp_path, "Text \\cite{k1}.\n\\printbibliography\n",
        preamble="\\usepackage{biblatex}\n\\addbibresource{refs.bib}\n",
        files={"main.bbl": "% some other tool wrote this\n\\begin{references} x \\end{references}\n"})
    with pytest.raises(ValueError, match=r"main\.bbl.*cannot be read"):
        tex._tex_text(str(main))


def test_a_biblatex_entry_without_title_or_author_is_refused(tmp_path):
    main = _project(
        tmp_path, "Text \\cite{k1}.\n\\bibliography{refs}\n",
        files={"main.bbl": "\\refsection{0}\\entry{k1}{article}{}\\endentry"})
    with pytest.raises(ValueError, match=r"k1.*no title or author"):
        tex._tex_text(str(main))


# --- S36c: cite commands ---------------------------------------------------

_CITE_FORMS = [
    r"\supercite{k1}", r"\autocites{k1}", r"\cites{k1}", r"\Citep{k1}", r"\Citet{k1}",
    r"\Citealp{k1}", r"\Citealt*{k1}", r"\onlinecite{k1}", r"\citenum{k1}",
    r"\fullcite{k1}", r"\smartcite{k1}", r"\Autocite{k1}", r"\Parencite{k1}",
    r"\Textcite{k1}", r"\footcitetext{k1}", r"\citep*{k1}", r"\Cite[p.~3]{k1}",
    r"\textcites{k1}", r"\footfullcite{k1}", r"\parencites[see][12]{k1}",
]


@pytest.mark.parametrize("command", _CITE_FORMS)
def test_every_cite_command_gives_a_citation_of_its_key(tmp_path, command):
    main = _project(tmp_path, f"A claim {command}.\n" + _bibitems())
    assert "A claim [1]." in _prose(main)


def test_a_multicite_command_cites_every_key_of_every_group(tmp_path):
    body = (
        "One \\cites(see)(pp.~3)[a][b]{k1}[c]{k2}{k3}.\n"
        "Two \\autocites{k2}{k4}.\n" + _bibitems())
    prose = _prose(_project(tmp_path, body))
    assert "One [1,2,3]." in prose
    assert "Two [2,4]." in prose


@pytest.mark.parametrize("command", [r"\nocite{k1}", r"\citeauthor{k1}", r"\citeauthor*{k1}"])
def test_nocite_and_citeauthor_stay_without_a_citation(tmp_path, command):
    main = _project(tmp_path, f"A claim {command}.\n" + _bibitems())
    assert not re.search(r"\[\d", _prose(main))


# --- S36d: \input without braces -------------------------------------------

@pytest.mark.parametrize("form", [r"\input intro", "\\input intro\n", r"\input intro.tex",
                                  "\\input  intro.tex\nafter"])
def test_input_without_braces_is_read_like_the_braced_form(tmp_path, form):
    main = _project(tmp_path, form + "\n\\input{methods}\n" + _bibitems(),
                    files={"intro.tex": "Intro claim \\cite{k1}.\n",
                           "methods.tex": "Methods claim \\cite{k2}.\n"})
    prose = _prose(main)
    assert "Intro claim [1]." in prose and "Methods claim [2]." in prose


def test_input_without_braces_does_not_take_a_longer_command(tmp_path):
    main = _project(tmp_path, "\\inputencoding{utf8} Real text.\n",
                    files={"encoding.tex": "WRONG"})
    assert "WRONG" not in _prose(main)


def test_a_missing_file_is_dropped_the_same_way_in_both_forms(tmp_path):
    assert tex._resolve_inputs("a \\input nothing b", str(tmp_path)).split() == ["a", "b"]
    assert tex._resolve_inputs("a \\input{nothing} b", str(tmp_path)).split() == ["a", "b"]


def test_missing_input_names_are_recorded_in_order_without_duplicates(tmp_path):
    main = _project(
        tmp_path,
        "Start \\input{intro} \\include{methods.tex} \\input intro \\input{there} End.\n",
        files={"there.tex": "Present text \\input{deeper}"})
    text, meta = tex._tex_text(str(main))
    assert meta["missing_inputs"] == ["intro", "methods.tex", "deeper"]
    assert "Present text" in text and "End." in text


# --- S36e: disabled text ---------------------------------------------------

def test_iffalse_and_the_comment_environment_are_not_read(tmp_path):
    body = (
        "Live \\cite{k1}.\n"
        "\\iffalse\nOld \\cite{k2}.\n\\fi\n"
        "\\begin{comment}\nRemoved \\cite{k3}.\n\\end{comment}\n"
        "% Commented \\cite{k4}\n"
        "Also live \\cite{k4}.\n" + _bibitems())
    prose = _prose(_project(tmp_path, body))
    assert "Live [1]." in prose and "Also live [4]." in prose
    assert "Old" not in prose and "Removed" not in prose and "Commented" not in prose


def test_iffalse_respects_nested_conditionals_and_else(tmp_path):
    body = (
        "\\iffalse\nA \\ifnum1=1 inner \\cite{k2}\\fi still disabled.\n"
        "\\ifthenelse{\\isodd{1}}{x}{y} \\iff still disabled too.\n"
        "\\else\nKept \\cite{k3}.\n\\fi\nAfter \\cite{k1}.\n" + _bibitems())
    prose = _prose(_project(tmp_path, body))
    assert "Kept [3]." in prose and "After [1]." in prose
    assert "inner" not in prose and "disabled" not in prose


def test_disabled_text_in_an_included_file_is_not_read(tmp_path):
    main = _project(tmp_path, "\\input{part}\n" + _bibitems(),
                    files={"part.tex": "Kept \\cite{k1}.\n\\iffalse Dropped \\cite{k2}. \\fi\n"})
    prose = _prose(main)
    assert "Kept [1]." in prose and "Dropped" not in prose


@pytest.mark.parametrize("body", ["\\iffalse never closed \\cite{k1}.\n",
                                  "\\begin{comment}never closed \\cite{k1}.\n"])
def test_disabled_text_that_never_closes_is_refused(tmp_path, body):
    main = _project(tmp_path, body + _bibitems())
    with pytest.raises(ValueError, match="never closed|not closed"):
        tex._tex_text(str(main))


# --- S36f: formulas --------------------------------------------------------

def test_numbers_in_brackets_inside_formulas_are_not_citations(tmp_path):
    body = (
        "Fact \\cite{k1}.\n"
        "\\begin{equation} x \\in [1,2], \\quad y = a[3] \\end{equation}\n"
        "The dose was reduced in the interval $[4, 6]$ mg and \\(a[2]\\) or $$[5]$$ or "
        "\\[ [7, 8] \\]\n"
        "\\begin{align*} b &\\in [9-10] \\end{align*}\n" + _bibitems())
    main = _project(tmp_path, body)
    prose = _prose(main)
    assert "Fact [1]." in prose
    assert set(re.findall(r"\[[\d, ]+\]", prose)) == {"[1]"}
    result, _ = parse_manuscript.parse(str(main), window=1)
    cited = {c.get("ref_number") for c in result["citations"]}
    assert cited <= {1}


def test_a_cite_inside_a_formula_text_is_still_a_citation(tmp_path):
    # \cite is a LaTeX citation wherever it stands; only bracketed numbers are not.
    main = _project(tmp_path, "\\begin{equation} a = b \\text{ \\cite{k2}} \\end{equation}\n"
                    + _bibitems())
    assert "[2]" in _prose(main)


# --- S36g: a .bib is read as BibTeX prints it ------------------------------

def test_only_cited_and_nocited_bib_entries_are_references(tmp_path):
    main = _project(tmp_path, "A \\cite{k3}. B \\autocites{k1}.\n\\nocite{k4}\n\\bibliography{refs}\n",
                    files={"refs.bib": _bib()})
    refs = _refs(main)
    assert [r.split("]")[0] + "]" for r in refs] == ["[1]", "[2]", "[3]"]
    assert "Siegel" in refs[0] and "Reck" in refs[1] and "Gandhi" in refs[2]


def test_nocite_star_lists_the_whole_bib(tmp_path):
    main = _project(tmp_path, "A \\cite{k3}.\n\\nocite{*}\n\\bibliography{refs}\n",
                    files={"refs.bib": _bib()})
    assert len(_refs(main)) == 4


def test_a_bib_with_uncited_entries_gives_no_coverage_warning(tmp_path):
    body = "".join(f"Claim {k} \\cite{{{k}}}.\n" for k in ("k1", "k2")) + "\\bibliography{refs}\n"
    main = _project(tmp_path, body, files={"refs.bib": _bib()})
    result, _ = parse_manuscript.parse(str(main), window=1)
    assert len(result["references"]) == 2
    coverage = (result.get("_debug") or {}).get("coverage") or {}
    assert not coverage.get("warning")


def test_a_key_in_an_unlisted_command_keeps_its_entry_visible(tmp_path):
    # A command the reader does not know may cite k4; dropping its entry would
    # hide the problem, keeping it lets the coverage warning say so.
    main = _project(tmp_path, "A \\cite{k1}. B \\mysterycite{k4}.\n\\bibliography{refs}\n",
                    files={"refs.bib": _bib()})
    assert len(_refs(main)) == 2


def test_a_thebibliography_is_not_filtered_by_citations(tmp_path):
    main = _project(tmp_path, "A \\cite{k1}.\n" + _bibitems())
    assert len(_refs(main)) == 4


# --- S36h: accents ---------------------------------------------------------

@pytest.mark.parametrize("macro, expected", [
    (r"M\"uller", "M\u00fcller"), (r"Garc\'\i a", "Garc\u00eda"),
    (r"Garc\'{\i}a", "Garc\u00eda"), (r"Jos\'{e}", "Jos\u00e9"), (r"\`a", "\u00e0"),
    (r"B\^o", "B\u00f4"), (r"Nu\~nez", "Nu\u00f1ez"), (r"Fran\c{c}ois", "Fran\u00e7ois"),
    (r"Fran\c cois", "Fran\u00e7ois"), (r"\v{S}imek", "\u0160imek"),
    (r"\vSimek", "\u0160imek"), (r"\u{a}", "\u0103"), (r"\H{o}", "\u0151"),
    (r"\={a}", "\u0101"), (r"\.{z}", "\u017c"), (r"{\O}stergaard", "{\u00d8}stergaard"),
    (r"\o rsted", "\u00f8rsted"), (r"\AA ke", "\u00c5ke"), (r"\aa ke", "\u00e5ke"),
    (r"{\AE}ro \ae", "{\u00c6}ro \u00e6"), (r"\OE uvre \oe", "\u0152uvre \u0153"),
    (r"Stra\ss e", "Stra\u00dfe"), (r"\L{}\'od\'z", "\u0141\u00f3d\u017a"),
    (r"\l ukasiewicz", "\u0142ukasiewicz"), (r"{\"u}", "{\u00fc}"),
    (r"\textbackslash \verb", r"\textbackslash \verb"),
    (r"\cite{x} \url{y} \vspace{1em}", r"\cite{x} \url{y} \vspace{1em}"),
])
def test_tex_accent_macros_decode_to_unicode(macro, expected):
    from core.parse.extractors.tex_accents import decode_tex_accents
    assert decode_tex_accents(macro) == expected


def test_accents_in_a_thebibliography_entry_are_decoded_and_the_title_is_read(tmp_path):
    body = (
        "Claim \\cite{k1}.\n\\begin{thebibliography}{9}\n"
        "\\bibitem{k1} M\\\"uller A, Garc\\'{\\i}a B, Nu\\~nez C, {\\O}stergaard D, \\v{S}imek E. "
        "Therapy of lung cancer. Acta Oncol. 2020;59(3):301--310. "
        "doi:10.1080/0284186X.2020.0000001\n\\end{thebibliography}\n")
    main = _project(tmp_path, body)
    entry = _refs(main)[0]
    assert "M\u00fcller A, Garc\u00eda B, Nu\u00f1ez C, \u00d8stergaard D, \u0160imek E." in entry
    assert "\\" not in entry


def test_the_title_is_read_once_the_accents_are_decoded(tmp_path):
    # With "Nu\ nez" and "\"uller" left in the byline the authors were not read
    # and the title came out as the journal.  (A surname starting with a
    # non-ASCII capital such as "Simek" with a caron is a separate, format-wide
    # limit of the generic title reader, and is not asserted here.)
    body = (
        "Claim \\cite{k1}.\n\\begin{thebibliography}{9}\n"
        "\\bibitem{k1} M\\\"uller A, Garc\\'{\\i}a B, Nu\\~nez C, {\\O}stergaard D. "
        "Therapy of lung cancer. Acta Oncol. 2020;59(3):301--310. "
        "doi:10.1080/0284186X.2020.0000001\n\\end{thebibliography}\n")
    result, _ = parse_manuscript.parse(str(_project(tmp_path, body)), window=1)
    assert result["references"][0]["title"] == "Therapy of lung cancer"


def test_accents_in_a_bib_entry_are_decoded_in_braced_and_quoted_fields(tmp_path):
    bib = (
        "@article{k1,\n  author = {M{\\\"u}ller, Anna and Garc\\'{\\i}a, B and {\\O}stergaard, D},\n"
        "  title = {Therapy of lung cancer in Nu\\~nez's cohort},\n"
        "  journal = \"Acta Oncol\",\n  year = {2020},\n}\n"
        "@article{k2,\n  author = \"Fran\\c{c}ois, Jean\",\n  title = \"\\v{S}imek on lungs\",\n"
        "  year = 2019,\n}\n")
    main = _project(tmp_path, "A \\cite{k1}. B \\cite{k2}.\n\\bibliography{refs}\n",
                    files={"refs.bib": bib})
    first, second = _refs(main)
    assert "M\u00fcller, Anna and Garc\u00eda, B and \u00d8stergaard, D" in first
    assert "Nu\u00f1ez's cohort" in first and "\\" not in first
    assert "Fran\u00e7ois, Jean" in second and "\u0160imek on lungs" in second
    assert "\\" not in second


# --- S310b in LaTeX: a source is decoded exactly or refused -----------------

def _latin1_project(tmp_path: Path, preamble: str) -> Path:
    main = tmp_path / "main.tex"
    main.write_bytes(
        ("\\documentclass{article}\n" + preamble + "\\begin{document}\n"
         "Il carcinoma polmonare \u00e8 frequente \\cite{k1}.\n\\input{intro}\n"
         + _bibitems(("k1", "k2")) + "\\end{document}\n").encode("latin-1"))
    (tmp_path / "intro.tex").write_bytes("Perch\u00e9 conta \\cite{k2}.\n".encode("latin-1"))
    return main


def test_a_latin1_source_declaring_inputenc_is_read_in_that_encoding(tmp_path):
    text, _meta = tex._tex_text(str(_latin1_project(tmp_path, "\\usepackage[latin1]{inputenc}\n")))
    assert "polmonare \u00e8 frequente" in text
    assert "Perch\u00e9 conta" in text  # the included file is read in the same encoding
    assert "\ufffd" not in text


@pytest.mark.parametrize("preamble", ["", "% \\usepackage[latin1]{inputenc}\n"])
def test_a_latin1_source_without_a_declaration_is_refused(tmp_path, preamble):
    with pytest.raises(ValueError, match="not UTF-8 text"):
        tex._tex_text(str(_latin1_project(tmp_path, preamble)))


def test_a_latin1_bib_under_a_utf8_source_is_refused(tmp_path):
    main = _project(tmp_path, "Text \\cite{k1}.\n\\bibliography{refs}\n")
    (tmp_path / "refs.bib").write_bytes(_bib(("k1",)).replace("Siegel", "S\u00efegel").encode("latin-1"))
    with pytest.raises(ValueError, match="refs.bib is not UTF-8 text"):
        tex._tex_text(str(main))
