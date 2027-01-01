# tests/verify/claim_evidence/evidence/test_retrieval.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import importlib.util
import random
from types import SimpleNamespace

import pytest

from core.verify.claim_evidence.evidence import retrieval
from core.verify.source_spans import build_catalog


SOURCE = "Alpha beta.\n\nNeedle result.\n\nGamma delta.\n\nNeedle appendix."


def test_select_bm25_ranges_merges_neighbours_packs_budget_and_records_config(
    monkeypatch,
):
    catalog = build_catalog(SOURCE)
    scores = tuple(
        2.0 if "Needle" in span.text else 0.1 if span.text.strip() else 0.0
        for span in catalog.spans
    )
    monkeypatch.setattr(retrieval, "_score_bm25", lambda documents, query: scores)

    result = retrieval.select_bm25_ranges(catalog, "Needle", budget=len(SOURCE))

    assert result.algorithm == "bm25s-0.3.17-callimachus-v4"
    assert result.raw_ranges == ((0, len(SOURCE)),)
    assert result.config == (
        ("library", "bm25s-0.3.17"),
        ("neighbor_window", 1),
        ("tokenizer", "unicode-word-casefold-v1"),
    )
    assert result.snapshot()["config"] == dict(result.config)


def _score_only(catalog, needle):
    return lambda documents, query: tuple(
        1.0 if span.text.startswith(needle) else 0.0 for span in catalog.spans
    )


def test_neighbor_window_adds_neighbouring_sentences_not_whitespace(monkeypatch):
    source = (
        "Background text about cohorts. Drug X reduced mortality in the pilot "
        "cohort. However, this effect was not significant after adjustment. "
        "Other unrelated sentence here."
    )
    catalog = build_catalog(source)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_only(catalog, "Drug X"))

    one = retrieval.select_bm25_ranges(
        catalog, "Drug X reduced mortality", budget=len(source)
    )
    zero = retrieval.select_bm25_ranges(
        catalog, "Drug X reduced mortality", budget=len(source), neighbor_window=0
    )

    assert [source[a:b] for a, b in one.raw_ranges] == [
        "Background text about cohorts. Drug X reduced mortality in the pilot "
        "cohort. However, this effect was not significant after adjustment."
    ]
    assert [source[a:b] for a, b in zero.raw_ranges] == [
        "Drug X reduced mortality in the pilot cohort."
    ]


def test_neighbor_window_crosses_paragraph_and_nul_separators(monkeypatch):
    source = "First paragraph.\n\nSeed sentence here.\n\x00\nLast paragraph."
    catalog = build_catalog(source)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_only(catalog, "Seed"))

    result = retrieval.select_bm25_ranges(catalog, "seed", budget=len(source))

    assert result.raw_ranges == ((0, len(source)),)


def test_neighbor_window_falls_back_to_the_seed_when_neighbours_do_not_fit(
    monkeypatch,
):
    source = "A long preceding sentence. Seed. A long following sentence."
    catalog = build_catalog(source)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_only(catalog, "Seed"))

    result = retrieval.select_bm25_ranges(catalog, "seed", budget=len("Seed."))

    assert [source[a:b] for a, b in result.raw_ranges] == ["Seed."]


def test_neighbor_window_skips_token_free_separator_spans(monkeypatch):
    source = (
        "Drug X reduced mortality.\n\n***\n\n"
        "However, this effect was not significant."
    )
    catalog = build_catalog(source)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_only(catalog, "Drug X"))

    result = retrieval.select_bm25_ranges(catalog, "drug", budget=len(source))

    assert result.raw_ranges == ((0, len(source)),)


def test_scorer_that_scores_a_token_free_span_fails_closed(monkeypatch):
    source = "Alpha one. Beta two."
    catalog = build_catalog(source)
    monkeypatch.setattr(
        retrieval,
        "_score_bm25",
        lambda documents, query: tuple(
            5.0 if not span.text.strip() else 0.0 for span in catalog.spans
        ),
    )

    with pytest.raises(retrieval.Bm25RetrievalError, match="without tokens"):
        retrieval.select_bm25_ranges(catalog, "alpha", budget=len(source))


def test_select_bm25_ranges_is_deterministic_on_score_ties(monkeypatch):
    catalog = build_catalog(SOURCE)
    monkeypatch.setattr(
        retrieval,
        "_score_bm25",
        lambda documents, query: tuple(1.0 if document else 0.0 for document in documents),
    )

    result = retrieval.select_bm25_ranges(
        catalog, "needle", budget=13, neighbor_window=0
    )

    assert result.raw_ranges == ((0, 11),)


def test_select_bm25_ranges_admits_best_late_seed_before_earlier_weaker_span(monkeypatch):
    source = "Weak prior.\n\nBest final."
    catalog = build_catalog(source)
    monkeypatch.setattr(
        retrieval,
        "_score_bm25",
        lambda documents, query: tuple(
            2.0 if "Best" in span.text else 0.1 if "Weak" in span.text else 0.0
            for span in catalog.spans
        ),
    )

    result = retrieval.select_bm25_ranges(
        catalog,
        "needle",
        budget=len("Best final."),
        neighbor_window=0,
    )

    assert result.raw_ranges == ((len("Weak prior.\n\n"), len(source)),)


@pytest.mark.parametrize("query", ("", "  — …  "))
def test_select_bm25_ranges_fails_closed_for_noninformative_query(query):
    with pytest.raises(retrieval.Bm25RetrievalLimitError, match="informative"):
        retrieval.select_bm25_ranges(build_catalog(SOURCE), query, budget=20)


def test_select_bm25_ranges_fails_closed_without_positive_scores(monkeypatch):
    catalog = build_catalog(SOURCE)
    monkeypatch.setattr(
        retrieval, "_score_bm25", lambda documents, query: (0.0,) * len(documents)
    )

    with pytest.raises(retrieval.Bm25RetrievalLimitError, match="positive"):
        retrieval.select_bm25_ranges(catalog, "needle", budget=20)


def test_a_source_sharing_no_word_with_the_claim_is_read_from_its_opening(monkeypatch):
    source = "Cohorte piccola. Gli eventi furono pochi."
    catalog = build_catalog(source)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(catalog, "needle", budget=100)

    assert [source[a:b].strip() for a, b in result.raw_ranges] == [
        "Cohorte piccola.", "Gli eventi furono pochi."]
    # Recorded as what it is, never as a search match.
    assert dict(result.config)["selection"] == "opening_no_word_in_common"


def test_the_opening_stays_within_the_budget(monkeypatch):
    source = "Cohorte piccola. Gli eventi furono pochi."
    catalog = build_catalog(source)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(catalog, "needle", budget=20)

    assert [source[a:b].strip() for a, b in result.raw_ranges] == ["Cohorte piccola."]


@pytest.mark.parametrize("budget,read", [
    (30, "Una frase iniziale molto lunga"), (28, "Una frase iniziale molto"), (2, "Un"),
])
def test_a_first_sentence_longer_than_the_budget_is_read_as_far_as_it_fits(
    monkeypatch, budget, read,
):
    source = "Una frase iniziale molto lunga che non entra nel contesto. Fine."
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(build_catalog(source), "needle", budget=budget)

    assert [source[a:b] for a, b in result.raw_ranges] == [read]
    assert dict(result.config)["selection"] == "opening_no_word_in_common"


def test_a_long_first_sentence_opening_without_words_is_read_from_its_first_word(monkeypatch):
    source = "\U0001F600" * 40 + " word."
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(build_catalog(source), "needle", budget=5)

    assert [source[a:b] for a, b in result.raw_ranges] == ["word."]


def test_a_reference_list_sharing_no_word_is_read_from_its_opening(monkeypatch):
    source = ("References\n\n1. Smith J, Jones K. Inhaled corticosteroids in childhood wheeze. "
              "Lancet. 2010;375:100-110.\n2. Rossi M, Bianchi L. Needle exchange programmes "
              "and hepatitis. BMJ. 2012;344:e100.\n3. Verdi P, Neri G. Statin therapy after stroke. "
              "JAMA. 2017;318:5-9.\n")
    catalog = build_catalog(source)
    assert any(catalog.is_reference_entry(span) for span in catalog.spans)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(catalog, "mortality", budget=200)

    assert result.raw_ranges
    assert dict(result.config)["selection"] == "opening_no_word_in_common"


_TOO_LONG = "Cohorte piccola. The needle group had far fewer events than expected."


@pytest.mark.parametrize("budget,read", [(20, "The needle group had"), (6, "needle")])
def test_a_match_that_does_not_fit_is_cut_without_a_reference_list_too(monkeypatch, budget, read):
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(
        build_catalog(_TOO_LONG), "needle", budget=budget, neighbor_window=0
    )

    assert [_TOO_LONG[a:b] for a, b in result.raw_ranges] == [read]
    assert dict(result.config)["selection"] == "best_match_cut"


def test_a_budget_shorter_than_the_matched_word_fails_closed(monkeypatch):
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    with pytest.raises(retrieval.Bm25RetrievalLimitError, match="shorter than any word"):
        retrieval.select_bm25_ranges(
            build_catalog(_TOO_LONG), "needle", budget=5, neighbor_window=0
        )


def test_require_bm25s_rejects_absent_dependency(monkeypatch):
    def missing(name):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(retrieval.importlib, "import_module", missing)

    with pytest.raises(retrieval.Bm25DependencyUnavailable, match="requirements-rag.txt"):
        retrieval.require_bm25s()


def test_require_bm25s_rejects_wrong_dependency_version(monkeypatch):
    monkeypatch.setattr(retrieval.importlib, "import_module", lambda name: SimpleNamespace())
    monkeypatch.setattr(retrieval.importlib.metadata, "version", lambda name: "0.3.9")

    with pytest.raises(retrieval.Bm25DependencyUnavailable, match="0.3.17"):
        retrieval.require_bm25s()


def test_bm25_import_smoke():
    if importlib.util.find_spec("bm25s") is None:
        pytest.skip("bm25s is not installed in this environment")
    assert retrieval.require_bm25s().__name__ == "bm25s"
    result = retrieval._score_bm25((("needle",), ("other",)), ("needle",))
    assert len(result) == 2


_LISTED = (
    "Our cohort was small.\n\nReferences\n"
    "1. Smith J, Doe K. Needle therapy lowers mortality in adults. Lancet. 2019;393:1-9.\n"
    "2. Rossi M. Needle therapy and stroke in adults. BMJ. 2018;12:45-51.\n"
    "3. Verdi P. Needle therapy and bleeding in adults. JAMA. 2017;318:5-9.\n\n"
    "Appendix\n\nThe {word} group had fewer events."
)


def _score_matches(documents, query):
    return tuple(float(len(set(query) & set(document))) for document in documents)


def test_reference_entries_are_neither_seeds_nor_neighbours(monkeypatch):
    source = _LISTED.format(word="needle")
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(
        build_catalog(source), "needle group", budget=len(source), neighbor_window=2
    )

    assert [source[a:b].strip() for a, b in result.raw_ranges] == [
        "Our cohort was small.",
        "Appendix\n\nThe needle group had fewer events.",
    ]


def test_query_found_only_in_the_reference_list_selects_the_opening(monkeypatch):
    source = _LISTED.format(word="control")
    catalog = build_catalog(source)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(
        catalog, "needle", budget=len(source), neighbor_window=0
    )

    # The title of another work never stands in for what the source says.
    assert [span.text.strip() for span in catalog.visible_spans(result.raw_ranges)][0] == (
        "Our cohort was small."
    )
    assert dict(result.config)["selection"] == "opening_no_word_in_common"
    assert "Needle" not in "".join(source[a:b] for a, b in result.raw_ranges)


def _long_source(words):
    return " ".join(f"Sentence {at} reports the {word} outcome." for at, word in enumerate(words))


def _joined(source, ranges):
    return "\n\n".join(source[a:b] for a, b in ranges)


def test_the_selection_goes_on_past_the_six_best_sentences(monkeypatch):
    source = _long_source(["needle" if at % 10 == 0 else "control" for at in range(200)])
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(build_catalog(source), "needle", budget=len(source))

    assert _joined(source, result.raw_ranges).count("needle") == 20


@pytest.mark.parametrize("query", ("needle", "absent"))
@pytest.mark.parametrize("budget", (1000, 3000))
def test_a_long_source_fills_the_budget_and_never_exceeds_it(monkeypatch, budget, query):
    source = _long_source(["needle"] * 500)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(build_catalog(source), query, budget=budget)

    longest = len("Sentence 499 reports the needle outcome.") + 2
    assert budget - longest < len(_joined(source, result.raw_ranges)) <= budget


def test_the_best_sentence_is_kept_when_weaker_ones_fill_the_budget(monkeypatch):
    source = _long_source(["needle"] * 300 + ["needle therapy"] + ["needle"] * 300)
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(build_catalog(source), "needle therapy", budget=900)

    assert "Sentence 300 reports the needle therapy outcome." in _joined(source, result.raw_ranges)


def test_the_length_kept_while_selecting_is_the_length_of_the_joined_ranges():
    spans = build_catalog(_long_source(["needle"] * 40)).spans
    draw = random.Random(7)
    for _ in range(50):
        chosen, length = set(), retrieval._EMPTY_LENGTH
        for _ in range(12):
            first = draw.randrange(len(spans))
            block = set(range(first, min(len(spans), first + draw.randint(1, 6))))
            length = retrieval._grown_length(spans, chosen, length, block)
            chosen |= block
            ranges = retrieval._merge_neighbor_ranges(spans, chosen)
            assert length == sum(b - a for a, b in ranges) + 2 * (len(ranges) - 1)


def test_a_match_too_long_for_the_budget_is_read_around_its_words_not_the_opening(monkeypatch):
    filler = " ".join(["cohort"] * 40)
    source = (
        _LISTED.format(word="control")
        + f"\n\nThen {filler} until the needle therapy lowered mortality {filler}."
    )
    monkeypatch.setattr(retrieval, "_score_bm25", _score_matches)

    result = retrieval.select_bm25_ranges(
        build_catalog(source), "needle mortality", budget=80, neighbor_window=0
    )

    [(start, end)] = result.raw_ranges
    assert "needle therapy lowered mortality" in source[start:end]
    assert end - start <= 80
    # Verbatim words of the source, cut between words.
    assert source[start - 1].isspace() and source[end].isspace()
    assert dict(result.config)["selection"] == "best_match_cut"
