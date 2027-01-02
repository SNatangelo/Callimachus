# tests/test_parse_latex_typed_numeric_keys.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
r"""\cite{3} above a reference list typed by hand is the entry that prints 3.

The keys were numbered in the order in which the text cites them: \cite{3} cited first was
checked against reference 1.  Where a \bibitem or a .bib defines the keys, they stay names.
"""

import pytest

from core.parse import parse_manuscript
from core.parse.manuscript_input import CitationsWithoutList

ALFARO, BERTOLI, CASTRO = SOURCES = [
    "Alfaro JM, Benson K. Screening for hypertension in rural adults. Lancet. 2015;385(2):101-110.",
    "Bertoli R, Conti M. Outcomes of early hip surgery in older people. BMJ. 2016;352(1):20-29.",
    "Castro L, Dunn P. Statin use after a first stroke. JAMA. 2018;320(4):300-309.",
]
SENTENCES = [
    "Statins after a first stroke reduced recurrence {}.",
    "Screening found many untreated adults in rural clinics {}.",
    "Early hip surgery lowered mortality in older people {}.",
    "Rehabilitation at home helped many patients recover {}.",
]


def _typed(label="{}. ", entries=SOURCES, numbers=(1, 2, 3)):
    return "\\section*{References}\n\n" + "\n\n".join(
        label.replace("{}", str(number)) + entry for number, entry in zip(numbers, entries))


def _parse(tmp_path, cites, bibliography):
    path = tmp_path / "paper.tex"
    body = "\n".join(sentence.format(cite) for sentence, cite in zip(SENTENCES, cites))
    path.write_text("\\documentclass{article}\n\\begin{document}\n\\section{Introduction}\n"
                    + body + "\n\n" + bibliography + "\n\\end{document}\n", encoding="utf-8")
    return parse_manuscript.parse(str(path), window=1)[0]


def _linked(result, count):
    """For each sentence, the works its citations are linked to."""
    entries = {ref["id"]: ref["raw_entry"] for ref in result["references"]}
    linked = [[] for _ in range(count)]
    claims = {claim["id"]: next(i for i, sentence in enumerate(SENTENCES)
                                if claim["sentence"].startswith(sentence[:20]))
              for claim in result["claims"]}
    for citation in result["citations"]:
        entry = entries[citation["ref_id"]]
        linked[claims[citation["claim_id"]]].append(next(s for s in SOURCES if s in entry))
    return linked


def _orphans(result):
    return [orphan["ref_number"] for orphan in result["_debug"]["orphans"]]


@pytest.mark.parametrize("label", [
    "{}. ", "{}) ", "[{}] ", "({}) ", "$^{{}}$ ", "\\textsuperscript{{}} ", "{} ", "\\noindent {}. ",
    "\\textbf{{}.} ", "{}.~"])
def test_a_plain_number_is_the_printed_one(tmp_path, label):
    result = _parse(tmp_path, ["\\cite{3}", "\\cite{1}", "\\cite{2}"], _typed(label))
    assert _linked(result, 3) == [[CASTRO], [ALFARO], [BERTOLI]]
    assert _orphans(result) == []
    assert result["_debug"]["extract"]["unknown_cite_keys"] == {}


@pytest.mark.parametrize("cite, works", [
    ("\\cite{2,3}", [BERTOLI, CASTRO]), ("\\cite{3, 1}", [ALFARO, CASTRO]),
    ("\\cite{3}\\cite{2}", [BERTOLI, CASTRO]), ("\\citep[see][p.~4]{3}", [CASTRO]),
    ("\\citet*{ 2 }", [BERTOLI]), ("\\cites{3}{2}", [BERTOLI, CASTRO]), ("\\cite{03}", [CASTRO])])
def test_every_form_of_the_command(tmp_path, cite, works):
    result = _parse(tmp_path, [cite], _typed())
    assert _linked(result, 1) == [works]
    assert _orphans(result) == []


def test_the_printed_number_is_not_the_place_in_the_list(tmp_path):
    cites = ["\\cite{3}", "\\cite{1}", "\\cite{2}"]
    result = _parse(tmp_path, cites, _typed(entries=[BERTOLI, CASTRO, ALFARO], numbers=(2, 3, 1)))
    assert _linked(result, 3) == [[CASTRO], [ALFARO], [BERTOLI]]
    # "[4]" is the third entry: 4 is linked to it, and 3 to nothing.
    result = _parse(tmp_path, ["\\cite{4}", "\\cite{3}", "\\cite{1}"], _typed("[{}] ", numbers=(1, 2, 4)))
    assert _linked(result, 3) == [[CASTRO], [], [ALFARO]]
    assert len(_orphans(result)) == 1


@pytest.mark.parametrize("key, shown", [("9", 9), ("500", 500), ("0", 4), ("2019", 4), ("12345678901", 4)])
def test_a_number_without_an_entry_is_told(tmp_path, key, shown):
    result = _parse(tmp_path, ["\\cite{%s}" % key, "\\cite{3,%s}" % key, "\\cite{1}"], _typed())
    assert _linked(result, 3) == [[], [CASTRO], [ALFARO]]
    assert _orphans(result) == [shown, shown]
    assert result["_debug"]["extract"]["unknown_cite_keys"] == {key: shown}


def test_a_number_printed_twice_is_linked_to_neither(tmp_path):
    result = _parse(tmp_path, ["\\cite{3}", "\\cite{1}"], _typed(numbers=(1, 1, 3)))
    assert _linked(result, 2) == [[CASTRO], []]
    assert _orphans(result) == [4]


def _many(count):
    return [f"Larsen I, Hult F. Decay of weights, part {n}. BMJ. 2016." for n in range(1, count + 1)]


def _openings(result):
    """The start of each sentence that cites, with the entries that its citations are linked to."""
    entries = {ref["id"]: ref["raw_entry"] for ref in result["references"]}
    return [(claim["sentence"][:10], [entries[c["ref_id"]] for c in result["citations"]
                                      if c["claim_id"] == claim["id"]]) for claim in result["claims"]]


def _refused(tmp_path, cites, bibliography):
    with pytest.raises(CitationsWithoutList) as refusal:
        _parse(tmp_path, cites, bibliography)
    return str(refusal.value)


@pytest.mark.parametrize("key", ["smith", "1000", "0"])
def test_a_key_that_no_number_is_left_for_stops_the_document(tmp_path, key):
    """No marker can say "no entry", and without one the sentence would pass as uncited."""
    typed = _typed(entries=_many(999), numbers=range(1, 1000))
    said = _refused(tmp_path, ["\\cite{%s}" % key, "\\cite{1}", "\\cite{998,%s}" % key], typed)
    assert "cites 3 different" in said and "1 of them has no entry in the reference list: \\cite{%s}." % key in said


def test_an_entry_numbered_1000_or_more_stops_the_document_that_cites_it(tmp_path):
    """Markers are read up to 999: "[1001]" would take the citation and its sentence away."""
    said = _refused(tmp_path, ["\\cite{1000}", "\\cite{1}"], _typed(numbers=(1, 2, 1000)))
    assert "goes up to number 1000." in said and "no number for \\cite{1000}." in said
    typed = _typed(entries=_many(1002), numbers=range(1, 1003))
    said = _refused(tmp_path, ["\\cite{1001}", "\\cite{1}", "\\cite{2,1002}"], typed)
    assert "goes up to number 1002." in said and "no number for \\cite{1001}, \\cite{1002}." in said
    assert "\\bibitem" in said and ".bib" in said


@pytest.mark.parametrize("count", [999, 1002])
def test_a_long_list_whose_cited_entries_can_be_followed_is_read(tmp_path, count):
    entries = _many(count)
    result = _parse(tmp_path, ["\\cite{999}", "\\cite{1}"], _typed(entries=entries, numbers=range(1, count + 1)))
    assert _openings(result) == [("Statins af", [entries[998]]), ("Screening ", [entries[0]])]
    assert len(result["references"]) == count and _orphans(result) == []


def test_a_name_that_opens_with_a_number_is_no_label(tmp_path):
    entries = ["5 Rights Foundation. Disrupted childhood: the cost of design. London; 2018.", BERTOLI, CASTRO]
    result = _parse(tmp_path, ["\\cite{1}", "\\cite{2}", "\\cite{5}"], _typed("", entries))
    assert [linked for _opening, linked in _openings(result)] == [[entry] for entry in entries]


def test_each_key_without_an_entry_has_its_own_number(tmp_path):
    result = _parse(tmp_path, ["\\cite{3}", "\\cite{a}", "\\cite{b}", "\\cite{2019}"], _typed())
    assert _orphans(result) == [4, 5, 6]
    # Nothing links the plain numbers, so that names keep their order: 2 is the second name.
    result = _parse(tmp_path, ["\\cite{a}", "\\cite{b}", "\\cite{c}", "\\cite{2}"], _typed(numbers=(5, 6, 7)))
    assert _orphans(result) == [1, 2, 3, 8]


@pytest.mark.parametrize("printed", ["(4)", "[4]", "{[}4{]}", "(3--5)", "(2, 4)"])
def test_the_number_of_a_key_without_an_entry_is_not_one_that_the_text_prints(tmp_path, printed):
    result = _parse(tmp_path, ["\\cite{3}", "in group %s \\cite{alfaro}" % printed], _typed())
    number = result["_debug"]["extract"]["unknown_cite_keys"]["alfaro"]
    assert number == (6 if printed == "(3--5)" else 5)
    assert _orphans(result).count(number) == 1


def test_an_address_that_the_text_cites_below_steps_is_no_unknown_key(tmp_path):
    below = ("\n\n\\section*{Appendix}\n\n1. Take the first reading.\n\n2. Take the second reading.\n\n"
             "3. Take the third reading.\n\n4. https://example.org/protocol")
    result = _parse(tmp_path, ["\\cite{4}"], _typed() + below)
    assert _openings(result) == [("Statins af", ["https://example.org/protocol"])]
    assert result["_debug"]["extract"]["unknown_cite_keys"] == {}


def test_a_name_beside_numbers_is_not_guessed(tmp_path):
    cites = ["\\cite{3}", "\\cite{alfaro}", "\\cite{2}", "\\cite{1}"]
    result = _parse(tmp_path, cites, _typed())
    assert _linked(result, 4) == [[CASTRO], [], [BERTOLI], [ALFARO]]
    assert _orphans(result) == [4]


def test_names_keep_their_order(tmp_path):
    names = ["\\cite{alfaro}", "\\cite{bertoli}", "\\cite{castro}"]
    result = _parse(tmp_path, names, _typed())
    assert _linked(result, 3) == [[ALFARO], [BERTOLI], [CASTRO]]
    # A year that names no entry does not say that the keys are the numbers of the list.
    result = _parse(tmp_path, [*names[:2], "\\cite{2019}"], _typed())
    assert _linked(result, 3) == [[ALFARO], [BERTOLI], []]


def test_a_list_without_printed_numbers_is_read_as_before(tmp_path):
    result = _parse(tmp_path, ["\\cite{3}", "\\cite{1}"], _typed(""))
    assert _linked(result, 2) == [[ALFARO], [BERTOLI]]


def test_steps_below_the_list_do_not_take_its_numbers(tmp_path):
    steps = "\n\n\\section*{Appendix}\n\n" + "\n\n".join(
        f"{n}. Take reading number {n} of the pressure." for n in range(1, 6))
    result = _parse(tmp_path, ["\\cite{3}", "\\cite{1}", "\\cite{2}", "\\cite{4}"], _typed() + steps)
    assert _linked(result, 4) == [[CASTRO], [ALFARO], [BERTOLI], []]
    assert _orphans(result) == [4]


BIBITEMS = "".join(f"\\bibitem{{{key}}} {entry}\n" for key, entry in zip((3, 1, 2), SOURCES))
THEBIBLIOGRAPHY = "\\begin{thebibliography}{9}\n" + BIBITEMS + "\\end{thebibliography}\n"
BIB = "".join(
    f"@article{{{key}, author={{{author}}}, title={{{title}}}, journal={{BMJ}}, year={{2016}}}}\n"
    for key, author, title in [(3, "Alfaro, JM", "First"), (1, "Bertoli, R", "Second"), (2, "Castro, L", "Third")])


@pytest.mark.parametrize("source", ["thebibliography", "bbl", "bib", "missing"])
def test_a_key_that_the_document_defines_stays_a_name(tmp_path, source):
    if source == "bbl":
        (tmp_path / "refs.bbl").write_text(THEBIBLIOGRAPHY, encoding="utf-8")
    elif source == "bib":
        (tmp_path / "refs.bib").write_text(BIB, encoding="utf-8")
    # A .bib that is not beside the source defines the keys too: its list is not the typed one.
    bibliography = {"thebibliography": THEBIBLIOGRAPHY, "missing": _typed() + "\n\n\\bibliography{refs}"}.get(
        source, "\\bibliography{refs}")
    result = _parse(tmp_path, ["\\cite{3}", "\\cite{1}", "\\cite{2}"], bibliography)
    entries = {ref["id"]: ref["raw_entry"] for ref in result["references"]}
    assert [entries[citation["ref_id"]].split()[0].strip(",") for citation in result["citations"]] == [
        "Alfaro", "Bertoli", "Castro"]
