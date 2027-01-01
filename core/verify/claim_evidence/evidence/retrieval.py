# core/verify/claim_evidence/evidence/retrieval.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic BM25 selection of raw source-span ranges.

This module ranks only the immutable spans supplied by ``SourceSpanCatalog``.
It never rewrites text: returned ranges are half-open offsets in that catalog's
source and are suitable for ``build_effective_context(..., mode="extractive_rag")``.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
import importlib
import importlib.metadata
import re
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.verify.source_spans import SourceSpan, SourceSpanCatalog


# v3: sentences are no longer cut at abbreviations and the source's own
# reference entries are not indexed, so its ranges differ from v2.
# v4: the selection fills the budget instead of stopping at the six best
# sentences, and so does the opening.
ALGORITHM_ID = "bm25s-0.3.17-callimachus-v4"
_TOKENIZER_ID = "unicode-word-casefold-v1"
_LIBRARY_ID = "bm25s-0.3.17"
_BM25S_VERSION = "0.3.17"
_TOKEN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)


class Bm25RetrievalError(ValueError):
    """Base class for deterministic extractive retrieval failures."""


class Bm25DependencyUnavailable(Bm25RetrievalError):
    """The pinned BM25 dependency is not importable."""


class Bm25RetrievalLimitError(Bm25RetrievalError):
    """No audit-safe, budget-fitting extractive context can be selected."""


class _NoWordInCommon(Bm25RetrievalLimitError):
    """No searched span holds a word of the query."""


class _NothingFits(Bm25RetrievalLimitError):
    """No matching span fits in the budget."""

    def __init__(self, message: str, best: int) -> None:
        super().__init__(message)
        self.best = best


@dataclass(frozen=True, slots=True)
class Bm25RetrievalResult:
    """Immutable selection plus the frozen, JSON-safe retrieval parameters."""

    raw_ranges: tuple[tuple[int, int], ...]
    algorithm: str
    config: tuple[tuple[str, str | int], ...]

    def snapshot(self) -> dict[str, object]:
        return {
            "raw_ranges": list(self.raw_ranges),
            "algorithm": self.algorithm,
            "config": dict(self.config),
        }


def require_bm25s() -> ModuleType:
    """Import the exact optional BM25 implementation required for this algorithm."""
    try:
        module = importlib.import_module("bm25s")
        version = importlib.metadata.version("bm25s")
    except (ImportError, importlib.metadata.PackageNotFoundError) as exc:
        raise Bm25DependencyUnavailable(
            "bm25s==0.3.17 is required; install it with pip install -r requirements-rag.txt"
        ) from exc
    if version != _BM25S_VERSION:
        raise Bm25DependencyUnavailable(
            "bm25s==0.3.17 is required; install it with pip install -r requirements-rag.txt"
        )
    return module


def _tokenize(text: str) -> tuple[str, ...]:
    """Tokenize with code-owned Unicode word semantics, independent of bm25s."""
    if not isinstance(text, str):
        return ()
    return tuple(match.group(0).casefold() for match in _TOKEN_RE.finditer(text))


def _score_bm25(
    documents: tuple[tuple[str, ...], ...], query_tokens: tuple[str, ...]
) -> tuple[float, ...]:
    """Score one tokenized query against tokenized documents via pinned bm25s."""
    bm25s = require_bm25s()

    retriever = bm25s.BM25()
    retriever.index([list(document) for document in documents], show_progress=False)
    indices, scores = retriever.retrieve(
        [list(query_tokens)], k=len(documents), show_progress=False
    )
    ranked_indices = indices[0]
    ranked_scores = scores[0]
    result = [0.0] * len(documents)
    for index, score in zip(ranked_indices, ranked_scores):
        result[int(index)] = float(score)
    return tuple(result)


def _positive_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise Bm25RetrievalLimitError(f"{name} must be a positive integer")
    return value


def _nonnegative_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise Bm25RetrievalLimitError(f"{name} must be a non-negative integer")
    return value


def _merge_neighbor_ranges(
    spans: tuple[object, ...], selected_indices: set[int]
) -> tuple[tuple[int, int], ...]:
    ranges: list[tuple[int, int]] = []
    for index in sorted(selected_indices):
        span = spans[index]
        raw_range = (span.raw_start, span.raw_end)
        if ranges and raw_range[0] == ranges[-1][1]:
            ranges[-1] = (ranges[-1][0], raw_range[1])
        else:
            ranges.append(raw_range)
    return tuple(ranges)


def _neighbor_block(
    content: list[int], position: dict[int, int], index: int, window: int
) -> set[int]:
    """Catalog indices from ``window`` content spans before ``index`` to as many after.

    ``content`` lists the catalog indices of spans with at least one token.
    The catalogue keeps inter-sentence whitespace, paragraph separators and
    NUL delimiters as spans of their own, so counting raw catalogue neighbours
    would add only separators. Counting content spans adds the neighbouring
    sentences, and the separators between them are kept so the block stays
    raw-contiguous.
    """
    at = position[index]
    first = content[max(0, at - window)]
    last = content[min(len(content) - 1, at + window)]
    return set(range(first, last + 1))


# The length of an empty selection, for ``_grown_length``: the first range has
# no blank line before it.
_EMPTY_LENGTH = -2


def _grown_length(
    spans: tuple[SourceSpan, ...], chosen: set[int], length: int, block: set[int]
) -> int:
    """Joined length of ``chosen | block``, where ``length`` is that of ``chosen``.

    Ranges are joined by a blank line (two characters).  Catalogue spans are
    contiguous, so a new span starts a range of its own unless it touches a
    chosen one.  Only the new spans are read: every sentence of a long source
    is a candidate, and measuring the whole selection each time would be slow.
    """
    added = block - chosen
    for index in added:
        touching = (index - 1 in chosen or index - 1 in added) + (index + 1 in chosen)
        length += spans[index].raw_end - spans[index].raw_start + 2 * (1 - touching)
    return length


def select_bm25_ranges(
    catalog: SourceSpanCatalog,
    query: str,
    *,
    budget: int,
    neighbor_window: int = 1,
) -> Bm25RetrievalResult:
    """Return budget-fitting, merged raw ranges selected from ``catalog``.

    Candidates are ranked by descending positive BM25 score, then raw source
    position.  Only content spans (spans with at least one token) can seed.
    Every seed, from the best down, adds ``neighbor_window`` neighbouring content
    spans on each side, with the separators between them; a seed whose
    neighbours do not fit in what is left of the budget is added alone, and one
    that does not fit either is passed over.  Contiguous selections are merged
    and returned in source order.  Entries of the source's
    own reference list are left out, because the title of another work is not
    something the source says; they are searched only in a source that holds
    nothing else.  A source sharing no word with the query is read from its
    opening, and the config records that it is not a search match.  When every
    match is too long, the best one is cut to the budget around the words of the
    query, and the config records the cut.  A budget smaller than each of those
    words, and any other failure to obtain a positive selection, is explicit.
    """
    budget = _positive_int(budget, "budget")
    neighbor_window = _nonnegative_int(neighbor_window, "neighbor_window")
    query_tokens = _tokenize(query)
    if not query_tokens:
        raise Bm25RetrievalLimitError("query has no informative Unicode tokens")

    spans = catalog.spans
    if not spans:
        raise Bm25RetrievalLimitError("source span catalog is empty")
    documents = tuple(_tokenize(span.text) for span in spans)
    references = frozenset(
        index for index, span in enumerate(spans) if catalog.is_reference_entry(span)
    )
    evidence = tuple(
        () if index in references else document
        for index, document in enumerate(documents)
    )
    # A source holding only its reference list is searched as it is.
    searched, left_out = (evidence, references) if any(evidence) else (documents, frozenset())
    selection: tuple[tuple[str, str], ...] = ()
    try:
        ranges = _select_ranges(
            spans, searched, query_tokens, budget, neighbor_window, left_out
        )
    except _NoWordInCommon:
        ranges = _opening_ranges(spans, searched, budget)
        if not ranges:
            raise
        selection = (("selection", "opening_no_word_in_common"),)
    except _NothingFits as exc:
        # The opening is not what matched, and may not speak of the claim at all.
        ranges = (_cut_range(spans[exc.best], set(query_tokens), budget),)
        selection = (("selection", "best_match_cut"),)
    return Bm25RetrievalResult(
        raw_ranges=ranges,
        algorithm=ALGORITHM_ID,
        config=(
            ("library", _LIBRARY_ID),
            ("neighbor_window", neighbor_window),
            *selection,
            ("tokenizer", _TOKENIZER_ID),
        ),
    )


def _opening_ranges(
    spans: tuple[SourceSpan, ...],
    documents: tuple[tuple[str, ...], ...],
    budget: int,
) -> tuple[tuple[int, int], ...]:
    """The first spans with a document, as many as fit in ``budget``.

    A first span longer than the budget is read from its first word to the last
    word boundary that fits (mid-word only if there is none): context and
    quotation checks accept a part of a span, and ending the run would lose
    every other pair.
    """
    chosen: set[int] = set()
    length = _EMPTY_LENGTH
    for index in (at for at, document in enumerate(documents) if document):
        length = _grown_length(spans, chosen, length, {index})
        if length > budget:
            if not chosen:
                word = _TOKEN_RE.search(spans[index].text).start()
                text = spans[index].text[word:]
                cut = len(text) if len(text) <= budget else max(
                    (m.start() for m in re.finditer(r"\s+", text[:budget + 1])),
                    default=budget)
                start = spans[index].raw_start + word
                return ((start, start + cut),)
            break
        chosen.add(index)
    return _merge_neighbor_ranges(spans, chosen)


def _cut_range(span: SourceSpan, words: set[str], budget: int) -> tuple[int, int]:
    """The ``budget`` characters of a too long span that hold most of the query.

    A word rare in the span counts for more than one found all through it.
    """
    text = span.text
    tokens = tuple(_TOKEN_RE.finditer(text))
    starts = [token.start() for token in tokens]
    hits = [token for token in tokens if token.group(0).casefold() in words]
    hit_starts = [hit.start() for hit in hits]
    count = Counter(hit.group(0).casefold() for hit in hits)

    def weight(start: int) -> float:
        inside = hits[bisect_left(hit_starts, start):bisect_left(hit_starts, start + budget)]
        found = {hit.group(0).casefold() for hit in inside if hit.end() <= start + budget}
        return sum(1 / count[word] for word in sorted(found))

    # Some words before the match, so that it is read in its sentence, but never
    # so many that the matched word itself falls outside the budget.
    start = max((
        starts[bisect_left(starts, hit.start() - min(budget // 4, budget - len(hit.group(0))))]
        for hit in hits if len(hit.group(0)) <= budget
    ), key=weight, default=None)
    if start is None:
        raise Bm25RetrievalLimitError("context budget is shorter than any word of the claim to read")
    cut = len(text) - start
    if cut > budget:
        cut = max(
            (m.start() for m in re.finditer(r"\s+", text[start:start + budget + 1])), default=budget)
        # Never end before the first matched word, as after "see (needle)".
        if start + cut < hits[bisect_left(hit_starts, start)].end():
            cut = budget
    return span.raw_start + start, span.raw_start + start + cut


def _select_ranges(
    spans: tuple[SourceSpan, ...],
    documents: tuple[tuple[str, ...], ...],
    query_tokens: tuple[str, ...],
    budget: int,
    neighbor_window: int,
    left_out: frozenset[int] = frozenset(),
) -> tuple[tuple[int, int], ...]:
    """Rank ``documents``, one for each span, and pack the best ranges."""
    scores = _score_bm25(documents, query_tokens)
    if len(scores) != len(spans):
        raise Bm25RetrievalError("BM25 scorer returned an invalid score count")
    content = [index for index, document in enumerate(documents) if document]
    position = {index: at for at, index in enumerate(content)}
    ranked = sorted(
        (
            (float(score), index)
            for index, score in enumerate(scores)
            if float(score) > 0.0
        ),
        key=lambda item: (-item[0], spans[item[1]].raw_start),
    )
    if not ranked:
        words = set(query_tokens)
        error = (_NoWordInCommon if all(map(words.isdisjoint, documents))
                 else Bm25RetrievalLimitError)
        raise error("BM25 retrieval produced no positive scores")
    if any(index not in position for _, index in ranked):
        raise Bm25RetrievalError("BM25 scorer scored a span without tokens")

    chosen: set[int] = set()
    length = _EMPTY_LENGTH
    for _, index in ranked:
        block = _neighbor_block(content, position, index, neighbor_window) - left_out
        for candidate in (block, {index}):
            grown = _grown_length(spans, chosen, length, candidate)
            if grown <= budget:
                chosen |= candidate
                length = grown
                break
    ranges = _merge_neighbor_ranges(spans, chosen)
    if not ranges:
        raise _NothingFits("BM25 retrieval cannot fit a selected range in budget", ranked[0][1])
    return ranges
