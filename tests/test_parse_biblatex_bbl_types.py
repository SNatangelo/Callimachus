"""biblatex ``.bbl`` records other than a recent-format journal article.

Names as biber wrote them before biblatex 3.3 were dropped, and entries with no
journal were rendered as one run in which the readers took the proceedings
title, the publisher or the institution for the title.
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
from core.parse.extractors.tex_biblatex_bbl import biblatex_bbl_entries

_PEOPLE = [("He", "Kaiming"), ("Zhang", "Xiangyu")]


def _new_name(family, given):
    initials = "\\bibinitperiod\\bibinitdelim ".join(g[0] for g in given.split())
    rest = (f",given={{{given}}},giveni={{{initials}\\bibinitperiod}}"
            if given else "")
    return f"{{{{hash=ab}}{{family={{{{{family}}}}},familyi={{{family[0]}}}{rest}}}}}%\n"


def _old_name(family, given, prefix="", head="hash=ab"):
    initials = "\\bibinitperiod\\bibinitdelim ".join(g[0] for g in given.split())
    return (f"{{{{{head}}}{{{family}}}{{{family.lstrip('{')[0]}\\bibinitperiod}}{{{given}}}"
            f"{{{initials}{chr(92) + 'bibinitperiod' if given else ''}}}"
            f"{{{prefix}}}{{{prefix[:1]}}}{{}}{{}}}}%\n")


def _entry(kind, authors=(), editors=(), lists=(), verbs=(), names=_new_name, **fields):
    text = f"\\entry{{k}}{{{kind}}}{{}}\n"
    for role, people in (("author", authors), ("editor", editors)):
        if people:
            body = "".join(names(*p) for p in people)
            text += f"\\name{{{role}}}{{{len(people)}}}{{}}{{%\n{body}}}\n"
    for name, value in lists:
        text += f"\\list{{{name}}}{{1}}{{%\n{{{value}}}%\n}}\n"
    for name, value in fields.items():
        text += f"\\field{{{name}}}{{{value}}}\n"
    for name, value in verbs:
        text += f"\\verb{{{name}}}\n\\verb {value}\n\\endverb\n"
    return text + "\\endentry\n"


def _line(entry):
    ((_key, line),) = biblatex_bbl_entries(entry, "main.bbl")
    return line


def _read(tmp_path, entry):
    """The reference the whole parse makes of one ``.bbl`` record."""
    main = tmp_path / "main.tex"
    main.write_text("\\begin{document}A claim is made \\cite{k}.\n"
                    "\\bibliography{refs}\n\\end{document}", encoding="utf-8")
    (tmp_path / "main.bbl").write_text("\\refsection{0}\n" + entry, encoding="utf-8")
    result, _ = parse_manuscript.parse(str(main), window=1)
    (reference,) = result["references"]
    return reference


_JOURNAL = dict(journaltitle="New England Journal of Medicine", volume="375",
                number="19", year="2016", pages="1823\\bibrangedash 1833",
                title="Pembrolizumab versus Chemotherapy")


@pytest.mark.parametrize("head", ["hash=ab", "", "uniquename=0,uniquepart=base,hash=ab"])
def test_authors_are_read_in_the_name_form_before_biblatex_33(tmp_path, head):
    people = [("Reck", "Martin", "", head), ("Oord", "Aaron", "van\\bibnamedelima den", head),
              ("Peters", "Dee Ross", "", head)]
    entry = _entry("article", people, names=_old_name, **_JOURNAL)
    assert _line(entry) == (
        "Reck M, van den Oord A, Peters DR. Pembrolizumab versus Chemotherapy. "
        "New England Journal of Medicine. 2016. 375(19):1823-1833.")
    assert _read(tmp_path, entry)["title"] == "Pembrolizumab versus Chemotherapy"


def test_a_collective_and_more_authors_in_the_old_form():
    entry = _entry("article", [("{World Health Organization}", "")], names=_old_name,
                   **_JOURNAL) .replace("\\field{", "\\true{moreauthor}\n\\field{", 1)
    assert _line(entry).startswith("World Health Organization, et al. Pembrolizumab")


def test_an_unknown_name_layout_gives_no_shortened_byline():
    entry = _entry("article", [("Reck", "Martin"), ("Horn", "Leora")],
                   names=_old_name, **_JOURNAL).replace("{}{}}%\n}", "}%\n}")
    assert _line(entry).startswith("Pembrolizumab versus Chemotherapy. ")


def test_a_journal_article_keeps_its_line():
    entry = _entry("article", _PEOPLE, verbs=[("doi", "10.1000/x"), ("eprint", "1601.00001")],
                   eprinttype="arxiv", **_JOURNAL)
    assert _line(entry) == (
        "He K, Zhang X. Pembrolizumab versus Chemotherapy. New England Journal of "
        "Medicine. 2016. 375(19):1823-1833. doi:10.1000/x.")


@pytest.mark.parametrize("booktitle", [
    "Proceedings of the IEEE Conference on Computer Vision",
    "Proceedings of the 2015 ACM Conference",
    "NeurIPS 2019",
])
def test_a_proceedings_paper_keeps_its_title_and_year(tmp_path, booktitle):
    reference = _read(tmp_path, _entry(
        "inproceedings", _PEOPLE, title="Learning to learn", booktitle=booktitle,
        year="2016"))
    assert (reference["title"], reference["year"]) == ("Learning to learn", 2016)


def test_a_one_word_title_is_still_read_in_a_proceedings(tmp_path):
    reference = _read(tmp_path, _entry(
        "inproceedings", _PEOPLE, title="Dropout",
        booktitle="Proceedings of ICML", year="2016"))
    assert reference["title"] == "Dropout"


def test_the_subtitle_belongs_to_the_title(tmp_path):
    reference = _read(tmp_path, _entry(
        "inproceedings", _PEOPLE, title="Adam",
        subtitle="A Method for Stochastic Optimization",
        booktitle="3rd International Conference on Learning Representations",
        year="2015"))
    assert reference["title"] == "Adam: A Method for Stochastic Optimization"


@pytest.mark.parametrize("editors, label", [
    ([("Smola", "Alex")], "Smola A, editor. "),
    ([("Smola", "Alex"), ("Bartlett", "Peter")], "Smola A, Bartlett P, editors. "),
])
def test_a_collection_with_editors_only(tmp_path, editors, label):
    entry = _entry("collection", editors=editors, lists=[("publisher", "MIT Press")],
                   title="Advances in Kernel Methods", year="1999")
    assert _line(entry).startswith(label)
    assert _read(tmp_path, entry)["title"] == "Advances in Kernel Methods"


def test_a_thesis_keeps_its_title_and_institution(tmp_path):
    entry = _entry("thesis", [("Srivastava", "Nitish")],
                   lists=[("institution", "University of Toronto")],
                   title="Improving Neural Networks with Dropout", year="2013")
    assert "University of Toronto" in _line(entry)
    assert _read(tmp_path, entry)["title"] == "Improving Neural Networks with Dropout"


@pytest.mark.parametrize("kind, author, title", [
    ("report", "World Health Organization", "Global Tuberculosis Report 2022"),
    ("online", "National Cancer Institute", "SEER Cancer Statistics Review"),
])
def test_a_collective_author_is_not_taken_for_the_title(tmp_path, kind, author, title):
    reference = _read(tmp_path, _entry(
        kind, [(author, "")], title=title, year="2022",
        verbs=[("url", "https://example.org/page")]))
    assert reference["title"] == title


@pytest.mark.parametrize("kind", ["online", "misc"])
@pytest.mark.parametrize("number", ["1706.03762", "hep-th/9711200"])
def test_the_arxiv_number_is_kept(tmp_path, kind, number):
    entry = _entry(kind, _PEOPLE, title="Attention Is All You Need", year="2017",
                   eprinttype="arxiv", verbs=[("eprint", number)])
    assert number in _line(entry)
    assert _read(tmp_path, entry)["title"] == "Attention Is All You Need"


@pytest.mark.parametrize("author", [
    "W3C", "GBD 2019 Collaborators", "Ministero della Salute",
])
def test_a_byline_not_read_before_a_year_keeps_the_plain_shape(tmp_path, author):
    entry = _entry("report", [(author, "")], title="A European strategy for data",
                   year="2022")
    assert _line(entry) == f"{author}. A European strategy for data. 2022."
    assert _read(tmp_path, entry)["title"] == "A European strategy for data"


@pytest.mark.parametrize("kind", ["book", "mvbook", "manual", "booklet"])
@pytest.mark.parametrize("title, publisher, edition", [
    ("Deep Learning", "MIT Press", ""),
    ("The Elements of Statistical Learning", "Springer", "2"),
    ("Global Tuberculosis Report 2022", "World Health Organization", ""),
])
def test_an_authored_book_keeps_title_year_and_author(
        tmp_path, kind, title, publisher, edition):
    extra = {"edition": edition} if edition else {}
    reference = _read(tmp_path, _entry(
        kind, [("Srivastava", "Nitish")], lists=[("publisher", publisher)],
        title=title, year="2016", **extra))
    assert (reference["title"], reference["year"]) == (title, 2016)
    assert reference["authors"] == ["Srivastava N"]


def test_a_book_whose_title_is_read_keeps_its_line():
    entry = _entry("book", [("American Psychological Association", "")],
                   lists=[("publisher", "Springer")],
                   title="The Elements of Statistical Learning", edition="2", year="2009")
    assert _line(entry) == (
        "American Psychological Association. "
        "The Elements of Statistical Learning. Springer. 2009.")


@pytest.mark.parametrize("kind", ["article", "unpublished", "report"])
def test_the_arxiv_number_is_kept_without_a_journal(tmp_path, kind):
    entry = _entry(kind, _PEOPLE, title="Attention Is All You Need", year="2017",
                   eprinttype="arxiv", verbs=[("eprint", "1706.03762")])
    reference = _read(tmp_path, entry)
    assert reference["title"] == "Attention Is All You Need"
    assert reference["doi"] == "10.48550/arXiv.1706.03762"


@pytest.mark.parametrize("container", ["journaltitle", "booktitle"])
def test_no_arxiv_number_beside_a_journal_or_a_book(container):
    entry = _entry("article" if container == "journaltitle" else "inproceedings",
                   _PEOPLE, title="A study of things", year="2017",
                   eprinttype="arxiv", verbs=[("eprint", "1706.03762")],
                   **{container: "Things"})
    assert "1706.03762" not in _line(entry)
