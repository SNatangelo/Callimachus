"""A pandoc manuscript whose reference list is in another file is refused, not read as empty."""

import pytest

from core.parse import parse_manuscript
from core.parse.extractors import markdown_citeproc as citeproc
from core.parse.manuscript_input import CitationMarkersLost

PANDOC = """# Introduction

Pembrolizumab improved survival in untreated disease [@reck2016]. Adding
pembrolizumab to chemotherapy helped regardless of PD-L1 expression
[@gandhi2018]. @borghaei2015 showed that nivolumab was superior to
docetaxel. Alectinib was superior to crizotinib [see
@peters2017; @soria2018].

# References {#references .unnumbered}
"""


def _parse(tmp_path, text):
    path = tmp_path / "paper.md"
    path.write_text(text, encoding="utf-8")
    return parse_manuscript.parse(str(path), 1)


def test_pandoc_keys_without_a_list_are_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("CITATION_VERIFIER_ALLOW_LOST_MARKERS", raising=False)
    with pytest.raises(CitationMarkersLost) as stop:
        _parse(tmp_path, PANDOC)
    assert "pandoc keys" in str(stop.value) and "--citeproc" in str(stop.value)
    assert "[@reck2016]" in str(stop.value)
    assert "not in the file" in stop.value.headline


def test_parse_anyway_still_says_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_ALLOW_LOST_MARKERS", "1")
    result, debug_md = _parse(tmp_path, PANDOC)
    keys = result["_debug"]["extract"][citeproc.META_KEY]
    assert result["references"] == [] and keys == "[@reck2016]"
    assert citeproc.WARNING_OPENING in debug_md


def test_desktop_gives_the_reason():
    from core.gui.analysis.activity_text import _pandoc_keys_stop
    text = {"process_pandoc_keys_without_list": "reason"}
    for line in (citeproc.KeysWithoutList.headline,
                 "[Parse] WARNING: " + citeproc.warning_text("[@a]")):
        assert _pandoc_keys_stop(line, text) == "reason"
    assert _pandoc_keys_stop("[Parse] WARNING: other", text) is None


def test_a_list_that_was_read_says_nothing(tmp_path):
    result, _ = _parse(tmp_path, (
        "# Introduction\n\nSurvival improved [1]. A stray key [@x2019] stays, and [@y2020].\n\n"
        "# References\n\n1. Reck M, Rodriguez-Abreu D. Pembrolizumab versus chemotherapy. "
        "N Engl J Med. 2016;375:1823-1833.\n"))
    assert len(result["references"]) == 1
    assert citeproc.META_KEY not in result["_debug"]["extract"]


@pytest.mark.parametrize("text", [
    "Trials agree [@a; @b1999].",
    "As shown [see @reck2016, p. 3] and again [-@gandhi2018].",
    "Keys of another shape [@knuth:ttb] and [@doe99; @{https://example.org/x2}].",
    "Footnoted.[^1]\n\n[^1]: See [@a2001] and [@b2002].",
    "Wrapped [see\n@peters2017,\npp. 33-35; also @soria2018, ch. 1].",
    "One only [@smith2020].\n\n# References\n",
    "One only [@smith2020].\n\n## Bibliography\n\n::: {#refs}\n:::\n",
    "One only [@smith2020].\n\nReferences\n==========\n",
    "---\nbibliography: refs.bib\n---\n\nOne only [@smith].",
    "---\ntitle: T\nbibliography: [a.bib, b.bib]\n...\n\n@smith2020 showed it.",
    "@smith2020 showed it.\n\n**References**\n\n# References\n",
    "Inline note^[see [@a2001]] and another^[[@b2002]].",
])
def test_pandoc_forms_are_recognised(text):
    assert citeproc.citation_keys(text)


@pytest.mark.parametrize("text", [
    "Write to john.doe2020@example.org or [jane@uni2019.edu; bob@x.it].",
    "Thanks @octocat and @torvalds for the help. See @pycon2024 and @pycon2025.",
    "Thanks [@octocat](https://github.com/octocat) and [@a2020](https://x.org).",
    "One stray [@x2020] and nothing else.",
    "The same stray [@x2020], twice [@x2020].",
    "```\n[@a2001] [@b2002]\n```\n\nText.",
    "Text `[@a2001]` and ``[@b2002]`` here.\n\n# References\n",
    "Text.\n\n    [@a2001]\n    [@b2002]\n\nMore.",
    "<!-- [@a2001] [@b2002] -->\n<pre>[@c2003]</pre>\n\n# References\n",
    "See [@fig:one] and [@tbl:two], @eq:three1999 and [@sec-four].\n\n# References\n",
    "Escaped \\@a2001 and [\\@b2002].\n\n# References\n",
    "Numbered [1] and [2].\n\n# References\n\n1. Smith J. A study. 2020.",
    "Reply to [@alice] and [@bob] today.",
    "---\nauthor: A\nemail: '@a2001'\nbibliography: r.bib\n---\n\nNo citations here.",
    "Profile at https://medium.com/@user2020 and <https://x.org/@b2021>.\n\n# References\n",
    "Install [@types/node] to build.",
])
def test_other_at_signs_are_left_alone(text):
    assert citeproc.citation_keys(text) is None
