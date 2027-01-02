# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Hyphenated initials in Vancouver bylines, and LNCS preprints and "et al." chapters."""

import pytest

from core.parse import reference_readers
from core.parse.reference_builder import _make_reference

TITLE = "Osimertinib in untreated advanced lung cancer"


def _read(entry):
    parsed = reference_readers.parse_entry(entry)
    assert reference_readers.validate_parse(parsed, entry)
    fields = parsed["fields"]
    names = fields.get("authors") or fields.get("leading_authors") or {}
    return names.get("value"), _make_reference(1, entry)["title"]


@pytest.mark.parametrize("names", [
    ["Ohe Y", "Soria J-C", "Vansteenkiste J"],
    ["Soria J-C", "Ohe Y", "Vansteenkiste J"],
    ["Soria J-C"],
    ["Ahn M-J", "Wu Y-L"],
])
@pytest.mark.parametrize("shape", [
    "{a}. {t}. N Engl J Med. 2018;378(2):113-125.",
    "{a}. {t}. N Engl J Med 2018;378:113-25.",
    "{a}. {t}. N Engl J Med. 2018 Jan 11;378(2):113-125.",
    "{a} (2018) {t}. N Engl J Med 378(2):113-125",
    "{a}. {t}. New York: Springer; 2018.",
    "{a}. {t}. N Engl J Med. 2018.",
])
def test_hyphenated_initial_is_part_of_the_byline(names, shape):
    assert _read(shape.format(a=", ".join(names), t=TITLE)) == (names, TITLE)


@pytest.mark.parametrize("names", [
    ["Soria J.-C.", "Ohe Y.", "Vansteenkiste J."],
    ["Ohe Y.", "Soria J.-C."],
])
def test_dotted_hyphenated_initial(names):
    entry = f"{', '.join(names)} {TITLE}. N Engl J Med. 2018;378(2):113-125."
    assert _read(entry) == (names, TITLE)


@pytest.mark.parametrize("entry, names, title", [
    ("Kingma, D.P., Ba, J.: Adam: a method for stochastic optimization. "
     "arXiv preprint arXiv:1412.6980 (2014)",
     ["Kingma, D.P.", "Ba, J."], "Adam: a method for stochastic optimization"),
    ("Devlin, J., Chang, M.W., Lee, K.: BERT: pre-training of transformers. "
     "arXiv preprint arXiv:1810.04805v2 (2018). https://arxiv.org/abs/1810.04805",
     ["Devlin, J.", "Chang, M.W.", "Lee, K."], "BERT: pre-training of transformers"),
    ("Brown, T.B., et al.: Language models are few-shot learners. "
     "arXiv preprint arXiv:2005.14165 (2020)",
     ["Brown, T.B."], "Language models are few-shot learners"),
    ("van den Oord, A., Li, Y.: Representation learning with contrastive coding. "
     "CoRR abs/1807.03748 (2018)",
     ["van den Oord, A.", "Li, Y."], "Representation learning with contrastive coding"),
    ("Vaswani, A., et al.: Attention is all you need. In: Advances in Neural "
     "Information Processing Systems, vol. 30 (2017)",
     ["Vaswani, A."], "Attention is all you need"),
])
def test_lncs_preprint_and_truncated_chapter(entry, names, title):
    assert _read(entry) == (names, title)


def test_preprint_after_a_journal_is_not_claimed():
    entry = ("Smith, J.: A study of things. Journal of Things 3, 1-9. "
             "arXiv preprint arXiv:1412.6980 (2014)")
    assert reference_readers.parse_entry(entry)["reader"] != "lncs-chapter"


@pytest.mark.parametrize("names", ["F. Bach and J-P. Vert", "M. Cuturi, J-P. Vert, and T. Matsui"])
def test_given_first_hyphenated_initial_does_not_close_the_byline(names):
    entry = f"{names}. Kernel methods in genomics. Journal of Machine Learning Research, 11:1-5, 2010."
    assert _make_reference(1, entry)["title"] == "Kernel methods in genomics"
