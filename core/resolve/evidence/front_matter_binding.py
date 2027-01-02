# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Strict DOI binding found in a document's native front matter."""

from __future__ import annotations

import re
from ..word_lists import any_of, word_list


_DOI_IN_TEXT_RE = re.compile(r"\b10\.\d{4,9}/\S+", re.IGNORECASE)
# The front matter ends at an Abstract heading line, its letter-spaced
# (Elsevier "A B S T R A C T") or "Summary" (Lancet) forms, an upper-case
# "ABSTRACT" or an "Abstract:" label run into its text, or a "Background"
# heading line (NEJM, structured abstracts without an Abstract heading).
# An ordinary use of these words in a line of text is no boundary.
_ABSTRACT_HEADING_RE = re.compile(
    r"(?im)^[ \t]*(?:(?:graphical|structured|visual)[ \t]+)?"
    r"(?:abstract|a[ \t]b[ \t]s[ \t]t[ \t]r[ \t]a[ \t]c[ \t]t|summary)[ \t]*[:.]?[ \t]*$"
    # Only the upper-case run-in form is matched case-sensitively.
    r"|(?-i:^[ \t]*ABSTRACT\b[ \t]*\S)"
    r"|^[ \t]*abstract[ \t]*:[ \t]*\S"
    r"|^[ \t]*background[ \t]*:?[ \t]*$"
)
# A DOI introduced as another work's (the article commented on, corrected,
# reviewed or published from this preprint) is not the document's own DOI.
_RELATED_WORK_LEAD_IN = rf"\b(?:{any_of(word_list('title_words', 'mentions_of_another_work'))})\b"
_RELATED_WORK_LEAD_IN_RE = re.compile(_RELATED_WORK_LEAD_IN, re.I)
# The same lead-in ending the line above its DOI ("Comment on" / "Comment on:").
_RELATED_WORK_LEAD_IN_LINE_END_RE = re.compile(
    _RELATED_WORK_LEAD_IN + r"[ \t]*:?[ \t]*$", re.I,
)
# A line that is only "Original Article" heads the document's own DOI; with a
# colon ("Original Article:") it still names another work.  A bare "Erratum",
# "Corrigendum" or "Retraction" line may head the corrected or retracted
# work's DOI, so it still blocks the binding.
_BARE_ARTICLE_TYPE_LABEL_RE = re.compile(r"[ \t]*original\s+article[ \t]*", re.I)
# The front-matter label a PDF text can run into the end of a DOI
# ("NEJMoa1606774Published online"); any other word may continue the DOI.
_DOI_RUN_ON_LABEL_RE = re.compile(
    rf"(?:{any_of(word_list('title_words', 'labels_run_on_after_a_doi'))})\b"
)
# A DOI the PDF text broke at a line end ("NEJ-\nMoa1606774").
_DOI_LINE_BREAK_RE = re.compile(r"(?<=[\w./])-[ \t]*\n[ \t]*(?=\w)")
_BODY_SECTION_HEADING_RE = re.compile(
    r"(?im)^[ \t]*(?:(?:\d+(?:\.\d+)*)|[ivxlcdm]+)?[.)]?[ \t]*"
    r"(?:introduction|materials[ \t]+and[ \t]+methods|methods?|results?|"
    r"discussion|conclusions?|references|bibliography)[ \t]*[:.]?[ \t]*$"
)


def normalised_doi(value: object) -> str | None:
    """Return a comparable DOI value without accepting arbitrary identifiers."""
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    text = re.sub(r"^doi:\s*", "", text)
    return text if text.startswith("10.") else None


def observed_doi_matches(expected: str, observed: object) -> bool:
    """Compare text DOI punctuation without deleting identifier characters."""
    candidate = normalised_doi(observed)
    if not candidate:
        return False
    if candidate == expected:
        return True
    candidate = candidate.rstrip(".,;")
    while candidate and candidate[-1] in ")]}":
        closing = candidate[-1]
        opening = {")": "(", "]": "[", "}": "{"}[closing]
        if candidate.count(closing) <= candidate.count(opening):
            break
        candidate = candidate[:-1]
    return candidate == expected


def _observed_own_doi(expected: str, observed: str) -> bool:
    if observed_doi_matches(expected, observed):
        return True
    # A DOI run into a front-matter label ("NEJMoa1606774Published online")
    # ends where the label follows its final digit.
    head = observed[:len(expected)]
    return bool(
        expected[-1:].isdigit()
        and normalised_doi(head) == expected
        and _DOI_RUN_ON_LABEL_RE.match(observed[len(expected):])
    )


def _front_matter_names_own_doi(expected: str, front_matter: str) -> bool:
    first = _DOI_IN_TEXT_RE.search(front_matter)
    if first is None or not _observed_own_doi(expected, first.group(0)):
        return False
    line_start = front_matter.rfind("\n", 0, first.start()) + 1
    if _RELATED_WORK_LEAD_IN_RE.search(front_matter[line_start:first.start()]):
        return False
    # A lead-in label may stand on the last non-blank line above its DOI
    # ("Comment on:", "Comment on", "Correction to the article by X:").
    previous = next(
        (line for line in reversed(front_matter[:line_start].splitlines()) if line.strip()),
        "",
    )
    if (
        _RELATED_WORK_LEAD_IN_LINE_END_RE.search(previous)
        and not _BARE_ARTICLE_TYPE_LABEL_RE.fullmatch(previous)
    ) or (
        previous.rstrip().endswith(":") and _RELATED_WORK_LEAD_IN_RE.search(previous)
    ):
        return False
    # A DOI after a major body heading is a citation, not native
    # front-matter identity evidence, even if a later Abstract heading exists.
    return not _BODY_SECTION_HEADING_RE.search(front_matter[:first.start()])


def validated_resolved_doi_in_front_matter(
    resolve: dict, source_text: str,
) -> bool:
    """Require Resolve's validated DOI in the document's native front matter."""
    identifier = resolve.get("resolved_identifier")
    if (
        str(resolve.get("status") or "").strip().lower() != "resolved"
        or not isinstance(identifier, dict)
        or str(identifier.get("type") or "").strip().lower() != "doi"
        or not str(identifier.get("validated_via") or "").strip()
    ):
        return False
    expected = normalised_doi(identifier.get("value"))
    if not expected:
        return False

    from core.resolve.sources import DOCUMENT_IDENTITY_HEAD_CHARS

    head = (source_text or "")[:DOCUMENT_IDENTITY_HEAD_CHARS]
    boundary = _ABSTRACT_HEADING_RE.search(head)
    # Without an actual Abstract heading, this text region can include body
    # prose. An ordinary use of the word "abstract" is not a boundary.
    if boundary is None:
        return False
    front_matter = head[:boundary.start()]
    # The document's own DOI is the first DOI of its front matter; a DOI the
    # PDF text broke across lines is read with and without the hyphen.
    return any(
        _front_matter_names_own_doi(expected, text)
        for text in (
            front_matter,
            _DOI_LINE_BREAK_RE.sub("", front_matter),
            _DOI_LINE_BREAK_RE.sub("-", front_matter),
        )
    )


__all__ = [
    "normalised_doi",
    "observed_doi_matches",
    "validated_resolved_doi_in_front_matter",
]
