#!/usr/bin/env python3
# tests/test_parse_latex_bibliography_sources.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The LaTeX reader finds the bibliography wherever a real project keeps it.

Reviewer defect P6 (LaTeX triggers, 2026-12-14).  Only a thebibliography
environment and \\bibliography{name} with name.bib (or name.bbl) beside the
source were read.  biblatex (\\addbibresource + \\printbibliography), the .bbl
BibTeX names after the job, \\input{main.bbl} (arXiv layout), a typed
extension (\\bibliography{refs.bib}) and an embedded filecontents .bib each
lost the whole bibliography; a second thebibliography lost its entries.
"""

from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

import pytest

from core.parse import parse_manuscript
from core.parse.extractors import tex
from core.parse.extractors.tex_bib import parse_bib

_CASES = _PROJECT_ROOT / "tests" / "fixtures" / "parse_reviewer_cases" / "tex"


@pytest.mark.parametrize("case, source", [
    ("biblatex", "refs.bib"),            # \addbibresource{refs.bib} + \printbibliography
    ("bbl_mainname", "main.bbl"),        # \bibliography{refs}, only main.bbl shipped
    ("bbl_input", "thebibliography"),    # \input{main.bbl}
    ("bib_ext", "refs.bib"),             # \bibliography{refs.bib}
    ("filecontents", "refs.bib"),        # \begin{filecontents}{refs.bib}, no file
    ("two_thebib", "thebibliography"),   # two thebibliography environments
])
def test_every_cited_key_finds_its_entry(case, source):
    path = _CASES / case / "main.tex"
    result, _ = parse_manuscript.parse(str(path), window=1)
    assert len(result["references"]) == 6
    assert result["references"][0]["doi"] == "10.3322/caac.21763"
    assert all(c.get("ref_id") for c in result["citations"])
    _, meta = tex._tex_text(str(path))
    assert meta["bib_source"] == source
    assert meta["unknown_cite_keys"] == {}


def test_input_prefers_the_tex_file_then_the_name_as_typed(tmp_path):
    (tmp_path / "part.tex").write_text("from tex", encoding="utf-8")
    (tmp_path / "part").write_text("from bare", encoding="utf-8")
    (tmp_path / "refs.bbl").write_text("from bbl", encoding="utf-8")
    body = r"\input{part} \input{refs.bbl} \input{missing}"
    assert tex._resolve_inputs(body, str(tmp_path)).split() == ["from", "tex", "from", "bbl"]


def test_input_with_an_extension_still_cannot_escape(tmp_path):
    (tmp_path / "doc").mkdir()
    (tmp_path / "outside.bbl").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="escapes document directory"):
        tex._resolve_inputs(r"\input{../outside.bbl}", str(tmp_path / "doc"))


def test_a_biber_bbl_named_after_the_job_is_read_in_its_own_format(tmp_path):
    # Superseded: the biblatex .bbl used to be left unclaimed ("bib NOT found").
    # A source from arXiv ships it without the .bib, so it is the bibliography
    # (A5 S36b); one whose records hold nothing readable is refused, not read
    # as an empty list.
    main = tmp_path / "main.tex"
    main.write_text("\\begin{document}Text \\cite{k1}.\n\\bibliography{refs}\n\\end{document}",
                    encoding="utf-8")
    (tmp_path / "main.bbl").write_text(
        "\\refsection{0}\\entry{k1}{article}{}\\field{title}{A title}"
        "\\field{year}{2020}\\endentry", encoding="utf-8")
    _, meta = tex._tex_text(str(main))
    assert meta["bib_source"] == "main.bbl"
    (tmp_path / "main.bbl").write_text("\\refsection{0}\\entry{k1}{article}{}\\endentry",
                                       encoding="utf-8")
    with pytest.raises(ValueError, match="no title or author"):
        tex._tex_text(str(main))


def test_link_macros_in_a_bibitem_leave_a_clean_doi():
    # Reviewer F10: "\doi{10.x}" and "\href{https://doi.org/10.x}{\path{doi:10.x}}"
    # kept their braces, and the DOI "10.3322/caac.21763}" could not resolve.
    result, _ = parse_manuscript.parse(str(_CASES / "f10_doi_macro.tex"), window=1)
    assert [r["doi"] for r in result["references"]] == [
        "10.3322/caac.21763", "10.1038/nature25183"]
    assert not any("{" in r["raw_entry"] or "}" in r["raw_entry"]
                   for r in result["references"])


def test_a_natbib_bbl_from_an_arxiv_source_reads_whole():
    # Second review, arXiv form: main.tex beside main.bbl from plainnat/unsrtnat,
    # whose entries carry \newblock, \penalty0 and \doi{...}.
    result, _ = parse_manuscript.parse(str(_CASES / "natbib_bbl" / "main.tex"), window=1)
    refs = result["references"]
    assert len(refs) == 18
    assert refs[0]["doi"] == "10.3322/caac.21763"
    assert refs[1]["doi"] == "10.1038/nature25183"
    assert not any("penalty" in r["raw_entry"] or "}" in r["raw_entry"] for r in refs)
    assert all(c.get("ref_id") for c in result["citations"])


def test_bib_values_are_read_with_braces_at_any_depth():
    """Zotero and Better BibTeX wrap capitalised words in double braces."""
    text = r"""@article{zotero,
  author = {Reck, Martin and {Rodr{\'i}guez-Abreu}, Delvys},
  title = {Pembrolizumab versus {{Chemotherapy}} for {{PD-L1}}\textendash{{Positive Non}}\textendash{} Small},
  journal = "The {"}Lancet{"}",
  year = 2016
}
@article{triple,
  title = {{Title with {PD-L1} inside \{ here}},
  year = {2017}
}
@article{broken,
  title = {An {{unclosed value},
}
@article{after,
  title = {The next entry},
  year = {2018}
}
}}
"""
    entries = {entry[0]: entry[1:] for entry in parse_bib("x.bib", text)}
    assert entries["zotero"][0] == (
        "Reck, Martin and Rodríguez-Abreu, Delvys. "
        'Pembrolizumab versus Chemotherapy for PD-L1–Positive Non– Small. The "Lancet". 2016.')
    assert entries["triple"][0] == "Title with PD-L1 inside \\ here. 2017."
    # A broken value never takes in the entry that follows it.
    assert entries["after"][0] == "The next entry. 2018."
    assert "@" not in entries["broken"][0]


def test_bib_reads_the_biblatex_date_and_journaltitle():
    template = """@article{k,
  author = {Reck, Martin},
  title = {A title},
  %s,
  %s,
  pages = {2078--2092},
  volume = {378},
  doi = {10.1056/NEJMoa1801005}
}
"""
    classic = parse_bib("x.bib", template % ("journal = {NEJM}", "year = {2016}"))
    for date in ("2016-11-10", "2016-11", "2016"):
        text = template % ("journaltitle = {NEJM}", "date = {%s}" % date)
        assert parse_bib("x.bib", text) == classic
    assert classic[0][2] == 2016
    # A range is not read, and the classic fields win over the biblatex ones.
    ranged = parse_bib("x.bib", template % ("journal = {NEJM}", "date = {2016/2017}"))
    assert ranged[0][2] is None and "2016" not in ranged[0][1]
    both = template % ("journal = {NEJM}, journaltitle = {Other}",
                       "year = {2016}, date = {1999}")
    assert parse_bib("x.bib", both)[0][1:3] == classic[0][1:3]
