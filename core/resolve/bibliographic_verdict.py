#!/usr/bin/env python3
# core/resolve/bibliographic_verdict.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Project one graded bibliographic verdict from a persisted resolve row.

Pure presentation projection: it never changes ``reference_status_tag`` or the
adjudication.  Identity comes from the tag; field quality comes from each
bibliographic integrity field through ``discrepancy_class`` (never from the
aggregate integrity status).  The mapping is total and fails closed: an unknown
tag is grey, never green, and an unclassified mismatch is a field error.

Findings are codes plus parameters; locales render the text.  Accusing text
comes only from recorded refutation kinds, never from a failure to find.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from difflib import SequenceMatcher
from typing import Any

from .biblio_author_names import _author_name_equivalent
from .biblio_authors_status import _given_name_variant
from .biblio_reason_class import INNOCUOUS, SUBSTANTIVE, discrepancy_class
from .biblio_unread_fields import unread_cited_fields
from .biblio_values import _normalized_author_text
from .blocked_lookups import blocked_archives, silent_archives
from .bibliographic_reconciliation import _GAP_BEFORE_TITLE, _LOCATOR, _MONTH, _title_span
from .matching.titles import _title_key, _titles_exactly_match
from .providers.cited_page import FINDINGS as CITED_PAGE_FINDINGS
from .providers.cited_page import NAME as CITED_PAGE
from .providers.web_title_search import NAME as WEB_TITLE_SEARCH
from .providers.web_title_search import TITLE_NOT_ON_WEB, TITLE_ON_WEB, every_archive_answered
from .word_lists import any_of, word_list

NOT_VERIFIED, VERIFIED, VERIFIED_NOTES, FIELD_ERROR, IDENTIFIER_ERROR, FABRICATED = range(6)

LEVEL_CODES = {
    "retracted": FABRICATED,
    "suspected_fabricated": FABRICATED,
    "identifier_error_work_found": IDENTIFIER_ERROR,
    "identifier_error_work_unconfirmed": IDENTIFIER_ERROR,
    "bound_doi_title_conflict": IDENTIFIER_ERROR,
    "refuted_by_evidence": IDENTIFIER_ERROR,
    "title_never_found": IDENTIFIER_ERROR,
    "field_error": FIELD_ERROR,
    "verified_minor_error": VERIFIED_NOTES,
    "verified_fields_unchecked": VERIFIED_NOTES,
    "identified_without_identifier": VERIFIED_NOTES,
    "verified": VERIFIED,
    "confirmed_by_user_source": VERIFIED,
    "not_verified": NOT_VERIFIED,
}

REFUTATION_KINDS = frozenset({
    "identifier_not_found", "identifier_targets_other_work",
    "coordinate_occupied_by_other_work", "absent_from_complete_issue",
    "author_mismatch", "coordinate_mismatch", "year_mismatch",
})

FINDING_CODES = frozenset({
    *REFUTATION_KINDS, "refutation_recorded",
    "field_mismatch", "field_identity_conflict", "field_difference_innocuous",
    "field_version_difference", "field_unverified", "field_not_assessed", "title_incomplete",
    "authors_truncated", "authors_count_differs", "authors_leading_prefix",
    "authors_not_leading_prefix", "last_author_differs", "venue_differs_from_doi_record", "year_in_future",
    "fields_not_checked", "not_found_after_completed_searches", "no_compatible_article_at_cited_coordinates",
    "incomplete_bibliographic_source", "authors_missing_from_record",
    "absent_from_complete_index", "elevated_bibliographic_suspicion", "search_incomplete",
    "internal_error", *CITED_PAGE_FINDINGS, TITLE_NOT_ON_WEB, TITLE_ON_WEB,
})

# Refutations of one cited field; every other recorded refutation (identifier,
# coordinate occupancy, issue absence, unknown kinds) contradicts the identity.
_FIELD_REFUTATIONS = frozenset({"author_mismatch", "coordinate_mismatch", "year_mismatch"})

# "Unverified" results that still carry positive contrary evidence, with the
# finding that names it: a certified Crossref deposit names another container
# for the cited DOI and the cited venue is no recognised alias, acronym or
# series of it; or the cited year is at least two years after the run and the
# entry does not mark it as in press.
_CONTRADICTING_UNVERIFIED = {
    ("venue", "registered_doi_venue_name_differs"): "venue_differs_from_doi_record",
    ("year", "year_in_future"): "year_in_future",
}
# "Unverified" venue results whose cited and registered venues name distinct
# registered conference series: a field error, unless DBLP later confirms.
_SUBSTANTIVE_UNVERIFIED = frozenset({("venue", "venue_registered_series_differs")})

# Light-green differences that name a small mistake of the citation itself. Every
# other light-green note says what could not be checked, or what is acceptable
# (another edition, one year of tolerance, a list that stops early).
_MINOR_ERROR_REASONS = frozenset({
    "authors_mismatch", "authors_order_mismatch", "coordinate_mismatch", "coordinates_mismatch",
    "title_comparison_inconclusive", "year_relation_unverified",
})
# "14 Suppl 1" for "14", or an article number for "1-7", is another way of counting.
_COORDINATE_FIELDS = frozenset({"volume", "issue", "pages", "article_number"})
_PLAIN_COORDINATES = re.compile(r"\d+\n\d+|\d+[-–]\d+\n\d+[-–]\d+")

# Author results whose listed names are compared with the registered leading ones.
_COMPARED_COUNT_REASONS = frozenset({"author_list_count_difference", "author_list_open"})

# No work was confirmed: the row is grey unless recorded evidence says more.
_UNCONFIRMED_WORK_TAGS = frozenset({"weak_metadata_match", "unverified", "unverified_low_indexability"})
# Verdicts that leave the cited work unconfirmed: an archive that never answered matters.
_WORK_NOT_CONFIRMED = frozenset({
    "not_verified", "suspected_fabricated", "identifier_error_work_unconfirmed", "refuted_by_evidence",
})
# Nepal's calendar runs 56 or 57 years ahead: "2081" is 2024. A record deposited
# some years after the work narrows the gap.
_OTHER_CALENDAR_GAP = 50
_NEPAL_CALENDAR_GAPS = frozenset({56, 57})
# Years that do not date the work: when a page was read, and the pages themselves.
_NOT_THE_DATE = re.compile(
    r"(?:[\[(]\s?cited|\b(?:accessed|consulted|retrieved|viewed|visited))\b[^;()\[\]]{0,30}?\b\d{4}\b"
    r"|(?<!\d)(?!\d{4}-\d\d-\d\d(?!\d))\d{1,6}\s{0,3}[-\u2013]{1,3}\s{0,3}\d{1,6}", re.I)
# What stands before a date: an opening bracket not glued to a volume ("12(2034)"),
# a BibTeX year field, a month, or a mark after words, a page range, an arXiv number
# or a labelled volume, issue or page. "77, 2034" may be a page and "Rep. 2031" a
# number, so a bare number or a short abbreviation is no proof.
_BEFORE_DATE = re.compile(
    rf"""(?:(?<!\w)[(\[]|\byear\s*=\s*[{{"]?\s*|[,.;(]\s*(?:\d{{1,2}}\s+)?(?:{_MONTH})\b\.?\s+"""
    r"""|(?:[^\w\s]|[^\W\d_]|\d\s*[-–]+\s*\d+|\barxiv:\s*[\d.v]+"""
    r"""|\b(?:vol(?:ume)?|no|issue|number|pp?)\.?\s*\d+)[,;]\s+|[^\W\d_]{5}\.\s+)\Z""",
    re.IGNORECASE)
_AFTER_DATE = re.compile(
    rf"""(?:,?\s+(?:{_MONTH})\b\.?(?:\s+\d{{1,2}})?)?\s*(?:[)\],.;}}"]|\Z)""", re.IGNORECASE)
# Words whose number names a document or a programme, whatever mark stands between.
_NUMBERED_WORD = re.compile(
    r"\b(?:rep(?:ort)?|pap(?:er)?|abstr(?:act)?|standard|bull(?:etin)?|circular|memo(?:randum)?"
    r"|roadmap|agenda|strategy|outlook)\b[^\w]*\Z", re.IGNORECASE)
_BEFORE_TITLE = re.compile(r"[,.:;]\s+\Z")
# "J. Foo 2034;380:1" and "J. Foo. 2034 May 3;380(2):1". Not "J. Foo 2034, 136, 1234":
# "Proc. SPIE 2034, 123, 130" prints volume, issue and page the same way.
_BEFORE_VOLUME = re.compile(r"[^\W\d_]\.?\s+\Z")
_VOLUME_FOLLOWS = re.compile(rf"(?:\s+(?:{_MONTH})\b[^;]{{0,8}})?;\s*\d+\s*[(:]", re.IGNORECASE)

_IDENTIFIER_ERROR_UNCONFIRMED_TAGS = frozenset({
    "identifier_error_unresolved", "identifier_error_weak_metadata",
})


# The initials that end a Vancouver name: "J", "JA", "J.A.", "M-W".
_INITIALS = re.compile(r"[^\W\d_](?:\.?-?[^\W\d_]){0,3}\.?")
_NAME_SUFFIXES = frozenset(word_list("author_words", "verdict_name_suffixes"))
# A registered byline may list a group among the people ("The X Consortium").
_GROUP_NAME = re.compile(
    rf"\b(?:{any_of(word_list('author_words', 'group_words'))})\b", re.I)
# APA prints the last author of a long byline after an ellipsis: "..., & Roe, B. (2019)".
_CLOSING_AUTHOR = re.compile(
    r"\s*(?:,\s*)?(?:…|\.\s?\.\s?\.)\s*(?:,\s*)?(?:(?:&|and\b)\s*)?"
    r"(?P<name>(?P<family>[^\W\d_][^\d,;()…]{0,80}),\s*"
    r"(?P<given>[^\W\d_]\.(?:[\s-]{0,2}[^\W\d_]\.){0,3})(?:,\s*(?:Jr\.?|Sr\.?|II|III|IV))?)"
    r"\s*\((?=\d{4}|in press|n\.d\.)")
_DOUBLE_SURNAME = re.compile(r"[^\W\d_]{2,}(?:[-\u2010\u2011][^\W\d_]{2,})+")
# Words that also mark a byline entry as something other than a person.
_NO_PERSON = re.compile(
    rf"\b(?:Collaborat\w+|{any_of(word_list('author_words', 'not_a_person_words'))})\b", re.I)
_OPEN_RECORD_END = re.compile(r"(?:\bet\s+al|\bothers)\.?\Z", re.I)
# OpenAlex cuts a longer byline at this length without saying so in a search answer.
_CUT_BYLINE_LENGTH = 100


def _mapping(value: object) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _text(value: object) -> str:
    return "" if value is None else str(value)


def _author_count(value: object) -> int:
    return len([part for part in _text(value).split(";") if part.strip()])


def _surname_first(name: str) -> str:
    """Read a Vancouver name ("Smith JA", "Smith J.A.") as "Smith, J. A."."""
    words = name.split()
    suffix = f", {words.pop()}" if len(words) > 2 and words[-1].rstrip(".") in _NAME_SUFFIXES else ""
    cut = len(words) - 1
    # Several initials are one word ("JA") or separate single letters ("J. A.").
    while cut > 1 and len(words[cut].rstrip(".")) == 1 and len(words[cut - 1].rstrip(".")) == 1:
        cut -= 1
    letters = [letter for word in words[cut:] for letter in word if letter.isalpha()]
    if (
        "," in name or cut < 1 or len(letters) > 4 or not all(letter.isupper() for letter in letters)
        or not all(_INITIALS.fullmatch(word) for word in words[cut:])
        or not re.search(r"[^\W\d_]{2}", words[cut - 1])
    ):
        return name
    return f"{' '.join(words[:cut])}, {' '.join(f'{letter}.' for letter in letters)}{suffix}"


def _double_surname_first(name: str) -> str:
    """Read "José Hernández-Orallo" as "Hernández-Orallo, José"."""
    given, _, family = name.rpartition(" ")
    return f"{family}, {given}" if given and "," not in name and _DOUBLE_SURNAME.fullmatch(family) else name


def _prefix_name_equivalent(left: str, right: str) -> bool | None:
    """Compare two displayed names; another reading of a name may only soften a difference."""
    result = _author_name_equivalent(left, right)
    if result is False:
        result = _author_name_equivalent(_surname_first(left), _surname_first(right))
    if result is False and _author_name_equivalent(
            _double_surname_first(left), _double_surname_first(right)) is not False:
        return None
    return result


def _spelling_variant(index: int, cited: list[str], registered: list[str]) -> bool:
    """Whether the names at ``index`` differ only in how the given name is spelled.

    Not when either name is also another author of the other byline: "Maria
    Rossi" against "Mario Rossi; Maria Rossi" is a skipped author, not a slip.
    """
    return _given_name_variant(cited[index], registered[index]) and not any(
        _author_name_equivalent(cited[index], other) is not False
        for position, other in enumerate(registered) if position != index
    ) and not any(
        _author_name_equivalent(other, registered[index]) is not False
        for position, other in enumerate(cited) if position != index
    )


def _only_spelling_variants(cited: object, registered: object) -> bool:
    """Whether two bylines of equal length differ only by spellings of given names.

    Every other name must match: a pair that cannot be compared is no variant.
    """
    cited_names = [part.strip() for part in _text(cited).split(";") if part.strip()]
    registered_names = [part.strip() for part in _text(registered).split(";") if part.strip()]
    if len(cited_names) != len(registered_names):
        return False
    differing = [
        index for index, (left, right) in enumerate(zip(cited_names, registered_names))
        if _author_name_equivalent(left, right) is not True
    ]
    return bool(differing) and all(
        _spelling_variant(index, cited_names, registered_names) for index in differing
    )


def _names_lead(cited: list[str], registered: list[str]) -> bool | None:
    results = [_prefix_name_equivalent(left, right) for left, right in zip(cited, registered)]
    results = [
        None if result is False and _spelling_variant(index, cited, registered) else result
        for index, result in enumerate(results)
    ]
    if any(result is False for result in results):
        return False
    return None if any(result is None for result in results) else True


def _leading_prefix(cited: object, registered: object) -> bool | None:
    """Whether the shorter cited byline is the registered one's leading prefix.

    True when every cited author equals the registered author at the same
    position (later authors merely omitted); False when one differs (an author
    skipped or reordered); None when some name cannot be compared, or when the
    people agree and only a group listed among them does not.
    """
    cited_names = [part.strip() for part in _text(cited).split(";") if part.strip()]
    registered_names = [part.strip() for part in _text(registered).split(";") if part.strip()]
    result = _names_lead(cited_names, registered_names)
    if result is not False:
        return result
    cited_people, registered_people = (
        [name for name in names if not _GROUP_NAME.search(name)] for names in (cited_names, registered_names))
    if _names_lead(cited_people, registered_people) is not False:
        return None
    # On the record only: one word among full names may be an organisation ("OpenAI; Josh Achiam").
    full_names = [name for name in registered_people if len(name.split()) > 1]
    return None if full_names and _names_lead(cited_people, full_names) is not False else False


def _refutation_findings(adjudication: Mapping) -> list[dict[str, Any]]:
    findings = []
    for refutation in adjudication.get("refutations") or ():
        if not isinstance(refutation, Mapping):
            continue
        kind = refutation.get("kind")
        if kind not in REFUTATION_KINDS:
            findings.append({"code": "refutation_recorded", "params": {"kind": _text(kind)}})
            continue
        findings.append({"code": kind, "params": {
            "field": _text(refutation.get("field")),
            "cited": _text(refutation.get("cited_value")),
            "observed": _text(refutation.get("observed_value")),
        }})
    return findings


def _refutation_level(adjudication: Mapping) -> int:
    """Return the floor level implied by the recorded refutations (fail closed)."""
    level = VERIFIED
    for refutation in adjudication.get("refutations") or ():
        kind = _mapping(refutation).get("kind")
        level = max(level, FIELD_ERROR if kind in _FIELD_REFUTATIONS else IDENTIFIER_ERROR)
    return level


def _replaces_title_words(cited: str, registered: str) -> bool:
    """Whether two nearly equal titles differ by a word printed in place of another."""
    left, right = _title_key(cited).split(), _title_key(registered).split()
    blocks = SequenceMatcher(None, left, right, autojunk=False).get_opcodes()
    kept = sum(end - start for kind, start, end, _, _ in blocks if kind == "equal")
    if 2 * kept < max(len(left), len(right)):
        return False
    for kind, start, end, other_start, other_end in blocks:
        old, new = "".join(left[start:end]), "".join(right[other_start:other_end])
        # "e" for "varepsilon", "orangutans" for "orang-utans" or "colour" for "color" is a way of writing.
        if (kind == "replace" and min(len(old), len(new)) > 1 and old not in new and new not in old
                and SequenceMatcher(None, old, new, autojunk=False).ratio() < 0.8):
            return True
    return False


def _declares_difference(name: object, reason: object, cited: str, registered: str, *, book: bool) -> bool:
    """Whether an unverified field still shows a difference that can be stated.

    The registered year may be that of a preprint, so a distant year is a note
    and never a field error; a book may simply be another edition.
    """
    if (name, reason) == ("title", "title_comparison_inconclusive"):
        return _replaces_title_words(cited, registered)
    if (name, reason) != ("year", "year_relation_unverified") or book:
        return False
    years = [re.match(r"\d{4}", value) for value in (cited, registered)]
    return all(years) and abs(int(years[0][0]) - int(years[1][0])) > 1


def _without_accents(text: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))


def _title_cut_short(cited: str, registered: str, raw_entry: str) -> bool:
    """Whether the citation prints the registered title only up to the middle of a phrase.

    A title that stops at a punctuation mark leaves out a subtitle, which is an
    accepted way of citing. A title the entry goes on printing was cut by Parse.
    The title key drops letters outside a-z: a title that has them is not compared.
    """
    cited, registered, raw_entry = map(_without_accents, (cited, registered, raw_entry))
    if any(char.isalpha() and not char.isascii() for char in cited + registered):
        return False
    left, right = _title_key(cited), _title_key(registered)
    if not left or not right.startswith(f"{left} "):
        return False
    rest = right[len(left):]
    if not any(char.isalpha() for char in rest):
        return False
    for mark in re.finditer(r"[^\w\s]|_", registered):
        printed = _title_key(registered[:mark.start()])
        if printed == left:
            return False
        if len(printed) > len(left):
            break
    entry = f" {_title_key(raw_entry)} "
    return f" {left} " in entry and f" {left} {rest.split()[0]} " not in entry


def _is_incomplete_title(fields: Mapping, reference: object, *, book: bool) -> bool:
    """Whether the title difference is only a title cut short, a minor error.

    A short title shares too few words with the registered one to be compared, so
    it is recorded as another title: it is still the same one, cut, when it keeps
    at least four words and every cited author and the year are the registered ones.
    One or two words more ("… II", "… a reply") may name a companion work instead.
    A book catalogue may add words of its own to a title.
    """
    title, authors, year = (_mapping(fields.get(name)) for name in ("title", "authors", "year"))
    cited, registered, reason = _text(title.get("cited")), _text(title.get("observed")), title.get("reason")
    if reason in {"title_mismatch", "bound_doi_title_conflict"}:
        # A record that does not say its author list is complete may still name them all.
        names = authors.get("cited"), authors.get("observed")
        same_authors = authors.get("status") == "match" or (
            authors.get("reason") == "author_list_scope_unqualified"
            and _author_count(names[0]) == _author_count(names[1]) > 0 and _leading_prefix(*names) is True)
        words = len(cited.split())
        comparable = (same_authors and year.get("status") == "match"
                      and words >= 4 and len(registered.split()) >= words + 3)
    else:
        comparable = reason == "title_comparison_inconclusive"
    return comparable and not book and _title_cut_short(
        cited, registered, _text(_mapping(reference).get("raw_entry")))


def _is_book(resolve: Mapping, reference: object) -> bool:
    work_type = _text(resolve.get("work_type")).casefold()
    return ("book" in work_type or "monograph" in work_type
            or resolve.get("via") in {"openlibrary", "googlebooks"}
            or _mapping(reference).get("source_kind") == "book_like")


def _field_assessment(
    integrity: Mapping, reference: object, *, book: bool,
) -> tuple[int, list[dict[str, Any]], bool]:
    """Return the field-derived level (1-4), one finding per non-match field and
    whether one of them names a minor error."""
    fields = integrity.get("fields")
    if not isinstance(fields, Mapping) or not fields:
        return VERIFIED_NOTES, [{"code": "fields_not_checked", "params": {}}], False
    level, findings, minor_error = VERIFIED, [], False
    for name, field in fields.items():
        field = _mapping(field)
        status, reason = field.get("status"), field.get("reason")
        if status == "match":
            continue
        values = {"field": _text(name), "cited": _text(field.get("cited")),
                  "registered": _text(field.get("observed"))}
        cls = discrepancy_class(_text(name), _text(status), reason if isinstance(reason, str) else None)
        truncated = (
            name == "authors" and field.get("cited") and field.get("observed")
            and _author_count(field.get("cited")) < _author_count(field.get("observed"))
            and ((status == "unverified" and reason == "author_list_count_difference")
                 or cls == INNOCUOUS)
        )
        # "A, B, et al.": the listed authors must lead the registered byline.
        open_list = (
            name == "authors" and status == "unverified" and reason == "author_list_open"
            and field.get("cited") and field.get("observed")
        )
        if open_list and _author_count(field.get("cited")) > _author_count(field.get("observed")):
            open_list = _leading_prefix(field.get("cited"), field.get("observed")) is False
        if name == "title" and _is_incomplete_title(fields, reference, book=book):
            level, code = max(level, VERIFIED_NOTES), "title_incomplete"
            values = {"cited": values["cited"], "registered": values["registered"]}
        elif status == "identity_conflict":
            level, code = max(level, IDENTIFIER_ERROR), "field_identity_conflict"
        elif truncated or open_list:
            # A bare count difference: the cited authors that lead the registered
            # byline in order are a legitimate abbreviation; a skipped or
            # reordered author is a field error to check. Names that cannot be
            # compared keep the neutral note (never imply they were checked).
            prefix = _leading_prefix(field.get("cited"), field.get("observed")) \
                if reason in _COMPARED_COUNT_REASONS else None
            level = max(level, FIELD_ERROR if prefix is False else VERIFIED_NOTES)
            code = ("authors_truncated" if reason not in _COMPARED_COUNT_REASONS
                    else "authors_count_differs" if prefix is None
                    else "authors_leading_prefix" if prefix else "authors_not_leading_prefix")
            values = {"cited": _author_count(field.get("cited")),
                      "registered": _author_count(field.get("observed"))}
        elif (status == "unverified" and (name, reason) in _CONTRADICTING_UNVERIFIED
              and (reason != "year_in_future" or _is_future_year_error(
                  reference, values["cited"][:4], values["registered"][:4]))):
            level, code = max(level, FIELD_ERROR), _CONTRADICTING_UNVERIFIED[(name, reason)]
        elif (name == "authors" and status == "mismatch" and reason == "authors_mismatch"
              and _only_spelling_variants(field.get("cited"), field.get("observed"))):
            level, code = max(level, VERIFIED_NOTES), "field_difference_innocuous"
        elif (cls == SUBSTANTIVE or (status == "mismatch" and cls is None)
              or (status == "unverified" and (name, reason) in _SUBSTANTIVE_UNVERIFIED)):
            level, code = max(level, FIELD_ERROR), "field_mismatch"
        elif status == "version_difference" and cls == INNOCUOUS:
            level, code = max(level, VERIFIED_NOTES), "field_version_difference"
        elif cls == INNOCUOUS or status == "unverified" and _declares_difference(
                name, reason, values["cited"], values["registered"], book=book):
            level, code = max(level, VERIFIED_NOTES), "field_difference_innocuous"
        elif status == "not_assessed":
            level, code = max(level, VERIFIED_NOTES), "field_not_assessed"
            values = {"field": _text(name)}
        elif status == "unverified":
            level, code = max(level, VERIFIED_NOTES), "field_unverified"
            values = {"field": _text(name)}
        else:  # unknown field status: fail closed as a field error
            level, code = max(level, FIELD_ERROR), "field_mismatch"
        minor_error |= code == "title_incomplete" or (
            code == "field_difference_innocuous" and reason in _MINOR_ERROR_REASONS and (
                name not in _COORDINATE_FIELDS
                or bool(_PLAIN_COORDINATES.fullmatch(f"{values['cited']}\n{values['registered']}"))))
        findings.append({"code": code, "params": values})
    return level, findings, minor_error


def _evidence_findings(
    concern: Mapping, review_labels: object,
) -> list[dict[str, Any]]:
    """Project the existing concern and review labels as informational notes."""
    findings = []
    if concern.get("level") == "high_fabrication_suspicion" and (
        concern.get("basis") == "same_resolver_complete_absence"
    ):
        findings.append({"code": "absent_from_complete_index", "params": {
            "resolver": _text(concern.get("resolver")), "journal": _text(concern.get("journal")),
        }})
    if concern.get("level") == "elevated_bibliographic_suspicion" and (
        concern.get("basis") == "completed_search_misses"
    ):
        findings.append({"code": "elevated_bibliographic_suspicion", "params": {
            "searches": [_text(item) for item in concern.get("providers") or ()],
        }})
    for label in review_labels if isinstance(review_labels, (list, tuple)) else ():
        label = _mapping(label)
        code = label.get("code")
        if code in {"not_found_after_completed_searches", "no_compatible_article_at_cited_coordinates"}:
            findings.append({"code": code, "params": {
                "searches": [_text(item) for item in label.get("providers") or ()],
            }})
        elif code == "incomplete_bibliographic_source":
            findings.append({"code": code, "params": {}})
        elif code == "author_list_discrepancy":
            findings.append({"code": "authors_missing_from_record", "params": {
                "authors": [_text(item) for item in label.get("missing_cited_authors") or ()],
            }})
        # hard_identifier_error is rendered from the refutations themselves.
    return findings


def _printed_only_as_date(raw_entry: str, title: str, year: str) -> bool:
    """Whether every occurrence of ``year`` in the entry stands where a date does.

    One occurrence elsewhere is enough to doubt it: "In: Roadmap 2050", a URL or
    DOI, "RFC-2030", "Tech. Rep. 2031", "77, 2034", "150:2034-2041".
    """
    title_start, _ = _title_span(raw_entry, title)
    occurrences = list(re.finditer(rf"(?<!\w){year}[a-z]?(?!\w)", raw_entry))
    for found in occurrences:
        before, after = raw_entry[:found.start()], raw_entry[found.end():]
        if (title_start > found.end() and _BEFORE_TITLE.search(before)
                and _GAP_BEFORE_TITLE.fullmatch(raw_entry, found.end(), title_start)):
            continue  # "Li, J. 2034. <title>"
        if _BEFORE_VOLUME.search(before) and _VOLUME_FOLLOWS.match(after):
            continue
        if (_BEFORE_DATE.search(before) and _AFTER_DATE.match(after)
                and not _NUMBERED_WORD.search(before)):
            continue
        return False
    return bool(occurrences)


def _prints_year_near(text: str, registered: str) -> bool:
    """Whether ``text`` prints the record's year, within one: online and print dates differ."""
    return any(abs(int(printed) - int(registered)) <= 1
               for printed in re.findall(r"(?<!\w)\d{4}(?!\w)", text))


def _is_future_year_error(reference: object, cited: str, registered: str) -> bool:
    """Whether the future year cited for a confirmed work is a wrong year.

    It may instead be a volume or report number, when the entry prints it
    elsewhere than as a date or dates the work with the record's year too, or
    belong to Nepal's calendar.
    """
    reference = _mapping(reference)
    raw_entry = _text(reference.get("raw_entry"))
    if registered.isdecimal():
        if cited.isdecimal() and int(cited) - int(registered) in _NEPAL_CALENDAR_GAPS:
            return False
        if _prints_year_near(_NOT_THE_DATE.sub(" ", _LOCATOR.sub(" ", raw_entry)), registered):
            return False
    return not raw_entry or _printed_only_as_date(raw_entry, _text(reference.get("title")), cited)


def _future_year_finding(resolve: Mapping, reference: object) -> dict[str, Any] | None:
    """The finding for a future cited year that a record of the same work contradicts, if any.

    The recorded advisory alone is not enough here: with no work confirmed, the
    "year" may be a title number ("Europe 2030") or belong to another calendar.
    So the best candidate must carry exactly the cited title, the cited first
    author and an earlier year, neither title may contain the cited year, and the
    entry must print it only as a date and not print the record's year as well
    (within one year: online and print dates differ).
    """
    fields = _mapping(_mapping(resolve.get("bibliographic_integrity")).get("fields"))
    year = _mapping(fields.get("year"))
    if year.get("status") != "unverified" or year.get("reason") != "year_in_future":
        return None
    match = _mapping(_mapping(resolve.get("evidence_profile")).get("metadata_match"))
    cited, registered = _text(year.get("cited"))[:4], _text(match.get("matched_year"))[:4]
    title, matched_title = _text(_mapping(reference).get("title")), _text(resolve.get("matched_title"))
    raw_entry = _text(_mapping(reference).get("raw_entry"))
    if (match.get("author_match") is not True or match.get("year_match") is not False
            or not (cited.isdecimal() and registered.isdecimal())
            or int(registered) >= int(cited)
            or int(cited) - int(registered) >= _OTHER_CALENDAR_GAP
            or cited in title or cited in matched_title
            or not title or not _titles_exactly_match(title, matched_title)
            or not _printed_only_as_date(raw_entry, title, cited)
            or _prints_year_near(_LOCATOR.sub(" ", raw_entry), registered)):
        return None
    return {"code": "year_in_future", "params": {
        "field": "year", "cited": cited, "registered": registered}}


def _is_person(name: str) -> bool:
    return len(name.split()) > 1 and not _GROUP_NAME.search(name) and not _NO_PERSON.search(name)


def _may_name(family: str, given: str, registered: str) -> bool:
    """Whether a registered name holds the cited surname and one cited initial, in any order."""
    words = (_normalized_author_text(registered) or "").split()
    surname = (_normalized_author_text(family) or "").split()
    if not surname or not set(surname) <= set(words):
        return False
    rest = [word for word in words if word not in surname]
    initials = [_normalized_author_text(letter) for letter in re.findall(r"[^\W\d_]", given)]
    return any(initial and word.startswith(initial) for initial in initials for word in rest)


def _last_author_finding(integrity: Mapping, reference: object) -> dict[str, Any] | None:
    """The finding for an abbreviated byline that closes with another author, if any.

    "A, B, … & X (year)" claims that X is the last author. Only the name printed
    between the ellipsis and the year is read, and only a name that certainly
    differs from the last registered person is reported.
    """
    authors = _mapping(_mapping(integrity.get("fields")).get("authors"))
    if authors.get("status") != "unverified" or authors.get("reason") not in _COMPARED_COUNT_REASONS:
        return None
    cited, registered = (
        [part.strip() for part in _text(authors.get(key)).split(";") if part.strip()]
        for key in ("cited", "observed"))
    raw_entry = _text(_mapping(reference).get("raw_entry"))
    if len(cited) >= len(registered) or not cited or raw_entry.count(cited[-1]) != 1:
        return None
    if _OPEN_RECORD_END.search(registered[-1]) or len(registered) == _CUT_BYLINE_LENGTH:
        return None  # the record itself does not say who the last author is
    if not _is_person(registered[-1]) and ("," in registered[-1] or not (
            _GROUP_NAME.search(registered[-1]) or _NO_PERSON.search(registered[-1]))):
        return None  # a surname alone, or one that is also a group word: person or group?
    closing = _CLOSING_AUTHOR.match(raw_entry, raw_entry.index(cited[-1]) + len(cited[-1]))
    people = [name for name in registered if _is_person(name)]
    if closing is None or not people:
        return None
    name, family = closing["name"].strip(), closing["family"].split()
    if (len(family) > 4 or family[0] == "In" or not family[-1][0].isupper()
            or _GROUP_NAME.search(name) or _NO_PERSON.search(name)):
        return None  # a group, an editor or a piece of title, not a closing author
    if (_may_name(closing["family"], closing["given"], people[-1])
            or _may_name(closing["family"], closing["given"], registered[-1])
            # an unknown two-word group ("Many Labs") may close the record after its last person
            or "," not in registered[-1] and _may_name(closing["family"], closing["given"], registered[-2])
            or _prefix_name_equivalent(name, registered[-1]) is not False
            or _prefix_name_equivalent(name, people[-1]) is not False
            or _given_name_variant(name, people[-1])):
        return None
    return {"code": "last_author_differs", "params": {"cited": name, "registered": people[-1]}}


def _cited_page_findings(resolve: Mapping) -> list[dict[str, Any]]:
    """What Resolve found when it opened the cited web address."""
    return [
        {"code": attempt["identity_basis"], "params": {"detail": _text(attempt.get("reason"))}}
        for attempt in resolve.get("attempts") or ()
        if isinstance(attempt, Mapping) and attempt.get("via") == CITED_PAGE
        and attempt.get("identity_basis") in CITED_PAGE_FINDINGS
    ][-1:]


def _web_title_finding(resolve: Mapping) -> str | None:
    """What the web search said of the title of a work no archive knows."""
    basis = [
        attempt.get("identity_basis") for attempt in resolve.get("attempts") or ()
        if isinstance(attempt, Mapping) and attempt.get("via") == WEB_TITLE_SEARCH
    ][-1:]
    return basis[0] if basis and basis[0] in (TITLE_NOT_ON_WEB, TITLE_ON_WEB) else None


def bibliographic_verdict(
    resolve: object, *, reference: object = None, concern: object = None, review_labels: object = (),
) -> dict[str, Any]:
    """Return ``{"level": 0-5, "code": str, "findings": [{code, params}]}``.

    ``reference`` is the parsed citation: authors or a venue it prints but
    Parse did not read were never compared, so they keep the row below green.
    """
    resolve = _mapping(resolve)
    tag = resolve.get("reference_status_tag")
    adjudication = _mapping(_mapping(resolve.get("evidence_profile")).get("bibliographic_adjudication"))
    findings = [*_refutation_findings(adjudication), *_evidence_findings(_mapping(concern), review_labels)]
    field_findings: list[dict[str, Any]] = []
    if resolve.get("retracted") is True:
        code = "retracted"
    elif tag == "suspected_fabricated":
        code = "suspected_fabricated"
    elif tag == "verified_with_identifier_error":
        code = "identifier_error_work_found"
    elif tag in _IDENTIFIER_ERROR_UNCONFIRMED_TAGS:
        code = "identifier_error_work_unconfirmed"
    elif tag == "confirmed_by_user_source":
        code = "confirmed_by_user_source"
    elif tag in {"verified", "weakly_verified"}:
        integrity = _mapping(resolve.get("bibliographic_integrity"))
        field_level, field_findings, minor_error = _field_assessment(
            integrity, reference, book=_is_book(resolve, reference))
        if last_author := _last_author_finding(integrity, reference):
            field_findings.append(last_author)  # a note: the list already keeps the row below green
            minor_error = True
        if integrity.get("fields"):  # otherwise every field is already reported unchecked
            unread = unread_cited_fields(reference, integrity.get("fields"))
            field_findings += [{"code": "field_not_assessed", "params": {"field": name}} for name in unread]
            field_level = max(field_level, VERIFIED_NOTES) if unread else field_level
        refuted_level = _refutation_level(adjudication)
        level = max(field_level, refuted_level)
        if refuted_level == IDENTIFIER_ERROR:
            code = "refuted_by_evidence"
        elif level == IDENTIFIER_ERROR:
            code = "bound_doi_title_conflict"
        elif level == FIELD_ERROR:
            code = "field_error"
        elif minor_error:
            code = "verified_minor_error"
        elif tag == "weakly_verified":
            code = "identified_without_identifier"
        elif level == VERIFIED and not findings:
            code = "verified"
        else:  # any note on a verified row keeps it below plain green
            code = "verified_fields_unchecked"
    elif adjudication.get("outcome") == "refuted" and adjudication.get("refutations"):
        code = "refuted_by_evidence"
    elif tag in _UNCONFIRMED_WORK_TAGS and (future_year := _future_year_finding(resolve, reference)):
        code, field_findings = "field_error", [future_year]
    else:  # weak_metadata_match, unverified*, and any unknown tag
        code = "not_verified"
    # A grey row names the secondary indexes too: the work may be in one of them.
    silent = silent_archives if code == "not_verified" else blocked_archives
    if code in _WORK_NOT_CONFIRMED and (archives := silent(resolve.get("attempts"))):
        findings.append({"code": "search_incomplete", "params": {"searches": archives}})
    elif code == "not_verified" and (seen := _web_title_finding(resolve)):
        # Missing from the archives alone is no error; missing from the web too is.
        if seen == TITLE_NOT_ON_WEB and tag in {"unverified", "weak_metadata_match"} and (
                every_archive_answered(resolve.get("attempts"))):
            code = "title_never_found"
        if seen == TITLE_ON_WEB or code == "title_never_found":
            findings.append({"code": seen, "params": {}})
    if code in {"not_verified", "title_never_found"} or resolve.get("via") == CITED_PAGE:
        findings += _cited_page_findings(resolve)
    if code == "not_verified" and any(
        isinstance(attempt, Mapping) and attempt.get("via") == "resolver_exception"
        for attempt in resolve.get("attempts") or ()
    ):
        findings.append({"code": "internal_error", "params": {}})
    return {"level": LEVEL_CODES[code], "code": code, "findings": [*field_findings, *findings]}
