#!/usr/bin/env python3
# core/resolve/sources_identity_probe.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Document identity probes, manuscript-title probe and corroboration of source text.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import re
import unicodedata

try:
    from core.parse.manuscript_identity import bounded_front_matter
    from .sources_constants import (
        DOCUMENT_IDENTITY_HEAD_CHARS,
        DOCUMENT_IDENTITY_SPLIT_TITLE_MAX_SPAN_RATIO,
        DOCUMENT_IDENTITY_SPLIT_TITLE_ORDERED_RATIO,
        DOCUMENT_IDENTITY_SPLIT_TITLE_OVERLAP,
        DOCUMENT_IDENTITY_TITLE_THRESHOLD,
    )
    from .sources_identity_author import surname_is_a_name_here
    from .sources_identity_coordinate import (
        _coordinate_identity_proof_state,
        _coordinate_record_document_probe,
        _layout_split_context_signals,
    )
    from .sources_identity_titles import (
        _expected_probe_title_info,
        _first_author_surname,
        _front_matter_before_abstract,
        _ordered_title_window,
        _resolved_title_is_citation_function_word_variant,
        _title_is_isolated_in_head,
        _title_key,
        _without_quoted_work_titles,
    )
    from .sources_identity_text import (
        _identity_bibliography_heading_position,
        _identity_comparison_phrase,
        _identity_comparison_tokens,
        _identity_distinctive_tokens,
        _identity_normalized_text,
        _identity_visible_text,
        _norm,
        _tokens,
        probe_title_is_usable,
    )
except ImportError:  # direct execution fallback
    from parse.manuscript_identity import bounded_front_matter
    from resolve.sources_constants import (
        DOCUMENT_IDENTITY_HEAD_CHARS,
        DOCUMENT_IDENTITY_SPLIT_TITLE_MAX_SPAN_RATIO,
        DOCUMENT_IDENTITY_SPLIT_TITLE_ORDERED_RATIO,
        DOCUMENT_IDENTITY_SPLIT_TITLE_OVERLAP,
        DOCUMENT_IDENTITY_TITLE_THRESHOLD,
    )
    from resolve.sources_identity_author import surname_is_a_name_here
    from resolve.sources_identity_coordinate import (
        _coordinate_identity_proof_state,
        _coordinate_record_document_probe,
        _layout_split_context_signals,
    )
    from resolve.sources_identity_titles import (
        _expected_probe_title_info,
        _first_author_surname,
        _front_matter_before_abstract,
        _ordered_title_window,
        _resolved_title_is_citation_function_word_variant,
        _title_is_isolated_in_head,
        _title_key,
        _without_quoted_work_titles,
    )
    from resolve.sources_identity_text import (
        _identity_bibliography_heading_position,
        _identity_comparison_phrase,
        _identity_comparison_tokens,
        _identity_distinctive_tokens,
        _identity_normalized_text,
        _identity_visible_text,
        _norm,
        _tokens,
        probe_title_is_usable,
    )


# Letter-spaced display type ("A T T E N T I O N  I S  A L L ..."): single letters
# split by single spaces, words by wider gaps.  A run needs at least four letters,
# so ordinary text ("a b", "Figure A B") is never glued.
_SPACED_WORD = r"(?<![^\W\d_])[^\W\d_](?: [^\W\d_])*(?![^\W\d_])"
_SPACED_RUN_RE = re.compile(rf"{_SPACED_WORD}(?:[ \t]{{2,}}{_SPACED_WORD})*")


def _collapse_letter_spacing(text: str) -> str:
    def join(match: re.Match) -> str:
        words = re.split(r"[ \t]{2,}", match.group(0))
        lengths = [len(word.replace(" ", "")) for word in words]
        # Under four letters is not display type; a "word" over 25 letters is
        # filler or a table of single letters, not a spaced-out word.
        if sum(lengths) < 4 or max(lengths) > 25:
            return match.group(0)
        return " ".join(word.replace(" ", "") for word in words)

    return _SPACED_RUN_RE.sub(join, text)


def document_identity_probe(
    ref: dict,
    text: str,
    resolve_result: dict | None = None,
    candidate_context: dict | None = None,
) -> dict:
    """Check whether the retrieved document looks like the cited work itself.

    This complements global corroboration by requiring the expected title/author
    signals to appear in the document front matter, not only somewhere later such
    as a bibliography or related-work section.
    """
    proof_state, _coordinate_proof = _coordinate_identity_proof_state(
        ref, resolve_result,
    )
    if proof_state == "invalid":
        return {
            "ok": False,
            "decision": "rejected",
            "reason_code": "coordinate_identity_proof_invalid",
            "reason": "selected coordinate proof does not match the current Resolve identity",
            "expected_title_source": "coordinate_record",
            "title_overlap": None,
            "title_position": None,
            "author_ok": None,
        }
    if proof_state == "valid":
        return _coordinate_record_document_probe(
            ref, text, resolve_result, _coordinate_proof, candidate_context,
        )

    expected_title, expected_title_source = _expected_probe_title_info(
        ref, resolve_result, candidate_context
    )
    primary = _document_identity_probe_for_title(
        ref, text, expected_title, expected_title_source,
        resolve_result, candidate_context,
    )
    if not isinstance(resolve_result, dict) or primary.get("decision") == "confirmed":
        return primary
    try:
        from .evidence.title_records import title_alias_context_is_admissible
    except ImportError:  # direct execution fallback
        from resolve.evidence.title_records import title_alias_context_is_admissible
    if (
        not title_alias_context_is_admissible(resolve_result)
        or resolve_result.get("identity_conflict") is True
        or resolve_result.get("metadata_conflict") is True
        or resolve_result.get("title_flag") == "warn"
    ):
        return primary

    profile = resolve_result.get("metadata_match")
    if not isinstance(profile, dict):
        evidence_profile = resolve_result.get("evidence_profile")
        profile = (
            evidence_profile.get("metadata_match")
            if isinstance(evidence_profile, dict) else None
        )
    if isinstance(profile, dict) and (
        profile.get("ordinal_conflict") is True
        or profile.get("metadata_conflict") is True
        or (
            isinstance(profile.get("title_overlap"), (int, float))
            and profile["title_overlap"] < 0.85
        )
    ):
        return primary

    try:
        from .matching.titles import _titles_exactly_match
        from .evidence.title_records import selected_title_aliases

        aliases = selected_title_aliases(ref, resolve_result)
    except (ImportError, TypeError, ValueError):
        return primary
    citation_title = str((ref or {}).get("title") or "").strip()
    record_titles = [
        title for title in (
            resolve_result.get("matched_title"),
            *(alias.get("title") for alias in aliases),
        )
        if isinstance(title, str) and title.strip()
    ]
    # Alternate record titles may be tried against the document only after the
    # original parsed citation title exactly names this same admitted record.
    # Unordered token overlap cannot establish that relationship, and an empty
    # alias set cannot authorize a second title probe.
    if not citation_title or not aliases or not any(
        _titles_exactly_match(citation_title, title)
        for title in record_titles
    ):
        return primary

    try:
        from . import matching as _matching
    except ImportError:  # direct execution fallback
        from resolve import matching as _matching
    seen = {_title_key(expected_title)}
    candidates = [
        (resolve_result.get("matched_title"), "selected_resolve_record", None),
        *(
            (alias.get("title"), "attested_title_alias", alias)
            for alias in aliases
        ),
    ]
    for title, source, alias in candidates:
        if not isinstance(title, str) or not title.strip():
            continue
        visible_title = _matching.titles._comparison_text_with_valid_inline_styles(
            title,
        )[0]
        key = _title_key(visible_title)
        if not key or key in seen:
            continue
        seen.add(key)
        candidate = _document_identity_probe_for_title(
            ref, text, visible_title, source, resolve_result, candidate_context,
        )
        if candidate.get("decision") == "confirmed":
            if alias is not None:
                candidate["expected_title_alias"] = alias
            return candidate
    return primary


def _surname_phrase_in_text(surname_phrase: str, text: str) -> bool:
    """Find a surname at letter boundaries, so "ng" is not found in "learning".

    Digits and punctuation may touch it (affiliation marks such as "Gandhi1,2").
    PDF extraction can also glue a superscript affiliation letter onto the name
    ("Gandhia,b,*", "Roec" at the end of a line), so a surname of at least four
    letters tolerates exactly ONE trailing lowercase letter, but only when a
    comma and a second mark follow it with no space ("a,b", "a,*", "a,1").  A
    lone comma, mark or line end after the extra letter is how other names and
    words end ("Cheng," for Chen, "model" for Mode), so those keep the strict
    boundary, as do shorter surnames and every other continuation ("Gandhian,").
    """
    if not surname_phrase:
        return False
    if re.search(
        rf"(?<![^\W\d_]){re.escape(surname_phrase)}(?![^\W\d_])",
        _identity_comparison_phrase(text),
    ):
        return True
    words = surname_phrase.split()
    if len("".join(words)) < 4:
        return False
    glued = r"\s+".join(re.escape(word) for word in words)
    return bool(re.search(
        rf"(?<![^\W\d_]){glued}[^\W\d_](?=,(?:[^\W\d_]|[*\u2020\u2021\u00a7\d])(?![^\W\d_]))",
        _identity_normalized_text(text),
    ))


def _document_identity_probe_for_title(
    ref: dict,
    text: str,
    expected_title: str,
    expected_title_source: str,
    resolve_result: dict | None,
    candidate_context: dict | None,
) -> dict:
    """Apply the ordinary front-matter probe to one already-authorized title."""
    # PDF extraction can preserve compatibility glyphs (for example ``ﬁ``).
    # Keep that normalization confined to the identity comparison; callers retain
    # the extracted text and general resolver normalization unchanged.
    expected_title = unicodedata.normalize("NFKC", expected_title)
    text = unicodedata.normalize("NFKC", text or "")
    citation_title = unicodedata.normalize("NFKC", str(ref.get("title") or ""))
    resolved_title = unicodedata.normalize(
        "NFKC", str((resolve_result or {}).get("matched_title") or "")
    )
    context = candidate_context or {}
    context_title = unicodedata.normalize("NFKC", str(context.get("title") or ""))
    if (
        expected_title_source.startswith("citation")
        and context.get("canonical_host") is True
        and _title_key(context_title) == _title_key(resolved_title)
        and not context.get("context_conflict")
        and not context.get("identity_conflict")
        and not (resolve_result or {}).get("identity_conflict")
        and not (resolve_result or {}).get("metadata_conflict")
        and _resolved_title_is_citation_function_word_variant(citation_title, resolved_title)
    ):
        expected_title = resolved_title
        expected_title_source = "citation_resolved_function_word_variant"
    # Superscript extraction can split an alphanumeric title token, e.g.
    # ``MobileNetV⟦SUP:2⟧``.  Reattach only an immediately adjacent numeric
    # marker; ordinary citation superscripts remain separate evidence noise.
    comparison_text = _collapse_letter_spacing(_identity_visible_text(text))
    comparison_text = re.sub(r"(?<=\w)⟦SUP:(\d+)⟧", r"\1", comparison_text)
    title_tokens = _identity_distinctive_tokens(expected_title)
    if not probe_title_is_usable(expected_title):
        # Nothing to check the document against.  This used to answer "confirmed",
        # which is confirmation by absence of evidence — the wrong direction for a
        # check whose job is to catch a document that is not the cited work.  The
        # honest answer is that identity could not be established, and the callers
        # already handle that: an exact arXiv/ACL/curated id, an explicitly cited
        # URL, or external corroboration each still carry the source through.
        return {
            "ok": False,
            "decision": "inconclusive",
            "reason_code": "no_expected_title_for_front_matter_probe",
            "reason": "no usable expected title to probe the document front matter with",
            "expected_title_source": expected_title_source,
            "title_overlap": None,
            "title_position": None,
            "author_ok": None,
        }

    quoting_head = comparison_text[:DOCUMENT_IDENTITY_HEAD_CHARS]
    head_text = _without_quoted_work_titles(expected_title, quoting_head)
    front_matter_text = _front_matter_before_abstract(head_text)
    head_tokens = _identity_distinctive_tokens(head_text)
    title_overlap = len(title_tokens & head_tokens) / len(title_tokens) if title_tokens else 0.0
    title_phrase = _identity_comparison_phrase(expected_title)
    front_matter_phrase = _identity_comparison_phrase(front_matter_text)
    full_phrase = _identity_comparison_phrase(comparison_text)
    title_position = full_phrase.find(title_phrase) if title_phrase else -1
    title_in_head = bool(title_phrase) and title_phrase in front_matter_phrase
    references_position = _identity_bibliography_heading_position(text, title_phrase)
    title_only_in_bibliography = (
        title_position >= 0
        and references_position >= 0
        and title_position > references_position
        and not title_in_head
    )
    ordered_title_words = _identity_comparison_tokens(expected_title)
    ordered_title_match, ordered_title_span = _ordered_title_window(ordered_title_words, head_text)
    ordered_title_ratio = (
        ordered_title_match / len(ordered_title_words) if ordered_title_words else 0.0
    )
    short_title = len(title_tokens) < 3
    surname = _first_author_surname(ref)
    author_ok = None
    author_ok_front = None
    if surname:
        surname_phrase = _identity_comparison_phrase(surname)
        parts = (head_text, front_matter_text)
        author_ok, author_ok_front = (_surname_phrase_in_text(surname_phrase, part) for part in parts)
        if author_ok or author_ok_front:
            # None where the surname may be a word: neither a match nor a mismatch.
            named = surname_is_a_name_here(ref, surname, parts, comparison_text)
            author_ok, author_ok_front = author_ok and named[0], author_ok_front and named[1]
    dense_title_in_head = bool(
        ordered_title_words
        and ordered_title_match == len(ordered_title_words)
        and ordered_title_span is not None
        and ordered_title_span / max(len(ordered_title_words), 1) <= 2.5
    )
    span_ratio = (
        ordered_title_span / max(len(ordered_title_words), 1)
        if ordered_title_span is not None
        else None
    )
    near_complete_title_with_missing_glyph = (
        author_ok is True
        and 0.85 <= title_overlap < 1.0
        and 0.85 <= ordered_title_ratio < 1.0
    )
    compact_title_with_author = (
        author_ok is True
        and title_overlap >= 0.95
        and ordered_title_match == len(ordered_title_words)
        and span_ratio is not None
        and span_ratio <= 6.0
    )
    relaxed_title_in_head = near_complete_title_with_missing_glyph or compact_title_with_author
    layout_split_signals = _layout_split_context_signals(
        ref, front_matter_text, candidate_context
    )
    layout_split_title_with_context = bool(
        author_ok_front is True
        and title_overlap >= DOCUMENT_IDENTITY_SPLIT_TITLE_OVERLAP
        and ordered_title_ratio >= DOCUMENT_IDENTITY_SPLIT_TITLE_ORDERED_RATIO
        and span_ratio is not None
        and span_ratio <= DOCUMENT_IDENTITY_SPLIT_TITLE_MAX_SPAN_RATIO
        and any(signal in {"year", "venue"} for signal in layout_split_signals)
    )

    if not title_in_head and bool(title_phrase) and title_phrase in _identity_comparison_phrase(
        _front_matter_before_abstract(quoting_head)
    ):
        # The head names the cited title only as the work it replies to,
        # comments on or corrects: this document is that other work.
        return {
            "ok": False,
            "decision": "rejected",
            "reason_code": "expected_title_quoted_as_related_work",
            "reason": "expected title appears in front matter only as a work this document relates to",
            "expected_title_source": expected_title_source,
            "title_overlap": round(title_overlap, 3),
            "title_position": title_position if title_position >= 0 else None,
            "author_ok": author_ok,
        }

    if title_only_in_bibliography and not layout_split_title_with_context:
        return {
            "ok": False,
            "decision": "rejected",
            "reason_code": "expected_title_only_in_bibliography",
            "reason": "expected title not found in front matter; found only in document bibliography",
            "expected_title_source": expected_title_source,
            "title_overlap": round(title_overlap, 3),
            "title_position": title_position if title_position >= 0 else None,
            "title_ordered_ratio": round(ordered_title_ratio, 3),
            "title_span_ratio": (
                round(ordered_title_span / max(len(ordered_title_words), 1), 3)
                if ordered_title_span is not None
                else None
            ),
            "author_ok": author_ok,
        }

    if title_overlap < DOCUMENT_IDENTITY_TITLE_THRESHOLD and not title_in_head and not dense_title_in_head:
        return {
            "ok": False,
            "decision": "inconclusive",
            "reason_code": "front_matter_unreadable",
            "reason": "expected title not found in document front matter",
            "expected_title_source": expected_title_source,
            "title_overlap": round(title_overlap, 3),
            "title_position": title_position if title_position >= 0 else None,
            "title_ordered_ratio": round(ordered_title_ratio, 3),
            "title_span_ratio": (
                round(ordered_title_span / max(len(ordered_title_words), 1), 3)
                if ordered_title_span is not None
                else None
            ),
            "author_ok": author_ok,
        }

    if (
        not title_in_head
        and not dense_title_in_head
        and not relaxed_title_in_head
        and not layout_split_title_with_context
    ):
        return {
            "ok": False,
            "decision": "inconclusive",
            "reason_code": "title_tokens_dispersed",
            "reason": "expected title tokens were too dispersed in document front matter",
            "expected_title_source": expected_title_source,
            "title_overlap": round(title_overlap, 3),
            "title_position": title_position if title_position >= 0 else None,
            "title_ordered_ratio": round(ordered_title_ratio, 3),
            "title_span_ratio": (
                round(ordered_title_span / max(len(ordered_title_words), 1), 3)
                if ordered_title_span is not None
                else None
            ),
            "author_ok": author_ok,
        }

    if surname:
        if short_title and (
            not author_ok_front
            or not _title_is_isolated_in_head(expected_title, head_text)
        ):
            return {
                "ok": False,
                "decision": "inconclusive",
                "reason_code": "short_title_not_isolated",
                "reason": (
                    "short expected title did not have an isolated title and cited first-author "
                    "match in document front matter"
                ),
                "expected_title_source": expected_title_source,
                "title_overlap": round(title_overlap, 3),
                "title_position": title_position if title_position >= 0 else None,
                "title_ordered_ratio": round(ordered_title_ratio, 3),
                "title_span_ratio": (
                    round(ordered_title_span / max(len(ordered_title_words), 1), 3)
                    if ordered_title_span is not None
                    else None
                ),
                "author_ok": author_ok_front,
            }
        if not author_ok and title_overlap < 0.95 and not title_in_head:
            return {
                "ok": False,
                "decision": "inconclusive",
                "reason_code": "front_matter_author_unreadable",
                "reason": "expected first-author surname not found in document front matter",
                "expected_title_source": expected_title_source,
                "title_overlap": round(title_overlap, 3),
                "title_position": title_position if title_position >= 0 else None,
                "title_ordered_ratio": round(ordered_title_ratio, 3),
                "title_span_ratio": (
                    round(ordered_title_span / max(len(ordered_title_words), 1), 3)
                    if ordered_title_span is not None
                    else None
                ),
                "author_ok": author_ok,
            }

    return {
        "ok": True,
        "decision": "confirmed",
        "reason_code": (
            "identity_confirmed_layout_split_front_matter"
            if layout_split_title_with_context else "identity_confirmed_front_matter"
        ),
        "reason": (
            "layout_split_front_matter_identity_confirmed"
            if layout_split_title_with_context else "front_matter_identity_confirmed"
        ),
        "expected_title_source": expected_title_source,
        "title_overlap": round(title_overlap, 3),
        "title_position": title_position if title_position >= 0 else None,
        "title_ordered_ratio": round(ordered_title_ratio, 3),
        "title_span_ratio": (
            round(ordered_title_span / max(len(ordered_title_words), 1), 3)
            if ordered_title_span is not None
            else None
        ),
        "author_ok": author_ok,
        "relaxed_front_matter_match": relaxed_title_in_head,
        "layout_split_front_matter_match": layout_split_title_with_context,
        "layout_split_context_signals": list(layout_split_signals),
    }


def manuscript_title_identity_probe(expected_title: str, text: str) -> dict:
    """Corroborate an identifier-resolved title in manuscript front matter.

    Unlike ``document_identity_probe``, this boundary does not pretend that a
    resolver title came from a citation.  Its caller must already have resolved
    an identifier extracted from the uploaded manuscript itself.  The check is
    deliberately strict: the complete title must occur before the abstract,
    either as a phrase or as one compact ordered layout sequence.
    """
    expected_title = unicodedata.normalize("NFKC", str(expected_title or ""))
    text = unicodedata.normalize("NFKC", text or "")
    if not probe_title_is_usable(expected_title):
        return {
            "ok": False,
            "decision": "inconclusive",
            "reason_code": "no_resolved_title_for_manuscript_probe",
            "reason": "no usable identifier-resolved title to probe",
        }
    front_matter = bounded_front_matter(text[:DOCUMENT_IDENTITY_HEAD_CHARS])
    expected_phrase = _identity_comparison_phrase(expected_title)
    front_phrase = _identity_comparison_phrase(front_matter)
    if expected_phrase and expected_phrase in front_phrase:
        return {
            "ok": True,
            "decision": "confirmed",
            "reason_code": "manuscript_title_confirmed_front_matter",
            "reason": "identifier-resolved title found in manuscript front matter",
        }
    words = _identity_comparison_tokens(expected_title)
    ordered_match, ordered_span = _ordered_title_window(words, front_matter)
    span_ratio = ordered_span / max(len(words), 1) if ordered_span is not None else None
    if (
        words
        and ordered_match == len(words)
        and span_ratio is not None
        and span_ratio <= 2.5
    ):
        return {
            "ok": True,
            "decision": "confirmed",
            "reason_code": "manuscript_title_confirmed_compact_layout",
            "reason": "identifier-resolved title found as a compact front-matter layout sequence",
        }
    return {
        "ok": False,
        "decision": "inconclusive",
        "reason_code": "resolved_title_not_in_manuscript_front_matter",
        "reason": "identifier-resolved title not found in manuscript front matter",
    }


# A DOI or PMID is found only as a whole identifier.  A plain substring test
# "finds" 10.1186/1471-2407-10-1 inside ...-10-125, a Cochrane base DOI inside
# its ``.pub3`` revision, and a PMID inside a grant number such as R01-203503.
# A DOI may not continue with an alphanumeric, nor with a hyphen, dot,
# underscore or slash followed by a digit (another DOI's suffix), by a
# ``.pubN`` revision, nor with the bracketed rest of a PII or a SICI
# (10.1016/s0140-6736 inside ``10.1016/s0140-6736(20)32531-9``).  Sentence punctuation, a semicolon, colon or bracket
# (``;35:1123``, ``(0123456789()``, a footnote ``)12``), a file extension
# (``.pdf``), a landing path (``/full``) or a word glued on by extraction
# (``.Copyright``) still end it.
def _contains_doi(normalized_text: str, doi: str) -> bool:
    # A PII is cut before its year only where the suffix is a bare ISSN.  After
    # any other DOI "(18) 32409 patients" is the running text, not its rest.
    pii_rest = r"|\s?\(\d\d\)\s?\d{5}" if re.search(r"/s?\d{4}[-‐‑–]?\d{3}[\dx][\s.]*$", doi) else ""
    return bool(re.search(
        rf"(?<![0-9a-z]){re.escape(doi)}(?![0-9a-z]|[-._/]+[0-9]|\.pub\d"
        rf"{pii_rest}|\(\d{{4,8}}\)\d+(?::\w+)?(?:<|&lt;|%3c|\[))",
        normalized_text,
    ))


def _contains_pmid(normalized_text: str, pmid: str) -> bool:
    return bool(re.search(
        rf"(?<![\w-]){re.escape(pmid)}(?!\w|-\d)", normalized_text
    ))


def corroborate(ref: dict, text: str, resolve_result: dict | None = None,
                detail: dict | None = None):
    """(signal, score in [0,1]). Strong signals: DOI/PMID present in the text.
    Otherwise: overlap of distinctive tokens from the bibliographic entry with the text.
    When resolve_result is provided, its discovered DOI is also checked — prevents
    accepting a wrong file fetched via a resolver-discovered DOI.

    Pass a dict as *detail* to learn WHICH check answered, and what the resolution's
    status was at that moment.  ``signal`` alone cannot distinguish the citation's
    own DOI from one the resolver discovered, and the manifest's stored signal is a
    snapshot from storage time while a resolve status is the final one — so reading
    the two together after the fact does not reconstruct this.  Purely descriptive:
    nothing here reads *detail* back.
    """
    def _seen(branch: str):
        if detail is not None:
            detail["branch"] = branch
            detail["resolve_status"] = (resolve_result or {}).get("status")

    t = _norm(text)
    doi = (ref.get("doi") or "").lower()
    if doi and _contains_doi(t, doi):
        _seen("cited_doi")
        return "doi", 1.0
    # Also check the DOI discovered by the resolver (not in the original ref entry).
    # If we fetched via this DOI, the downloaded text should contain it.
    #
    # Gated on the resolver having accepted the record, exactly as the matched title
    # below is. Both answer "is this the document the resolver pointed at?", which is
    # only the same question as "is this the cited work?" while the resolver's own
    # answer stands. Once it has refused the record, the citation's question has to be
    # answered from the citation's own tokens, which is what the fall-through does.
    if resolve_result:
        rr_doi = _norm(resolve_result.get("doi") or "")
        if (
            rr_doi
            and _contains_doi(t, rr_doi)
            and resolve_result.get("status") == "resolved"
        ):
            _seen("resolver_doi")
            return "doi", 1.0
        # The matched title stands in for the citation only if the resolver
        # accepted the match. When it returned "unverified" it is saying it does
        # not believe this record is the cited work, and borrowing the title
        # anyway turns that refusal into a perfect score: a law-review note for
        # "An In-Depth Analysis of the Mirai Botnet" whose parsed title had
        # decayed to the venue fragment "on Software Sec" drew a JOSS paper about
        # a Python simulation library, and the JOSS PDF was then stored as its
        # full text at match_score 1.0 - the two sharing only an author surname.
        # A low existence_confidence is NOT disqualifying: a book resolved by
        # title carries it routinely, and Goodfellow's "Deep learning" corroborates
        # correctly through this path.
        rr_title = resolve_result.get("matched_title") or ""
        if rr_title and resolve_result.get("status") == "resolved":
            rr_title_tokens = _tokens(rr_title)
            text_tokens_temp = _tokens(text)
            if rr_title_tokens and len(rr_title_tokens & text_tokens_temp) / len(rr_title_tokens) >= 0.80:
                _seen("resolver_title")
                return "title", 1.0
    pmid = ref.get("pmid")
    if pmid and _contains_pmid(t, str(pmid).strip()):
        _seen("cited_pmid")
        return "pmid", 1.0
    ref_tokens = _tokens(ref.get("raw_entry", "")) | _tokens(ref.get("title") or "")
    if not ref_tokens:
        _seen("none")
        return None, 0.0
    text_tokens = _tokens(text)
    overlap = len(ref_tokens & text_tokens) / len(ref_tokens)
    _seen("cited_tokens")
    return "tokens", round(overlap, 3)
