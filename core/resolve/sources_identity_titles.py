#!/usr/bin/env python3
# core/resolve/sources_identity_titles.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Expected-title derivation and title-window matching for source identity probes.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import re
import unicodedata

try:
    from .sources_identity_text import (
        _identity_comparison_phrase,
        _identity_comparison_tokens,
        _identity_distinctive_tokens,
        _tokens,
        probe_title_is_usable,
    )
except ImportError:  # direct execution fallback
    from resolve.sources_identity_text import (
        _identity_comparison_phrase,
        _identity_comparison_tokens,
        _identity_distinctive_tokens,
        _tokens,
        probe_title_is_usable,
    )


def _title_key(text: str | None) -> str:
    """Return a comparison-only key for visible title words."""
    return " ".join(_identity_comparison_tokens(text))


_CITATION_TITLE_TOKEN_RE = re.compile(
    r"[^\W_]+(?:[-\u2010-\u2015\u2212][^\W_]+)*", re.UNICODE
)
_INLINE_MARKUP_RE = re.compile(r"\\[A-Za-z]+\*?(?:\[[^\]]*\])?|<[^>]+>")


def _citation_title_token_key(token: str) -> str:
    """Return a closed comparison key for one citation title token."""
    normalized = unicodedata.normalize("NFKD", token).casefold()
    return "".join(
        char for char in normalized
        if char.isalnum() and unicodedata.category(char) != "Mn"
    )


def _citation_title_tokens(text: str, *, preserve_offsets: bool = False) -> list[tuple[str, int, int]]:
    """Tokenize a possible citation title without borrowing candidate wording.

    Inline markup is masked, rather than removed, when offsets are needed so a
    matching span can be returned verbatim from the citation's raw entry.
    """
    value = str(text or "")
    if preserve_offsets:
        value = _INLINE_MARKUP_RE.sub(lambda match: " " * len(match.group(0)), value)
    else:
        value = _INLINE_MARKUP_RE.sub(" ", value)
    return [
        (key, match.start(), match.end())
        for match in _CITATION_TITLE_TOKEN_RE.finditer(value)
        if (key := _citation_title_token_key(match.group(0)))
    ]


def _citation_owned_title_span(raw_entry: str | None, candidate_title: str | None) -> str | None:
    """Return an exact normalized candidate-title span printed by this citation.

    A candidate may locate words in the citation, but cannot supply words absent
    from it.  Matching is contiguous on lexical tokens, so it cannot match a
    substring inside a larger word.  Hyphen glyphs within a word are normalized
    away (``Second-harmonic`` and ``Secondharmonic``), while whitespace remains a
    word boundary.
    """
    candidate_tokens = [key for key, _, _ in _citation_title_tokens(candidate_title or "")]
    raw_tokens = _citation_title_tokens(raw_entry or "", preserve_offsets=True)
    if not candidate_tokens or len(candidate_tokens) > len(raw_tokens):
        return None
    for start in range(len(raw_tokens) - len(candidate_tokens) + 1):
        window = raw_tokens[start:start + len(candidate_tokens)]
        if [key for key, _, _ in window] == candidate_tokens:
            raw = str(raw_entry or "")
            return raw[window[0][1]:window[-1][2]]
    return None


def _has_spaced_hyphen_artifact(text: str | None) -> bool:
    return bool(re.search(r"(?<=\w)-\s+(?=\w)", str(text or "")))


def _strip_leading_parenthesized_page_range(text: str) -> str | None:
    """Return the citation title after a parser-displaced page range."""
    match = re.fullmatch(
        r"\s*\(\s*(\d{1,5})\s*[-–—]\s*(\d{1,5})\s*\)\s*(.+?)\s*",
        str(text or ""),
    )
    if not match:
        return None
    first_page, last_page = int(match.group(1)), int(match.group(2))
    title = match.group(3).strip()
    if first_page <= 0 or last_page < first_page or len(_tokens(title)) < 3:
        return None
    return title


def _expected_probe_title_info(
    ref: dict,
    resolve_result: dict | None = None,
    candidate_context: dict | None = None,
) -> tuple[str, str]:
    try:
        from . import matching as _matching
    except ImportError:  # direct execution fallback
        from resolve import matching as _matching

    def visible_probe_title(value: str | None) -> str:
        return _matching.titles._comparison_text_with_valid_inline_styles(value)[0]

    parsed = visible_probe_title(str((ref or {}).get("title") or "").strip())
    matched = visible_probe_title(
        str(((resolve_result or {}).get("matched_title")) or "").strip()
    )
    candidate = visible_probe_title(
        str(((candidate_context or {}).get("title")) or "").strip()
    )
    parsed_tokens = len(_identity_distinctive_tokens(parsed))
    matched_tokens = len(_identity_distinctive_tokens(matched))
    raw_entry_key = _title_key((ref or {}).get("raw_entry"))
    matched_key = _title_key(matched)
    parsed_key = _title_key(parsed)
    recovered = visible_probe_title(_matching.titles.quoted_title((ref or {}).get("raw_entry")))
    recovered_key = _title_key(recovered)
    repaired_page_range_title = (
        _strip_leading_parenthesized_page_range(parsed)
        if parsed and matched
        else None
    )
    if (
        recovered
        and probe_title_is_usable(recovered)
        and recovered_key
        and parsed_key
        and recovered_key in parsed_key
    ):
        return recovered, "citation_quoted"
    # A clean resolver title is citation-derived (not circular) when both the
    # complete title and the parser's retained venue fragment are printed in
    # the citation's raw entry.  Requiring that retained fragment avoids
    # borrowing a resolver title when parsing yielded no title at all.
    if (
        parsed_key
        and parsed_key in raw_entry_key
        and matched_tokens >= 3
        and matched_key
        and matched_key in raw_entry_key
        and repaired_page_range_title is None
    ):
        return matched, "citation_raw_entry"
    if candidate:
        parsed_key = _title_key(parsed)
        candidate_key = _title_key(candidate)
        # Candidate records may decorate the real title with a venue/badge prefix
        # (for example "NIPS - Grammar as a foreign language").  A substantial
        # parsed title fully contained in that decoration remains the cleaner
        # expected document title, just as it does for matched resolver titles.
        if (
            parsed_tokens >= 3
            and parsed_key
            and candidate_key
            and parsed_key != candidate_key
            and parsed_key in candidate_key
        ):
            return parsed, "citation"
        candidate_span = _citation_owned_title_span(
            (ref or {}).get("raw_entry"), candidate
        )
        if candidate_span:
            return visible_probe_title(candidate_span), "citation_raw_entry"
    if parsed and matched:
        parsed_key = _title_key(parsed)
        matched_key = _title_key(matched)
        repaired = repaired_page_range_title
        repaired_tokens = _identity_distinctive_tokens(repaired) if repaired else set()
        matched_token_set = _identity_distinctive_tokens(matched)
        # Some extracted reference lists displace a journal page range to the
        # beginning of an otherwise intact title.  Remove only that closed
        # syntactic shape, and only when the primary resolution independently
        # corroborates almost all of its distinctive title tokens.  The
        # resulting yardstick still comes from the citation, not the resolver.
        if (
            repaired
            and parsed_key != matched_key
            and len(matched_token_set) >= 3
            and len(repaired_tokens & matched_token_set)
            / max(len(matched_token_set), 1)
            >= 0.9
        ):
            return repaired, "citation"
        if (
            parsed_tokens >= 3
            and parsed_key
            and matched_key
            and parsed_key == matched_key
            and _has_spaced_hyphen_artifact(parsed)
        ):
            return matched, "primary_resolution"
        # Resolver titles can include venue/badge noise while still containing the
        # real paper title. Prefer the cleaner parsed title when it is already a
        # substantial title and fully contained in the resolver title.
        if parsed_tokens >= 3 and parsed_key and matched_key and parsed_key in matched_key:
            return parsed, "citation"
        # If the parsed title is too short or truncated, the resolver's validated
        # title may supply the missing specificity -- but only where the citation
        # itself agrees with it.  A truncated "Introduction to the conll-" is
        # contained in "Introduction to the CoNLL-2003 shared task", so the
        # citation has voted and the longer form is the same work said in full.
        # Where it does not agree, borrowing the title asks the document whether
        # it is the work the resolver went looking for, which it will be whenever
        # the resolver was wrong -- see the comment on the removed fallback below.
        if (
            parsed_tokens < 3
            and matched_tokens >= 3
            and parsed_key
            and matched_key
            and parsed_key in matched_key
        ):
            return matched, "primary_resolution"
    if parsed and parsed_tokens >= 3:
        return parsed, "citation"
    # The parsed title is unusable, but the entry itself may print its title
    # verbatim in quotes -- 97 of the 119 corpus references left without one had it
    # printed in full, right there in their own text.  Recovering it here is not the
    # substitution removed below: it is the citation's own words, so the citation
    # still votes, and the document is held against what the manuscript actually
    # cited rather than against what we went looking for.
    if recovered and probe_title_is_usable(recovered):
        return recovered, "citation_quoted"
    # No fallback to the resolver's own title when the citation supplies none.
    # That check confirmed a document by comparing it against the very record the
    # resolver had chosen: circular, and it answered "yes" precisely when the
    # resolver had picked the wrong work.  Returning the (unusable) parsed title
    # sends the probe down its inconclusive path instead, which is the honest
    # answer -- an identity that could not be established, not one established by
    # our own guess.  The cost is real and accepted: a citation whose title we
    # failed to parse is no longer confirmable this way.
    return parsed, "citation"


def _expected_probe_title(
    ref: dict,
    resolve_result: dict | None = None,
    candidate_context: dict | None = None,
) -> str:
    """Return only the selected expected title."""
    return _expected_probe_title_info(ref, resolve_result, candidate_context)[0]


_OBSERVED_RESOLVED_TITLE_VARIANT_WORDS = frozenset({"a", "by", "in"})


def _resolved_title_is_citation_function_word_variant(
    citation_title: str, resolved_title: str
) -> bool:
    """Allow only the observed non-substantive citation/resolver title variants."""
    citation_words = _identity_comparison_tokens(citation_title)
    resolved_words = _identity_comparison_tokens(resolved_title)
    if len(citation_words) < 3 or len(resolved_words) < 3:
        return False
    if citation_words == resolved_words:
        return False
    citation_substantive = [
        word for word in citation_words if word not in _OBSERVED_RESOLVED_TITLE_VARIANT_WORDS
    ]
    resolved_substantive = [
        word for word in resolved_words if word not in _OBSERVED_RESOLVED_TITLE_VARIANT_WORDS
    ]
    return citation_substantive == resolved_substantive


def _ordered_title_window(words: list[str], text: str) -> tuple[int, int | None]:
    """Greedy ordered token match within *text*.

    Returns (matched_count, span_token_count). span_token_count is the size of the
    smallest greedy window that covered the ordered match; None when not all expected
    words were matched in order.
    """
    if not words:
        return 0, None
    got = _identity_comparison_tokens(text)
    def equivalent(expected: str, observed: str) -> bool:
        if expected == observed:
            return True
        if min(len(expected), len(observed)) < 4:
            return False
        return bool(
            expected in {observed + "s", observed + "es"}
            or observed in {expected + "s", expected + "es"}
        )

    got_pos = 0
    expected_pos = 0
    matched = 0
    first_pos = last_pos = None
    while expected_pos < len(words):
        expected = words[expected_pos]
        while got_pos < len(got):
            end_pos = got_pos
            token_matches = equivalent(expected, got[got_pos])
            expected_words_matched = 1
            if (
                not token_matches
                and got_pos + 1 < len(got)
                and expected == got[got_pos] + got[got_pos + 1]
            ):
                token_matches = True
                end_pos = got_pos + 1
            elif (
                not token_matches
                and expected_pos + 1 < len(words)
                and expected + words[expected_pos + 1] == got[got_pos]
            ):
                token_matches = True
                expected_words_matched = 2
            if token_matches:
                if first_pos is None:
                    first_pos = got_pos
                last_pos = end_pos
                matched += expected_words_matched
                expected_pos += expected_words_matched
                got_pos = end_pos + 1
                break
            got_pos += 1
        else:
            break
    if matched != len(words) or first_pos is None or last_pos is None:
        return matched, None
    return matched, last_pos - first_pos + 1


def _first_author_surname(ref: dict) -> str | None:
    surname = str(ref.get("ay_surname") or "").strip().lower()
    if surname:
        return surname
    surname = str(ref.get("first_author") or "").strip().lower()
    if surname:
        return surname
    raw_entry = ref.get("raw_entry") or ""
    if not raw_entry:
        return None
    clean = re.sub(r"[{}]", "", raw_entry)
    clean = re.sub(r"\\[a-zA-Z]+\s*\{\}", "", clean)
    clean = re.sub(r"\\[a-zA-Z]+", "", clean)
    title = str(ref.get("title") or "").strip()
    if title:
        title_pattern = re.escape(title)
        title_pattern = re.sub(r"\\\s+", r"\\s+", title_pattern)
        m_title = re.search(title_pattern, clean, flags=re.IGNORECASE)
        if m_title and m_title.start() > 0:
            clean = clean[:m_title.start()].strip(" .")
    m = re.match(r"\s*([A-Z][^\W\d_][\w'’.-]+)\s+[A-Z]{2,4}\b", clean)
    if m:
        return m.group(1).lower()
    m = re.match(r"\s*([A-Z][^\W\d_][\w'’.-]+),\s*[A-Z]", clean)
    if m:
        return m.group(1).lower()
    m = re.match(r"\s*[A-Z][^\W\d_][\w'’.-]+(?:\s+[A-Z]\.)+\s+([A-Z][^\W\d_][\w'’.-]+)", clean)
    if m:
        return m.group(1).lower()
    # Vancouver prints one bare initial after the surname ("LeCun Y,",
    # "Gandhi L, ..., et al."). Without this the surname is unknown and the
    # short-title front-matter guard that depends on it is skipped.
    m = re.match(r"\s*([A-Z][^\W\d_][\w'’-]+)\s+[A-Z](?:\s*,|\s+et\s+al\b)", clean)
    if m:
        return m.group(1).lower()
    first_author = re.split(r"\s+(?:and|&)\s+|,|;", clean, maxsplit=1)[0].strip()
    tokens = re.findall(r"[A-Z][^\W\d_][\w'’.-]*", first_author)
    if len(tokens) >= 2:
        if re.fullmatch(r"[A-Z]{2,4}", tokens[1]):
            return tokens[0].lower()
        return tokens[-1].lower()
    return None


def _title_is_isolated_in_head(expected_title: str, head_text: str) -> bool:
    title_phrase = _identity_comparison_phrase(expected_title)
    if not title_phrase:
        return False
    for raw_line in (head_text or "").splitlines()[:80]:
        if _identity_comparison_phrase(raw_line) == title_phrase:
            return True
    return False


# A lead-in introducing another work (a reply, a comment, a correction notice):
# the title it quotes is that other work's, not the document's own. Only
# lead-ins that name a relation to one work; "see also" or "related article"
# links sit beside a document's own title. ``\s+`` also spans a line break.
_QUOTED_WORK_LEAD_IN_RE = re.compile(
    r"\b(?:comment(?:ing|ary)?\s+on|commentary\s*:|"
    r"(?:author\s+)?correction\s*(?:to\b|:)|"
    r"(?:erratum|corrigendum|retraction(?:\s+notice)?)\s*(?:to\b|for\b|of\b|:))"
    # A reply heads its own line ("immune response to ..." is prose, not a lead-in),
    # after at most a numbering, an opening quote, a label ending in a colon
    # ("Letter to the Editor:") and the replying authors ("The authors' reply to").
    r"|^(?:[^\S\n]|\ufeff)*(?:\d+[.)][^\S\n]*)?[\"'\u201c\u2018\u00ab]*"
    r"(?:[^\n:]{1,60}:[^\S\n]*)?(?:the\s+)?(?:authors?['\u2019]?s?\s+)?"
    r"(?:(?:a|an|in)\s+)?(?:response|reply)\s+to\b"
    r"|^[ \t]*re[ \t]*:",
    re.IGNORECASE | re.MULTILINE,
)
_BLANK_LINES_RE = re.compile(r"(?:\n[ \t\r]*)+")


def _line_end(text: str, start: int) -> int:
    end = text.find("\n", start)
    return len(text) if end < 0 else end


def _without_quoted_work_titles(expected_title: str, head_text: str) -> str:
    """Blank what a related-work lead-in quotes in the head, unless the cited
    title itself carries such a lead-in (the cited work is the reply)."""
    if _QUOTED_WORK_LEAD_IN_RE.search(expected_title or ""):
        return head_text
    text = head_text or ""
    pieces, pos = [], 0
    for match in _QUOTED_WORK_LEAD_IN_RE.finditer(text):
        if match.start() < pos:
            continue
        line_end = _line_end(text, match.end())
        pieces.append(text[pos:match.end()])
        if text[match.end():line_end].strip(" \t\r:"):
            pos = line_end  # the quoted title follows on the same line
            continue
        # A lead-in ending its line quotes the next non-blank line.
        gap = _BLANK_LINES_RE.match(text, line_end)
        if gap is None:
            pos = line_end
            continue
        pieces.append(text[match.end():gap.end()])
        pos = _line_end(text, gap.end())
    pieces.append(text[pos:])
    return "".join(pieces)


def _front_matter_before_abstract(head_text: str) -> str:
    match = re.search(r"\babstract\b", head_text or "", flags=re.IGNORECASE)
    if match:
        return head_text[:match.start()]
    return (head_text or "")[:3000]
