# core/resolve/matching/coordinate_occupant.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether the unique occupant of cited coordinates contradicts the citation.

PubMed and Crossref coordinate occupancy conclude that another work occupies
the cited journal, year, volume and page only on a positive contradiction,
and that conclusion becomes a suspected fabrication.  The contradiction must
therefore come from what the citation itself states: a first author read
from a parsed author field, and a title the parser read as a title.  A word
guessed from the entry's head is no author, the journal printed where the
title was expected is no title, and a citation printing only the occupant's
main title (without its subtitle) does not name another work.  An occupant
title wholly enclosed in square brackets is PubMed's translation of a
non-English title, so it cannot by itself contradict the cited title; only an
author contradiction can then refute the citation.

A first author who differs never suffices on its own: a surname can be
mistyped, misread or listed out of order, so the title must clearly name
another work too (see ``occupant_relation``).

A citation whose first author and complete journal coordinates all match the
occupant, and whose title is a substantially overlapping variant of the
occupant's title, names that work with a title error: it is not an accusation
of another work (see ``occupant_relation``).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

from .authors import _fold_author, _name_may_be_registered
from .generic_title_terms import GENERIC_TITLE_TERMS
from .occupant_identity import first_authors_positively_equal, journals_positively_equal
from .titles import TITLE_MIN_TOKENS, _title_key, _title_pair_tokens, _titles_exactly_match

# Fraction of one title's distinctive words that must appear in the other
# (either direction) before an author- and coordinate-confirmed occupant is
# read as the cited work with a title error rather than another work.
# Calibration (179 labelled pairs, larger direction): other works at the
# cited coordinates score 0.00-0.60, same-work title errors 0.714 and above,
# so any value in (0.60, 0.714] separates them; 0.70 keeps 0.10 above the
# highest other work.  The costlier error is below it: a red verdict.
TITLE_VARIANT_MIN_OVERLAP = 0.70
# ``identity_basis`` of an occupancy attempt whose occupant is the cited work
# named with a title error.
TITLE_VARIANT_IDENTITY_BASIS = "coordinate_occupant_title_variant"
# Distinctive-word overlap, in both directions, at which a titled citation's
# title names the record occupying its cited coordinates for a certificate:
# the same distinctive words, in any order.  Calibration (smaller
# direction): same-work title errors score 0.375-0.833 and an invented title
# at the same coordinates 0.571, closer than any fractional cut can separate;
# 0.85 certified 105 of 144 HALLMARK near-miss fabrications (one word
# changed), 1.0 certifies 10 (article deletions, one plural).  A refused
# title is no accusation: occupancy still grades it (title variant from
# TITLE_VARIANT_MIN_OVERLAP).
SLOT_RECORD_MIN_TITLE_OVERLAP = 1.0
# ``identity_basis`` of an occupancy attempt whose occupant is compatible with
# the citation: the provider holds the cited work, so no other provider's
# occupant may be accused of being the only work there.  It identifies
# nothing by itself (the attempt stays unverified).
COMPATIBLE_OCCUPANT_IDENTITY_BASIS = "coordinate_occupant_cited_work"
# Every ``identity_basis`` an occupancy attempt may carry; each one blocks
# occupancy refutations from every provider.
OCCUPANCY_IDENTITY_BASES = frozenset({
    TITLE_VARIANT_IDENTITY_BASIS, COMPATIBLE_OCCUPANT_IDENTITY_BASIS,
})


def cited_work_held(attempts: object) -> bool:
    """Whether an occupancy attempt holds the cited work at the coordinates.

    Such a record, with the cited title or a title variant, contradicts every
    closed-world absence: no accusation and no elevated suspicion may then
    rest on the coordinates.
    """
    return any(
        isinstance(attempt, dict) and attempt.get("identity_basis") in OCCUPANCY_IDENTITY_BASES
        for attempt in attempts or ()
    )


# A digit, a dash and a further page: what makes a cited locator a range.
_PAGE_RANGE_SEPARATOR = re.compile(r"\d\s*[-\u2010-\u2015\u2212]\s*\w")


def cites_page_range(value: object) -> bool:
    """Whether a cited locator is a page range rather than a first page only.

    The accusation gate and every occupant's enclosure check read ranges the
    same way, so a shape one of them treats as a first page only never
    reaches an accusation through the other.
    """
    return bool(_PAGE_RANGE_SEPARATOR.search(str(value or "")))

# ``coordinate_finding`` values of an occupancy attempt.  None accuses or
# changes a tag.  A registered record whose page range encloses the cited
# pages without starting on them shares the coordinates; so does a record over
# the cited pages registered without the cited volume or issue, which could be
# the cited work itself.  An ISSN-scoped, complete year inventory with no
# record over the cited pages can still mean a wrong volume or page.
PAGES_INSIDE_OTHER_WORK_FINDING = "cited_pages_inside_other_work"
PAGES_IN_UNPLACED_RECORD_FINDING = "cited_pages_in_unplaced_record"
ABSENT_FROM_YEAR_INVENTORY_FINDING = "absent_from_complete_year_inventory"
# Findings showing the cited coordinates are shared: no occupant from any
# provider may then be accused of being the only work there.  The unplaced
# record has no review label of its own: it only withholds an accusation, and
# the attempt reason explains it.
SHARED_COORDINATE_FINDINGS = frozenset({
    PAGES_INSIDE_OTHER_WORK_FINDING, PAGES_IN_UNPLACED_RECORD_FINDING,
})
COORDINATE_FINDINGS = SHARED_COORDINATE_FINDINGS | {ABSENT_FROM_YEAR_INVENTORY_FINDING}


def coordinate_finding_consistent(attempt: dict) -> bool:
    """Whether an attempt's ``coordinate_finding`` is a known review-only finding.

    The provider contract and the attempt store both apply this rule: a
    finding names no work (no ``matched_title``, no ``identity_basis``) and
    sits only on an attempt that identified nothing; shared coordinates may
    also sit beside several occupants ("ambiguous").
    """
    finding = attempt.get("coordinate_finding")
    allowed_statuses = (
        {"unverified", "ambiguous"} if finding in SHARED_COORDINATE_FINDINGS
        else {"unverified"}
    )
    return (
        finding in COORDINATE_FINDINGS
        and attempt.get("status") in allowed_statuses
        and attempt.get("matched_title") is None
        and "identity_basis" not in attempt
    )

# A main title ends at a colon, a spaced hyphen or en dash, or an em dash.
_MAIN_TITLE_END_RE = re.compile(r":|\s[-\u2013]\s|\u2014")
_LEADING_ARTICLE_RE = re.compile(r"^(?:the|a|an) ")

# The cited locator must equal the occupant's, end page included.
_LOCATOR_KINDS = ("article_page_range", "elocator", "article_number", "article_locator")


def _parsed_first_author(ref: dict) -> str | None:
    # ``ay_surname`` is the entry-head key every reference carries, not an
    # author the parser read ("Hallmarks of cancer. ..." gives "hallmarks").
    authors = [name for name in ref.get("authors") or () if isinstance(name, str) and name.strip()]
    if authors:
        return authors[0]
    first = ref.get("first_author")
    return first if isinstance(first, str) and first.strip() else None


def _occupant_author_contradicts(ref: dict, profile: dict) -> bool:
    cited = _parsed_first_author(ref)
    matched = _fold_author(profile.get("matched_first_author"))
    return bool(
        profile.get("author_match") is False
        and cited and matched
        and not _name_may_be_registered(cited, [matched])
    )


def _cited_title_is_the_container(ref: dict, cited_title: str) -> bool:
    cited_key = _title_key(cited_title)
    return bool(cited_key) and any(
        isinstance(row, dict)
        and row.get("kind") == "container"
        and _title_key(row.get("normalized_value")) == cited_key
        for row in ref.get("cited_coordinates") or ()
    )


def _is_bracketed_translation(title: object) -> bool:
    if not isinstance(title, str):
        return False
    text = title.strip().rstrip(".").rstrip()
    if len(text) <= 2 or not text.startswith("[") or not text.endswith("]"):
        return False
    # The opening bracket must close only at the end: "[Value of [18F]FDG]"
    # is one bracketed title, "[Editorial] Some title [x]" is not.
    depth = 0
    for index, char in enumerate(text):
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth < 0 or (depth == 0 and index != len(text) - 1):
                return False
    return depth == 0


def _occupant_title_contradicts(
    ref: dict, profile: dict, occupant_title: object, raw_title_overlap: float | None,
) -> bool:
    cited_title = ref.get("title")
    overlap = profile.get("title_overlap")
    if (
        not isinstance(cited_title, str) or not cited_title.strip()
        or not isinstance(overlap, (int, float)) or overlap >= 0.50
    ):
        return False
    if (
        raw_title_overlap is not None and raw_title_overlap >= 0.85
        and profile.get("author_match") is True
    ):
        return False
    if _cited_title_is_the_container(ref, cited_title):
        return False
    if _is_bracketed_translation(occupant_title):
        # PubMed prints a translated title in brackets; the original-language
        # title cited here is not thereby another work.
        return False
    if isinstance(occupant_title, str) and ":" in occupant_title:
        if _titles_exactly_match(cited_title, occupant_title.split(":", 1)[0]):
            return False
    return True


def _article_free_key(text: str) -> str:
    # Fold diacritics first: ``_title_key`` drops accented letters entirely.
    folded = "".join(
        char for char in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(char)
    )
    return _LEADING_ARTICLE_RE.sub("", _title_key(folded))


def _same_title_form(cited_title: str, occupant_title: str) -> bool:
    """Whether two titles differ only by subtitle, truncation, a leading article,
    case, punctuation or diacritics."""
    cited_main = _MAIN_TITLE_END_RE.split(cited_title, maxsplit=1)[0]
    occupant_main = _MAIN_TITLE_END_RE.split(occupant_title, maxsplit=1)[0]
    # A subtitle may be missing or extra on one side; two different subtitles
    # under one main title are not thereby the same title.
    for cited, occupant in (
        (cited_title, occupant_title), (cited_title, occupant_main), (cited_main, occupant_title),
    ):
        cited_key = _article_free_key(cited)
        if _titles_exactly_match(cited, occupant) or (
            cited_key and cited_key == _article_free_key(occupant)
        ):
            return True
    # A truncated title is a word prefix of the complete one; the shorter must
    # still carry enough distinctive words not to be a generic opening.
    shorter, longer = sorted(
        (_article_free_key(cited_title), _article_free_key(occupant_title)), key=len,
    )
    return bool(
        shorter and longer.startswith(shorter + " ")
        and len(_title_pair_tokens(shorter, shorter)[0]) >= TITLE_MIN_TOKENS
    )


def cited_title_names_slot_record(cited_title: object, record_title: object) -> bool:
    """Whether a cited title names the record found at the cited coordinates.

    First author and coordinates identify a slot, not the cited work: a
    coordinate certificate for a titled citation also needs the cited title
    to name the slot's record, either in the same title form (see
    ``_same_title_form``), with the same MathML-visible text, or with the
    same distinctive words in both directions (``SLOT_RECORD_MIN_TITLE_OVERLAP``).
    Weaker agreement is not a certificate; coordinate occupancy grades it
    (title variant or another work).
    """
    from .titles_scoring import title_overlap

    if (
        not isinstance(cited_title, str) or not cited_title.strip()
        or not isinstance(record_title, str) or not record_title.strip()
    ):
        return False
    if _same_title_form(cited_title, record_title):
        return True
    from .titles_markup import _comparison_text_with_mathml

    # MathML splits a formula the citation writes as one word ("MnI2" is
    # "Mn", "I", "2"): the same visible characters are the same title.
    visible_record, has_mathml = _comparison_text_with_mathml(record_title)
    if has_mathml and _article_free_key(visible_record).replace(" ", "") == (
        _article_free_key(cited_title).replace(" ", "")
    ):
        return True
    return all(
        isinstance(score, (int, float)) and score >= SLOT_RECORD_MIN_TITLE_OVERLAP
        for score in (
            title_overlap(record_title, cited_title), title_overlap(cited_title, record_title),
        )
    )


def _coordinates_fully_match(
    ref: dict, profile: dict, *, parsed_author_required: bool = True,
) -> bool:
    """First author, year, journal, volume, cited locator and any issue all equal.

    ``parsed_author_required=False`` (only for downgrading a title-search match
    to unverified, never for an accusation) accepts the profile's author match
    when the parser read no first author to compare word for word.
    """
    if profile.get("author_match") is not True or profile.get("year_match") is not True:
        return False
    # The profile's author test is a substring test ("Rho" in "Rhodes"): a
    # positive identity needs the same family name, word for word.
    cited_author = _parsed_first_author(ref)
    if (cited_author is not None or parsed_author_required) and not (
        first_authors_positively_equal(cited_author, profile.get("matched_first_author"))
    ):
        return False
    comparisons: dict[str, list[dict]] = {}
    for item in profile.get("coordinate_comparisons") or ():
        if isinstance(item, dict) and isinstance(item.get("kind"), str):
            comparisons.setdefault(item["kind"], []).append(item)
    cited_kinds = {
        row.get("kind") for row in ref.get("cited_coordinates") or ()
        if isinstance(row, dict)
    }
    locators = [kind for kind in _LOCATOR_KINDS if kind in cited_kinds]
    required = ["volume", *locators[:1]]
    if "issue" in cited_kinds:
        required.append("issue")
    container = comparisons.get("container", ())
    # An abbreviated against a full journal name is "inconclusive", never a
    # match, but so are two journals sharing a word ("Intensive Care Med" and
    # "Critical Care Medicine"): only a word-by-word abbreviation is the same
    # journal.
    return bool(locators) and len(container) == 1 and (
        container[0].get("status") == "match"
        or container[0].get("status") == "inconclusive" and journals_positively_equal(
            container[0].get("cited_value"), container[0].get("matched_value"),
        )
    ) and all(
        len(comparisons.get(kind, ())) == 1 and comparisons[kind][0].get("status") == "match"
        for kind in required
    )


def _title_variant_overlap(
    cited_title: str, occupant_title: str,
    overlap: Callable[[object, object], float | None],
) -> float:
    scores = [
        score
        for score in (overlap(occupant_title, cited_title), overlap(cited_title, occupant_title))
        if isinstance(score, (int, float))
    ]
    return max(scores, default=0.0)


def occupant_contradicts_citation(
    ref: dict,
    profile: dict,
    occupant_title: object,
    raw_overlap: Callable[[object, object], float | None],
) -> bool:
    """Whether a coordinate occupant positively is another work than the cited one."""
    if _occupant_author_contradicts(ref, profile):
        return True
    raw_title_overlap = raw_overlap(occupant_title, ref.get("raw_entry"))
    return _occupant_title_contradicts(ref, profile, occupant_title, raw_title_overlap)


def _titles_share_no_word(cited_title: object, occupant_title: object) -> bool:
    if not isinstance(cited_title, str) or not isinstance(occupant_title, str):
        return False
    cited, occupant = _title_pair_tokens(cited_title, occupant_title)
    return bool(cited and occupant) and not cited & occupant


def may_be_same_title(
    cited_title: object, occupant_title: object,
    raw_overlap: Callable[[object, object], float | None],
) -> bool:
    """Whether two titles differ no more than one work's title and its variant do.

    A title too short to be scored may be a cut form of another that contains
    all its words, unless every paper of the field shares them ("lung cancer").
    """
    if not isinstance(cited_title, str) or not isinstance(occupant_title, str):
        return False
    if _same_title_form(cited_title, occupant_title) or (
        _title_variant_overlap(cited_title, occupant_title, raw_overlap)
        >= TITLE_VARIANT_MIN_OVERLAP
    ):
        return True
    cited, occupant = _title_pair_tokens(cited_title, occupant_title)
    shared = cited & occupant
    return bool(shared) and shared in (cited, occupant) and not shared <= GENERIC_TITLE_TERMS


def occupant_relation(
    ref: dict,
    profile: dict,
    occupant_title: object,
    raw_overlap: Callable[[object, object], float | None],
) -> str:
    """``record_relation``, where only a clearly different title accuses.

    An occupant graded ``"other_work"`` becomes a suspected fabrication.  A
    first author who differs or was not read is no such proof while the cited
    title is missing, does not contradict the occupant's, or may be a variant
    of it: the occupant is then ``"cited_work"``, which accuses nothing and
    identifies nothing.  Under a differing author, a title too short to be
    scored still names another work when the two share no distinctive word.
    """
    relation = record_relation(ref, profile, occupant_title, raw_overlap)
    if relation != "other_work":
        return relation
    if profile.get("title_overlap") is None and _titles_share_no_word(
        ref.get("title"), occupant_title,
    ):
        profile = {**profile, "title_overlap": 0.0}
    if (
        _occupant_title_contradicts(
            ref, profile, occupant_title, raw_overlap(occupant_title, ref.get("raw_entry")),
        )
        and not may_be_same_title(ref.get("title"), occupant_title, raw_overlap)
    ):
        return relation
    return "cited_work"


def record_relation(
    ref: dict,
    profile: dict,
    occupant_title: object,
    raw_overlap: Callable[[object, object], float | None],
) -> str:
    """Grade the record at the cited coordinates against the citation.

    ``"cited_work"``: nothing in the citation contradicts the occupant, or the
    first author and every cited coordinate match and the titles differ only by
    a missing or extra subtitle, truncation, a leading article, case,
    punctuation or diacritics.
    ``"title_variant"``: the first author and every cited coordinate match, and
    at least ``TITLE_VARIANT_MIN_OVERLAP`` of one title's distinctive words
    appear in the other: the cited work exists with a title error.
    ``"other_work"``: the author or the title contradicts the record, which
    therefore corroborates nothing; an accusation needs ``occupant_relation``.
    """
    if not occupant_contradicts_citation(ref, profile, occupant_title, raw_overlap):
        return "cited_work"
    cited_title = ref.get("title")
    if not (
        isinstance(cited_title, str) and isinstance(occupant_title, str)
        and not _occupant_author_contradicts(ref, profile)
        and _coordinates_fully_match(ref, profile)
    ):
        return "other_work"
    if _same_title_form(cited_title, occupant_title):
        return "cited_work"
    if _title_variant_overlap(cited_title, occupant_title, raw_overlap) >= TITLE_VARIANT_MIN_OVERLAP:
        return "title_variant"
    return "other_work"


def search_match_names_other_work(
    ref: dict,
    profile: object,
    matched_title: object,
    raw_overlap: Callable[[object, object], float | None],
) -> bool:
    """Whether a title-search match at the cited first author and coordinates is,
    by the graded title rule, another work than the cited one.

    Such a match is no corroboration of the citation: like a title mismatch it
    is left unverified, so coordinate occupancy (which also proves the occupant
    unique) decides whether another work occupies the cited coordinates.

    A citation whose first author the parser
    did not read takes the profile's author match for these coordinates, since
    the result is only left unverified.  The grading itself still needs the
    word-for-word author to read a differing title as a title error, so with no
    parsed author any title not of the same form is another work here.
    """
    return (
        isinstance(profile, dict)
        and _coordinates_fully_match(ref, profile, parsed_author_required=False)
        and record_relation(ref, profile, matched_title, raw_overlap) == "other_work"
    )


def search_match_held_without_author(
    ref: dict,
    profile: object,
    matched_title: object,
    raw_overlap: Callable[[object, object], float | None],
) -> bool:
    """Whether a title-search match at the cited coordinates would be the cited
    work or a title variant of it, had the parser read the first author.

    Such a match is left unverified, not
    yellow; and since its own record occupies the cited coordinates, no
    occupant there may be accused of being another work on the strength of
    the author the parser missed.
    """
    if not (
        isinstance(profile, dict) and _parsed_first_author(ref) is None
        and _coordinates_fully_match(ref, profile, parsed_author_required=False)
    ):
        return False
    return may_be_same_title(ref.get("title"), matched_title, raw_overlap)
