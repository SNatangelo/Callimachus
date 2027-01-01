#!/usr/bin/env python3
# tests/test_text_formats_a5.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Text formats: pandoc citeproc Markdown, encodings, probe, superscripts after tokens.

Cases: S310a (citeproc divs as the bibliography), S310b
(.txt/.md encodings), S310c (file_probe), S35 (a raised marker after a name, a number
or a sample size is a citation; only an exponent is not).
"""

from __future__ import annotations

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import file_probe, parse_manuscript
from core.parse.citation_schemes import numeric
from core.parse.extractors import markdown, superscript, text_decode, txt

ENTRIES = [
    "R. L. Siegel, K. D. Miller, N. S. Wagle, and A. Jemal, Cancer statistics, 2023, CA Cancer J Clin, vol. 73, no. 1, pp. 17-48, 2023.",
    "D. R. Aberle, A. M. Adams, C. D. Berg, et al., Reduced lung-cancer mortality with low-dose computed tomographic screening, N Engl J Med, vol. 365, no. 5, pp. 395-409, 2011.",
    "M. Reck, D. Rodriguez-Abreu, A. G. Robinson, et al., Pembrolizumab versus chemotherapy for PD-L1-positive lung cancer, N Engl J Med, vol. 375, no. 19, pp. 1823-1833, 2016.",
    "L. Gandhi, D. Rodriguez-Abreu, S. Gadgeel, et al., Pembrolizumab plus chemotherapy in metastatic lung cancer, N Engl J Med, vol. 378, no. 22, pp. 2078-2092, 2018.",
    "J. C. Soria, Y. Ohe, J. Vansteenkiste, et al., Osimertinib in untreated EGFR-mutated lung cancer, N Engl J Med, vol. 378, no. 2, pp. 113-125, 2018.",
    "S. Peters, D. R. Camidge, A. T. Shaw, et al., Alectinib versus crizotinib in untreated ALK-positive lung cancer, N Engl J Med, vol. 377, no. 9, pp. 829-838, 2017.",
]
BODY = (
    "Lung cancer remains the leading cause of cancer death worldwide \\[1\\].\n\n"
    "Screening with low-dose computed tomography reduced mortality \\[2\\].\n\n"
    "Immunotherapy changed first-line treatment of advanced disease \\[3\\], \\[4\\].\n\n"
    "Targeted agents improved outcomes in selected patients \\[5\\], \\[6\\].\n\n"
)


def _parse(path):
    result, _ = parse_manuscript.parse(str(path), 1, "auto")
    return result


def _cited(result):
    ref = {r["id"]: r["ref_number"] for r in result["references"]}
    return sorted({ref[c["ref_id"]] for c in result["citations"] if c.get("ref_id") in ref})


def test_pandoc_gfm_citeproc_divs_are_the_bibliography(tmp_path):
    entries = "\n".join(
        f'<div id="ref-k{i}" class="csl-entry">\n\n<span class="csl-left-margin">\\[{i}\\]\n'
        f'</span><span class="csl-right-inline">{e}</span>\n\n</div>\n'
        for i, e in enumerate(ENTRIES, 1))
    text = (f"# Introduction\n\n{BODY}# References\n\n"
            f'<div id="refs" class="references csl-bib-body">\n\n{entries}\n</div>\n')
    path = tmp_path / "gfm.md"
    path.write_text(text, encoding="utf-8")
    result = _parse(path)
    assert len(result["references"]) == 6
    assert not any("<div" in r["raw_entry"] for r in result["references"])
    assert _cited(result) == [1, 2, 3, 4, 5, 6]


def test_pandoc_markdown_fenced_citeproc_divs_are_the_bibliography(tmp_path):
    entries = "\n".join(
        f"::: {{#ref-k{i} .csl-entry}}\n[\\[{i}\\]]{{.csl-left-margin}}\n"
        f"[{e}]{{.csl-right-inline}}\n:::\n"
        for i, e in enumerate(ENTRIES, 1))
    text = (f"# Introduction\n\n{BODY}# References {{#references .unnumbered}}\n\n"
            f"::: {{#refs .references .csl-bib-body}}\n{entries}:::\n")
    path = tmp_path / "fenced.md"
    path.write_text(text, encoding="utf-8")
    result = _parse(path)
    assert len(result["references"]) == 6
    assert not any(":::" in r["raw_entry"] or "csl-" in r["raw_entry"]
                   for r in result["references"])
    assert _cited(result) == [1, 2, 3, 4, 5, 6]


def test_latin1_text_is_refused_not_decoded_with_replacement(tmp_path):
    path = tmp_path / "latin1.txt"
    path.write_bytes("Il carcinoma polmonare è la prima causa [1].\n".encode("latin-1"))
    with pytest.raises(ValueError, match="not UTF-8 text"):
        txt.extract(str(path), ocr_lang="eng", ocr_notice=None, manuscript_ocr=False)
    md = tmp_path / "latin1.md"
    md.write_bytes("Il carcinoma polmonare è la prima causa [1].\n".encode("cp1252"))
    with pytest.raises(ValueError, match="not UTF-8 text"):
        markdown.extract(str(md), ocr_lang="eng", ocr_notice=None, manuscript_ocr=False)


@pytest.mark.parametrize("codec", ["utf-16", "utf-32", "utf-8-sig"])
def test_bom_encodings_are_decoded_exactly(tmp_path, codec):
    path = tmp_path / "bom.txt"
    path.write_bytes("Il carcinoma è la prima causa [1].\n".encode(codec))
    assert text_decode.read_text(str(path)) == "Il carcinoma è la prima causa [1].\n"


def test_utf16_without_bom_is_refused(tmp_path):
    path = tmp_path / "nobom.txt"
    path.write_bytes("Lung cancer is the first cause [1].\n".encode("utf-16-le"))
    with pytest.raises(ValueError, match="not UTF-8 text"):
        text_decode.read_text(str(path))


def test_probe_utf16_bom_is_text(tmp_path):
    path = tmp_path / "u16.txt"
    path.write_bytes(("Lung cancer is the first cause of death [1]. " * 5).encode("utf-16"))
    assert file_probe.probe_extractor(str(path), txt)["detected_format"] == "text"


@pytest.mark.parametrize("data", [
    ("Il carcinoma polmonare è la prima causa di morte. " * 5).encode("latin-1"),
    ("Lung cancer is the first cause of death. " * 5).encode("utf-16-le"),
])
def test_probe_non_utf8_text_names_the_encoding(tmp_path, data):
    path = tmp_path / "enc.txt"
    path.write_bytes(data)
    with pytest.raises(file_probe.FileProbeError, match="not UTF-8 text") as err:
        file_probe.probe_extractor(str(path), txt)
    assert "format mismatch" not in str(err.value)


def test_probe_markdown_starting_with_html_block_is_markdown(tmp_path):
    path = tmp_path / "div.md"
    path.write_text('<div align="center">\n\n# Title\n\n</div>\n\nSome text [1].\n', encoding="utf-8")
    assert file_probe.probe_extractor(str(path), markdown)["detected_format"] == "text"


def test_probe_html_document_in_md_is_still_html(tmp_path):
    path = tmp_path / "doc.md"
    path.write_text("<!DOCTYPE html><html><body>x</body></html>", encoding="utf-8")
    with pytest.raises(file_probe.FormatMismatchError):
        file_probe.probe_extractor(str(path), markdown)


TOKENS = [
    "PD-L1", "HER2", "p53", "CD8", "BRCA1", "TP53", "2019", "IMpower150",
    "CheckMate 227", "week 12", "grade 3", "CA 19-9", "ECOG 0\u20131", "KRAS G12C",
    "EGFR T790M", "(n = 305)", "phase I", "2.0 m",
]
RAISED = {
    "unicode": "\u2077", "html": "<sup>7</sup>", "pandoc": "^7^",
}


@pytest.mark.parametrize("fmt", sorted(RAISED))
@pytest.mark.parametrize("token", TOKENS)
def test_raised_marker_after_token_is_a_citation(token, fmt):
    converted, found = superscript.convert(f"Benefit in {token}{RAISED[fmt]} and more.")
    assert found and "\u27e6SUP:7\u27e7" in converted


@pytest.mark.parametrize("token", TOKENS)
def test_numeric_scheme_keeps_sup_marker_after_token(token):
    assert numeric.find_markers(f"Benefit in {token}\u27e6SUP:7\u27e7 and more.")


@pytest.mark.parametrize("text", [
    "a titre of 10\u2076 cells", "a titre of 10^6^ cells", "10<sup>6</sup> cells",
    "\u00d710\u2076 cells", "an area of 5 m\u00b2 and", "an area of 5 m^2^ and",
    "a volume of 3 cm\u00b3 and", "a rate of 2 s\u207b\u00b9 here",
])
def test_exponents_are_not_citations(text):
    assert superscript.convert(text) == (text, False)


def test_numeric_scheme_unit_squared_is_not_a_marker_but_a_unit_citation_is():
    assert not numeric.find_markers("an area of 5 m\u27e6SUP:2\u27e7 and")
    assert numeric.find_markers("a length of 2.0 m\u27e6SUP:7\u27e7 and")


def test_crlf_markdown_keeps_its_citeproc_entries(tmp_path):
    path = tmp_path / "crlf.md"
    path.write_bytes(b"# Refs\r\n\r\n::: {#ref-k1 .csl-entry}\r\n[A B, title.]{.csl-right-inline}\r\n:::\r\n")
    assert "csl-" not in markdown._md_text(str(path))


# --- A raised number after a closing parenthesis ---------------------------

@pytest.mark.parametrize("lead", [
    "Benefit was seen (HR=0.69)", "Dosing was (75 mg/m2)",
    "Survival improved (HR 0\u00b769, 95% CI 0\u00b751\u20130\u00b774)", "Withdrawals (n=45)",
])
def test_a_raised_number_after_a_quantity_annotation_is_a_citation(lead):
    assert numeric.find_markers(f"{lead}\u27e6SUP:8\u27e7 overall in the trial.")


@pytest.mark.parametrize("lead", [
    "The loss is (a+b)", "The score is (head + bias)",
    "with y = (W + 1)",
])
def test_a_raised_number_after_an_expression_is_not_a_citation(lead):
    assert not numeric.find_markers(f"{lead}\u27e6SUP:2\u27e7 over the batch.")


@pytest.mark.parametrize("text", [
    "The loss is (a+b)<sup>2</sup> over the batch.",
    "We minimise (x+1)^2^ over the batch.",
])
def test_an_explicit_superscript_after_an_expression_is_not_a_citation(text):
    converted, _ = superscript.convert(text)
    assert not numeric.find_markers(converted)


def test_an_explicit_superscript_after_an_annotation_is_a_citation():
    converted, _ = superscript.convert("Benefit was seen (HR=0.69)<sup>3</sup> overall.")
    assert numeric.find_markers(converted)
