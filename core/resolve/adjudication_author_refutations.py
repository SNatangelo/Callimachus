#!/usr/bin/env python3
# core/resolve/adjudication_author_refutations.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Selected-record author profiles and author refutation rules for bibliographic adjudication."""

from __future__ import annotations

from .matching.authors import (_anchored_metadata_author_conflict, _author_names_equivalent, _closed_bibtex_first_author_anchor, _first_author_key, _fold_author)
from typing import (Any)
import re
from .adjudication_doi import (_normalized_doi, _selected_result_doi, _source_doi_consistent)
from .book_catalog_confirmation import _cited_given_initial, _contains, _words
from .word_lists import word_list


def _crossref_attempt_doi_urls(attempt: dict[str, Any]) -> set[str]:
    values = set()
    for link in attempt.get("fulltext_links") or ():
        if not isinstance(link, dict):
            continue
        url = link.get("url")
        if not isinstance(url, str) or not re.match(
            r"^https?://(?:dx\.)?doi\.org/", url, re.IGNORECASE,
        ):
            continue
        value = _normalized_doi(url)
        if value:
            values.add(value)
    return values


def _selected_crossref_author_profile(
    ref: dict[str, Any], result: dict[str, Any],
    attempts: list[dict[str, Any]] | None, selected_doi: str,
) -> dict[str, Any] | None:
    """Bind a selected direct Crossref profile to the literal declared DOI."""
    if (
        result.get("status") != "resolved"
        or result.get("via") != "crossref"
        or _normalized_doi(ref.get("doi")) != selected_doi
        or _source_doi_consistent(ref) is not True
    ):
        return None
    selected_title = result.get("matched_title")
    selected_profile = result.get("metadata_match")
    if not isinstance(selected_title, str) or not selected_title.strip():
        return None
    if not isinstance(selected_profile, dict):
        return None
    bound_attempts = [
        attempt for attempt in attempts or ()
        if isinstance(attempt, dict)
        and attempt.get("via") == "crossref"
        and attempt.get("status") == "resolved"
        and _crossref_attempt_doi_urls(attempt) == {selected_doi}
    ]
    if len(bound_attempts) != 1:
        return None
    attempt = bound_attempts[0]
    if (
        attempt.get("doi")
        and _normalized_doi(attempt.get("doi")) != selected_doi
    ):
        return None
    if (
        attempt.get("matched_title") != selected_title
        or attempt.get("metadata_match") != selected_profile
    ):
        return None
    return selected_profile


def _selected_datacite_author_profile(
    ref: dict[str, Any], result: dict[str, Any],
    attempts: list[dict[str, Any]] | None, selected_doi: str,
) -> dict[str, Any] | None:
    """Return a proof-recomputed profile only after existing DataCite admission."""
    try:
        from .decision import (
            _DATACITE_NATIVE_DOI_VALIDATED_VIA,
            _datacite_native_doi_admission_is_valid,
            _datacite_native_doi_evidence,
        )
        from .providers import datacite as datacite_provider
    except ImportError:  # pragma: no cover - direct execution fallback
        from decision import (
            _DATACITE_NATIVE_DOI_VALIDATED_VIA,
            _datacite_native_doi_admission_is_valid,
            _datacite_native_doi_evidence,
        )
        import providers.datacite as datacite_provider

    identifier = result.get("resolved_identifier")
    if (
        result.get("status") != "resolved"
        or result.get("resolution_basis") != "metadata_search"
        or not isinstance(identifier, dict)
        or identifier.get("type") != "doi"
        or identifier.get("validated_via") != _DATACITE_NATIVE_DOI_VALIDATED_VIA
        or _normalized_doi(identifier.get("value")) != selected_doi
        or _selected_result_doi(result) != selected_doi
        or result.get("doi") and _normalized_doi(result.get("doi")) != selected_doi
    ):
        return None
    # This reuses the full admission revalidation, including native proof hash,
    # title/profile agreement, software-version checks, and preprint/unit guards.
    if not _datacite_native_doi_admission_is_valid(ref, result, attempts):
        return None
    proof_field = datacite_provider.DATACITE_NATIVE_DOI_PROOF_FIELD
    matched_attempts = [
        attempt for attempt in attempts or ()
        if isinstance(attempt, dict)
        and attempt.get("via") == "identifier_validation:datacite"
        and attempt.get("status") == "resolved"
        and attempt.get("identifier_type") == "doi"
        and _normalized_doi(attempt.get("identifier_value")) == selected_doi
        and proof_field in attempt
    ]
    if len(matched_attempts) != 1:
        return None
    attempt = matched_attempts[0]
    profile, native_title, _resource_type, issue = _datacite_native_doi_evidence(
        ref, selected_doi, attempt.get(proof_field),
    )
    selected_profile = result.get("metadata_match")
    if (
        issue is not None
        or not isinstance(profile, dict)
        or not isinstance(selected_profile, dict)
        or attempt.get("metadata_match") != profile
        or selected_profile != profile
        or attempt.get("matched_title") != native_title
        or re.sub(r"\s+", " ", str(result.get("matched_title") or "")).strip()
        != native_title
    ):
        return None
    return profile


def _anonymous_source_author(value: str) -> bool:
    folded = _fold_author(value)
    return bool(
        set(folded.split())
        & set(word_list("author_words", "hidden_author_words"))
        or folded in word_list("author_words", "hidden_author_names")
    )


def _openreview_link_note_id(url: object) -> str | None:
    if not isinstance(url, str):
        return None
    try:
        from urllib.parse import parse_qs, urlsplit

        parsed = urlsplit(url)
        query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    except (TypeError, ValueError):
        return None
    if (
        parsed.scheme != "https"
        or parsed.netloc != "openreview.net"
        or parsed.path not in {"/forum", "/pdf"}
        or parsed.fragment
        or set(query) != {"id"}
        or len(query["id"]) != 1
    ):
        return None
    note_id = query["id"][0]
    return note_id if re.fullmatch(r"[A-Za-z0-9_-]+", note_id) else None


def _selected_openreview_author_evidence(
    ref: dict[str, Any], result: dict[str, Any],
) -> dict[str, Any] | None:
    """Validate the selected first author against one canonical official note."""
    if result.get("status") != "resolved" or result.get("via") != "openreview_search":
        return None
    matched_title = result.get("matched_title")
    profile = result.get("metadata_match")
    matched_year = profile.get("matched_year") if isinstance(profile, dict) else None
    if (
        not isinstance(matched_title, str)
        or not matched_title.strip()
        or not isinstance(profile, dict)
        or type(matched_year) is not int
        or ref.get("year") is not None and profile.get("year_match") is not True
    ):
        return None

    contexts = []
    for link in result.get("fulltext_links") or ():
        if not isinstance(link, dict):
            continue
        context = link.get("identity_context")
        if not isinstance(context, dict) or context.get("provider") != "openreview_search":
            continue
        if context.get("canonical_host") is not True:
            continue
        identifiers = context.get("identifiers")
        if (
            not isinstance(identifiers, dict)
            or set(identifiers) != {"openreview_id"}
        ):
            return None
        note_id = identifiers.get("openreview_id")
        if (
            not isinstance(note_id, str)
            or re.fullmatch(r"[A-Za-z0-9_-]+", note_id) is None
            or _openreview_link_note_id(link.get("url")) != note_id
            or context.get("title") != matched_title
            or type(context.get("year")) is not int
            or context.get("year") != matched_year
        ):
            return None
        authors = context.get("authors")
        if (
            not isinstance(authors, list)
            or not authors
            or any(
                not isinstance(author, str)
                or not author.strip()
                or _anonymous_source_author(author)
                for author in authors
            )
        ):
            return None
        contexts.append((note_id, tuple(authors)))

    if not contexts or len(set(contexts)) != 1:
        return None
    source_author = contexts[0][1][0]
    source_key = _first_author_key(source_author)
    profile_author = profile.get("matched_first_author")
    if (
        not source_key
        or not isinstance(profile_author, str)
        or not profile_author.strip()
        or not _author_names_equivalent(
            _fold_author(source_key), _fold_author(profile_author),
        )
    ):
        return None
    return profile


def _author_refutation(
    profile: dict[str, Any], anchor: str, source_author: str | None,
    source: str, basis: str,
) -> dict[str, Any] | None:
    if not _anchored_metadata_author_conflict(profile, anchor, source_author):
        return None
    return {
        "kind": "author_mismatch", "field": "author",
        "cited_value": profile["cited_first_author"],
        "observed_value": profile["matched_first_author"],
        "source": source,
        "basis": basis,
    }


def _parse_attested_crossref_author_refutation(
    ref: dict[str, Any], result: dict[str, Any], attempts: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Use a literal BibTeX byline retained by Parse on the exact Crossref DOI path."""
    selected = _selected_result_doi(result)
    if not selected:
        return None
    profile = _selected_crossref_author_profile(ref, result, attempts, selected)
    if profile is None or profile.get("author_match") is not False:
        return None

    from core.parse.reference_readers import literal_bibtex_cited_authors, validate_parse
    from core.selected_metadata_receipt import validate_selected_metadata_receipt
    from .bibliographic_reconciliation import _bylines_are_clearly_disjoint, _has_explicit_et_al_marker
    from .matching.profiles import _crossref_first_author

    raw = ref["raw_entry"]
    title = ref.get("title")
    proof = ref.get("bibliographic_parse")
    cited = literal_bibtex_cited_authors(proof, raw)
    if (
        not cited or not validate_parse(proof, raw) or not isinstance(title, str) or not title
        or not raw[proof["cited_byline"]["end"] + 2:].startswith(title + ".")
        or any(_anonymous_source_author(name) for name in cited)
    ):
        return None
    anchor = _first_author_key(cited[0])
    if not anchor:
        return None
    # The final identity is projected after this check. Bind the receipt here
    # to the DOI and selected provider attempt already verified above.
    try:
        receipt = validate_selected_metadata_receipt(result.get("selected_metadata_receipt"))
    except (TypeError, ValueError):
        return None
    if (
        receipt is None or receipt["provider"] != "crossref"
        or receipt["record_identity"]["scheme"] != "doi"
        or _normalized_doi(receipt["record_identity"]["value"]) != selected
        or receipt["selected_title"] != result.get("matched_title")
    ):
        return None
    projection = receipt["author_projection"]
    observed = projection["records"]
    if (
        projection["source_field"] != "author"
        or not projection["source_array_present"] or not projection["order_preserved"]
        or not projection["projection_lossless"] or projection["source_item_count"] != len(observed)
        or observed != result.get("matched_author_records")
        or not all(person.get("given") and person.get("family") for person in observed)
        or profile.get("matched_first_author") != _crossref_first_author({"author": observed})
        or any(_anonymous_source_author(person["name"]) for person in observed)
        or _has_explicit_et_al_marker(observed)
        or not _bylines_are_clearly_disjoint(cited[:1], observed, reject_shared_possible_family=True)
    ):
        return None
    return _author_refutation(
        profile, anchor, cited[0], "crossref",
        "selected Crossref DOI record contradicts the first author attested by Parse",
    )


def _bound_validation_author_refutation(
    ref: dict[str, Any], result: dict[str, Any],
    attempts: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Refute only a source-bound first-author contradiction on the locked work."""
    raw = ref.get("raw_entry")
    if not isinstance(raw, str):
        return None
    bibtex_anchor = _closed_bibtex_first_author_anchor(raw)
    source_author = None
    if bibtex_anchor is not None:
        anchor, source_author = bibtex_anchor
    else:
        if re.match(r"\s*@\s*[A-Za-z][A-Za-z0-9_-]*\s*[({]", raw):
            return None
        try:
            from core.parse.parsing_common import _closed_source_author_head_end
        except ImportError:  # direct execution
            from parse.parsing_common import _closed_source_author_head_end
        end = _closed_source_author_head_end(raw)
        if end is None:
            return _parse_attested_crossref_author_refutation(ref, result, attempts)
        anchor = _first_author_key(raw[:end])
    if not anchor:
        return None
    selected = _selected_result_doi(result)
    identifier = result.get("resolved_identifier")
    if selected and (
        isinstance(identifier, dict)
        and identifier.get("type") == "doi"
        and _normalized_doi(identifier.get("value")) == selected
    ):
        for attempt in attempts or ():
            if (
                not isinstance(attempt, dict)
                or attempt.get("via") != "identifier_validation:crossref"
                or attempt.get("status") != "resolved"
                or attempt.get("identifier_type") != "doi"
                or _normalized_doi(attempt.get("identifier_value")) != selected
            ):
                continue
            match = attempt.get("metadata_match")
            if isinstance(match, dict):
                refutation = _author_refutation(
                    match, anchor, source_author,
                    "identifier_validation:crossref",
                    "identifier-bound validation contradicts the closed cited first author",
                )
                if refutation is not None:
                    return refutation

    if selected:
        profile = _selected_crossref_author_profile(ref, result, attempts, selected)
        if profile is not None:
            refutation = _author_refutation(
                profile, anchor, source_author, "crossref",
                "selected Crossref DOI record contradicts the closed cited first author",
            )
            if refutation is not None:
                return refutation

        profile = _selected_datacite_author_profile(ref, result, attempts, selected)
        if profile is not None:
            refutation = _author_refutation(
                profile, anchor, source_author, "identifier_validation:datacite",
                "identifier-bound validation contradicts the closed cited first author",
            )
            if refutation is not None:
                return refutation

    openreview = _selected_openreview_author_evidence(ref, result)
    if openreview is not None:
        refutation = _author_refutation(
            openreview, anchor, source_author, "openreview_search",
            "canonical OpenReview note contradicts the closed cited first author",
        )
        if refutation is not None:
            return refutation
    return None


def registered_with_names_swapped(
    ref: dict[str, Any], result: dict[str, Any], refutation: dict[str, Any],
    attempts: list[dict[str, Any]] | None = None,
) -> bool:
    """Whether the refuting family name is only the given name of the cited author.

    Crossref registers Wang Feng with "Feng" as the family name, against the cited
    "Wang, F.". The first author of the locked record must carry exactly the two
    names, and the entry must print the initial of the one it uses as given name.
    The record is the selected one or the Crossref record that confirmed its DOI.
    """
    def letters(name: object) -> str:
        return _fold_author(name).replace(" ", "")

    records = result.get("matched_author_records") or ()
    names = [records[0].get("name")] if records and isinstance(records[0], dict) else []
    selected = _selected_result_doi(result)
    names += [
        attempt["matched_authors"][0] for attempt in attempts or ()
        if selected and isinstance(attempt, dict)
        and attempt.get("via") == "identifier_validation:crossref"
        and attempt.get("status") == "resolved" and attempt.get("matched_authors")
        and _normalized_doi(attempt.get("identifier_value")) == selected
    ]
    family, given = letters(refutation["cited_value"]), letters(refutation["observed_value"])
    if not family or not given or not {family + given, given + family} & set(map(letters, names)):
        return False
    raw = str(ref.get("raw_entry") or "")
    bibtex = _closed_bibtex_first_author_anchor(raw)
    byline = bibtex[1] if bibtex is not None else raw
    surname = _words(refutation["cited_value"])
    initial = _cited_given_initial(byline, surname)
    if initial is None:
        # "Zeng Y. Options for ...", "Y. Zeng. Options ...": the first point or colon
        # after the surname of a single author closes the byline.
        ends = (match.start() for match in re.finditer(r"[.:]\s", byline))
        byline = next((byline[:end] for end in ends if _contains(_words(byline[:end]), surname)), "")
        if _words(byline)[-len(surname) - 1:] == [*surname, given]:
            return True  # "Zeng Yi. Options ...": both names in full
        initial = _cited_given_initial(byline, surname)
    return initial is not None and letters(initial) == given[0]
