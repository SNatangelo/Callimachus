# tests/test_title_signs.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The same sign written in two ways does not make two titles; a different sign does."""

import time

import pytest

from core.resolve.biblio_context import _title_status
from core.resolve.matching.titles import _title_match_score

TRIAL = "Efficacy of {} in advanced disease: a randomised controlled trial in adults"
ENERGY = "Measurement of the inclusive jet cross section in proton collisions at {} TeV with the ATLAS detector"
DECAY = "Search for the decay {} in the combined analysis of data"


def _mathml(body):
    return f'<mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML">{body}</mml:math>'


ROOT_S = _mathml("<mml:msqrt><mml:mi>s</mml:mi></mml:msqrt><mml:mo>=</mml:mo><mml:mn>13</mml:mn>")
ROOT_SNN = _mathml("<mml:msqrt><mml:msub><mml:mi>s</mml:mi><mml:mi>NN</mml:mi></mml:msub></mml:msqrt>"
                   "<mml:mo>=</mml:mo><mml:mn>13</mml:mn>")
TWO_PHOTONS = _mathml(
    "<mml:semantics><mml:mrow><mml:mi>H</mml:mi><mml:mo>→</mml:mo><mml:mi>γ</mml:mi><mml:mi>γ</mml:mi></mml:mrow>"
    '<mml:annotation encoding="application/x-tex">H\\to\\gamma\\gamma</mml:annotation></mml:semantics>')
TWO_MUONS = _mathml(
    "<mml:msubsup><mml:mi>B</mml:mi><mml:mi>s</mml:mi><mml:mn>0</mml:mn></mml:msubsup><mml:mo>→</mml:mo>"
    "<mml:msup><mml:mi>μ</mml:mi><mml:mo>+</mml:mo></mml:msup><mml:msup><mml:mi>μ</mml:mi><mml:mo>−</mml:mo></mml:msup>")

SAME = [
    (ENERGY, "√s = 13", ROOT_S), (ENERGY, r"$\sqrt{s}=13$", ROOT_S), (ENERGY, "sqrt(s) = 13", "√s = 13"),
    (ENERGY, r"$$ \sqrt{s}=13 $$", "√s=13"), (ENERGY, "s = 13", "√s = 13"), (ENERGY, "√sNN = 13", ROOT_SNN),
    (ENERGY, r"$\sqrt{s_{\rm NN}} = 13$", "√s NN = 13"),
    (DECAY, "H → γγ", TWO_PHOTONS), (DECAY, r"$H\to\gamma\gamma$", TWO_PHOTONS), (DECAY, "H -> gamma gamma", "H → γγ"),
    (DECAY, r"$B^0_s\to\mu^+\mu^-$", TWO_MUONS), (DECAY, "B0s → μ+μ−", TWO_MUONS),
    (TRIAL, "a 2 x 2 design", "a 2 × 2 design"), (TRIAL, "a 2x2 design", "a 2 × 2 design"),
    (TRIAL, "gene x environment", "gene × environment"),
    (TRIAL, "nivolumab plus ipilimumab", "nivolumab + ipilimumab"),
    (TRIAL, "HER2-positive tumour drugs", "HER2+ tumour drugs"), (TRIAL, "HER2 positive drugs", "HER2+ drugs"),
    (TRIAL, "HER2-negative tumour drugs", "HER2− tumour drugs"), (TRIAL, "CD4⁺ T cells", "CD4+ T cells"),
    (TRIAL, "treatment at age >=65", "treatment at age ≥65"), (TRIAL, "chemo +/- bevacizumab", "chemo ± bevacizumab"),
    (TRIAL, "Keytruda", "Keytruda®"), (TRIAL, "Keytruda(TM)", "Keytruda™"), (TRIAL, "storage at 4 ºC", "storage at 4 °C"),
]
DIFFERENT = [
    (ENERGY, "√s = 13", "√s = 8"), (ENERGY, "sqrt(s) = 7", ROOT_S), (TRIAL, "the √n estimator", "the n estimator"),
    (DECAY, "H → γγ", "H → ττ"), (DECAY, "B0s → μ+μ−", "B0s → e+e−"), (DECAY, "x → y", "y → x"),
    (DECAY, "B0s → μ+μ−", "B0 → μ+μ−"), (DECAY, r"$B^0_s\to\mu^+\mu^-$", r"$B^0\to\mu^+\mu^-$"),
    (TRIAL, "HER2+ drugs", "HER2-negative drugs"), (TRIAL, "HER2-positive drugs", "HER2− drugs"),
    (TRIAL, "CD4+ T cells", "CD8+ T cells"), (TRIAL, "CD4+ T cells", "CD4− T cells"),
    (TRIAL, "TNF-α plus X", "TNF-β + X"), (TRIAL, "COX-1 plus X", "COX-2 + X"),
    (TRIAL, "age >65 plus X", "age <65 + X"), (TRIAL, "age ≥65", "age ≤65"),
    (TRIAL, "a 2 x 2 design", "a 2 × 3 design"), (TRIAL, "nivolumab plus ipilimumab", "nivolumab − ipilimumab"),
    (TRIAL, "nivolumab + ipilimumab", "nivolumab versus ipilimumab"),
]


@pytest.mark.parametrize("title, cited, registered", SAME)
def test_the_same_sign_in_another_spelling_is_not_another_work(title, cited, registered):
    cited, registered = title.format(cited), title.format(registered)
    assert min(_title_match_score(cited, registered), _title_match_score(registered, cited)) > 0.8
    status = _title_status(cited, registered, bound_doi=True, discrepancy=None)
    assert status in {("unverified", "title_comparison_inconclusive"), ("match", "title_match")}


@pytest.mark.parametrize("title, cited, registered", DIFFERENT)
def test_a_different_sign_is_still_another_title(title, cited, registered):
    cited, registered = title.format(cited), title.format(registered)
    assert _title_match_score(cited, registered) == _title_match_score(registered, cited) == 0.0
    assert _title_status(cited, registered, bound_doi=True, discrepancy=None) == (
        "identity_conflict", "bound_doi_title_conflict")


def test_a_short_title_needs_the_same_sign():
    assert _title_match_score("HER2-positive cancer", "HER2+ cancer") == 1.0
    assert _title_match_score("HER2-positive cancer", "HER2− cancer") == 0.0


def test_a_run_of_spaces_after_two_dollars_is_read_at_once():
    started = time.perf_counter()
    _title_match_score("$$" + " " * 4000 + "x plus y", "x + y")
    assert time.perf_counter() - started < 2


def test_a_sign_encoded_twice_stays_unread():
    assert _title_match_score("Charged Fe2+ binding in experiments", "Charged Fe2&amp;#x2b; binding in experiments") == 0.0
