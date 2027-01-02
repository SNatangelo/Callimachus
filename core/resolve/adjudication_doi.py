#!/usr/bin/env python3
# core/resolve/adjudication_doi.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DOI consistency, DOI recovery and same-work correction rules for bibliographic adjudication."""

from __future__ import annotations

from .matching.authors import (_fold_author)
from .retraction_signals import strip_title_marker
from typing import (Any)
import re
import unicodedata


def _source_doi_consistent(ref: dict) -> bool | None:
    """Distinguish an unchanged source DOI from a demonstrably different projection."""
    doi = _normalized_doi(ref.get("doi"))
    raw = ref.get("raw_entry")
    if not doi or not isinstance(raw, str):
        return None
    from core.parse.parsing_common import _rejoin_wrapped_doi, _rejoin_wrapped_doi_registrant
    from .service import _normalize_doi_value
    # Reuse the parser's bounded DOI formatting normalization. A newline after
    # a complete DOI is not, by itself, evidence that prose continues its suffix.
    raw = re.sub(r"\s*[–—-]\s*", "-", raw)
    raw = "".join(ch for ch in raw if unicodedata.category(ch) != "Cf")
    raw = _rejoin_wrapped_doi(_rejoin_wrapped_doi_registrant(raw))
    source_dois = {_normalized_doi(_normalize_doi_value(value.rstrip("’”"))) for value in
                   re.findall(r"10\.\d{4,9}/[^\s\"{}]+", raw, re.IGNORECASE)}
    if len(source_dois) > 1:
        return None
    return source_dois == {doi} if source_dois else None


def _has_bound_declared_doi_coordinate_proof(
    ref: dict, result: object, attempts: list[dict] | None,
) -> bool:
    if (
        not isinstance(result, dict)
        or result.get("status") != "resolved"
        or result.get("via") != "crossref"
    ):
        return False
    try:
        from .service import _bound_declared_coordinate_candidate
    except ImportError:  # direct execution
        from service import _bound_declared_coordinate_candidate
    return _bound_declared_coordinate_candidate(ref, result, attempts or []) is not None


def _arxiv_and_crossref_may_be_same_work(result: dict, context: dict, doi: str) -> bool:
    """An explicit native edition link rules out a different-work accusation."""
    if result.get("via") != "arxiv_search" or result.get("status") != "resolved":
        return False
    observation = result.get("_arxiv_selected_publication_context")
    if not isinstance(observation, dict):
        return False
    published_doi = observation.get("published_doi")
    if isinstance(published_doi, str) and published_doi.strip().casefold() == doi:
        return True
    from .providers.arxiv import _atom_id_from_entry_id
    from .sources import _arxiv_identifier, _arxiv_identifier_from_doi, _doi_url_value

    selected = _arxiv_identifier(_atom_id_from_entry_id(observation.get("entry_id")))
    if selected is None:
        return False

    relations = context.get("relations")
    if not isinstance(relations, dict):
        return False
    for relation in ("has-preprint", "is-preprint-of", "has-version", "is-version-of", "is-identical-to"):
        links = relations.get(relation)
        for link in links if isinstance(links, list) else ():
            if not isinstance(link, dict):
                continue
            identifier = link.get("id")
            kind = link.get("id-type")
            if kind == "doi":
                related = _arxiv_identifier_from_doi(identifier)
            elif kind == "uri":
                related = (
                    _arxiv_identifier(_atom_id_from_entry_id(identifier))
                    or _arxiv_identifier_from_doi(_doi_url_value(identifier))
                )
            elif kind == "arxiv":
                related = _arxiv_identifier(identifier)
            else:
                continue
            if related and related[0] == selected[0]:
                return True
    return False


# Registered works that contain other works: their title is printed as the
# container of a cited part, so seeing it in the entry does not name the part.
_CONTAINING_WORK_TYPES = frozenset({
    "book", "edited-book", "monograph", "reference-book", "book-set", "book-series",
    "proceedings", "proceedings-series", "report-series", "journal", "journal-issue",
    "journal-volume",
})


def _registered_title_printed_in_entry(
    raw: object, native_titles: list[str], work_type: object,
) -> bool:
    """Whether a distinctive registered title of a non-containing work occurs in the entry."""
    if not isinstance(work_type, str) or not work_type.strip():
        return False
    if work_type.strip().casefold() in _CONTAINING_WORK_TYPES:
        return False
    from .matching.titles import TITLE_MIN_TOKENS, _title_key, _title_pair_tokens
    haystack = f" {_title_key(raw if isinstance(raw, str) else '')} "
    for title in native_titles:
        key = _title_key(title)
        # A short registered title can occur in an unrelated citation by chance.
        distinctive, _ = _title_pair_tokens(title, title)
        if key and len(distinctive) >= TITLE_MIN_TOKENS and f" {key} " in haystack:
            return True
    return False


def _exact_crossref_native_titles(target: dict, doi: str) -> list[str]:
    """The exact declared-DOI Crossref record's own titles."""
    titles = [target.get("matched_title")]
    titles.extend(row.get("title") for row in target.get("matched_title_aliases") or ()
                  if isinstance(row, dict) and row.get("provider") == "crossref"
                  and _normalized_doi(row.get("provider_record_id")) == doi)
    return [title for title in titles if isinstance(title, str) and title.strip()]


def _crossref_container_names(target: dict, context: dict) -> list[object]:
    """Every name of the record's container: a result keeps only the abbreviated one."""
    names = [target.get("matched_venue"), target.get("matched_journal_abbrev")]
    for field in ("container-title", "short-container-title"):
        value = context["scoring_message"].get(field)
        names.extend(value if isinstance(value, list) else [value])
    return names


def _declared_doi_record_closes_entry(ref: dict, target: object) -> bool:
    """Whether the exact declared-DOI Crossref record explains the whole entry.

    A titleless citation has no title to compare; it is the declared DOI's
    work when its every word is that native record's own metadata, or all but
    one wrong issue or last page, which is then reported on that field.
    """
    doi = _normalized_doi(ref.get("doi"))
    if not doi or not isinstance(target, dict):
        return False
    context = target.get("_selected_crossref_title_context")
    if (
        target.get("via") not in {"crossref", "crossref+doi.org"}
        or target.get("work_type") != "journal-article"
        or not isinstance(context, dict) or context.get("provider") != "crossref"
        or _normalized_doi(context.get("record_id")) != doi
        or not isinstance(context.get("scoring_message"), dict)
        or _source_doi_consistent(ref) is not True
    ):
        return False
    from .matching.coordinates import _cited_coordinate_comparisons
    from .matching.entry_closure import entry_closed_by_record
    authors = context["scoring_message"].get("author")
    identifiers = target.get("identifiers") or {}
    record = {
        "authors": authors if isinstance(authors, list) else [],
        "year": target.get("matched_year"),
        "containers": _crossref_container_names(target, context),
        "volume": target.get("matched_volume"),
        "issue": target.get("matched_issue"),
        "page": target.get("matched_page"),
        "pmid": target.get("pmid") or identifiers.get("pmid"),
        "pmcid": target.get("pmcid") or identifiers.get("pmcid"),
    }
    if entry_closed_by_record(ref.get("raw_entry"), record):
        return True
    wrong = [row for row in _cited_coordinate_comparisons(ref, record) if row["status"] == "mismatch"]
    field = {"issue": "issue", "article_page_range": "page"}.get(wrong[0]["kind"]) if len(wrong) == 1 else None
    if field is None:
        return False
    cited, registered = (re.findall(r"\w+", str(value)) for value in (wrong[0]["cited_value"], record[field]))
    # A range may differ in its last page only.
    if field == "page" and not (len(cited) == len(registered) == 2 and cited[0] == registered[0]):
        return False
    return entry_closed_by_record(ref.get("raw_entry"), {**record, field: wrong[0]["cited_value"]})


# Registered books whose title a citation prints as the container of a part.
_BOOK_WORK_TYPES = frozenset({
    "book", "edited-book", "monograph", "reference-book", "book-set", "proceedings",
})


def _declared_book_doi_of_cited_part(ref: dict, target: object) -> str | None:
    """Whether the declared DOI is the registered book containing the cited part.

    A chapter is routinely cited with its book's DOI: the book's title is then
    printed in the entry as the container, apart from the cited title. Returns
    ``"corroborated"`` when every parsed author is one of the book's own
    authors, ``"uncorroborated"`` otherwise (an invented chapter can be put in
    a real book), and None when the record is not such a book.
    """
    doi = _normalized_doi(ref.get("doi"))
    raw, cited_title = ref.get("raw_entry"), ref.get("title")
    if (
        not doi or not isinstance(target, dict) or not isinstance(raw, str)
        or not isinstance(cited_title, str) or not cited_title.strip()
    ):
        return None
    work_type = target.get("work_type")
    context = target.get("_selected_crossref_title_context")
    if (
        not isinstance(work_type, str) or work_type.strip().casefold() not in _BOOK_WORK_TYPES
        or target.get("via") not in {"crossref", "crossref+doi.org"}
        or not isinstance(context, dict) or context.get("provider") != "crossref"
        or _normalized_doi(context.get("record_id")) != doi
        or not isinstance(context.get("scoring_message"), dict)
        or _source_doi_consistent(ref) is not True
    ):
        return None
    from .matching.authors import _author_names_equivalent, _fold_author
    from .matching.titles import TITLE_MIN_TOKENS, _title_key, _title_pair_tokens
    book_title = context.get("primary_title") or target.get("matched_title")
    if not isinstance(book_title, str):
        return None
    main_title = book_title.split(":", 1)[0]
    key = _title_key(main_title)
    distinctive, _ = _title_pair_tokens(main_title, main_title)
    if (
        not key or len(distinctive) < TITLE_MIN_TOKENS - 1
        or f" {key} " not in f" {_title_key(raw)} "
        # The book's title must be the container, not the cited title itself.
        or f" {key} " in f" {_title_key(cited_title)} "
    ):
        return None
    record_families = [
        _fold_author(row.get("family") or row.get("name"))
        for row in context["scoring_message"].get("author") or ()
        if isinstance(row, dict) and _fold_author(row.get("family") or row.get("name"))
    ]
    cited_families = _parsed_author_families(ref)
    if cited_families:
        corroborated = bool(record_families) and all(
            any(_author_names_equivalent(cited, registered) for registered in record_families)
            for cited in cited_families
        )
    else:
        corroborated = _entry_head_names_only_record_authors(
            raw, cited_title, context["scoring_message"].get("author") or (),
        )
    return "corroborated" if corroborated else "uncorroborated"


_ENTRY_HEAD_DATE_WORDS = frozenset({
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "in", "press", "nd",
    "forthcoming", "no", "date",
})


def _entry_head_names_only_record_authors(raw: str, cited_title: str, authors) -> bool:
    """Whether every name printed before the cited title is a record author.

    The parser leaves a chapter entry's author field empty, so the entry head
    is read instead: every word of two or more letters in it must be a family
    or given name of the book's registered authors, and at least one of them
    a registered family name: connectives or given names alone name no one.
    A date note in the year's parentheses ("2011, January", "in press") is
    no name and is allowed.
    """
    folded_start = raw.casefold().find(cited_title.casefold())
    # casefold() can lengthen a character ("ß" -> "ss"): map the folded
    # offset back to the raw string before slicing the entry head.
    start, folded = -1, 0
    if folded_start >= 0:
        for index, char in enumerate(raw):
            if folded >= folded_start:
                start = index
                break
            folded += len(char.casefold())
    allowed = {"and", "et", "al", "eds", "ed", "editor", "editors"}
    families: set[str] = set()
    for row in authors:
        if isinstance(row, dict):
            families.update(re.findall(r"[a-z]{2,}", _fold_author(row.get("family") or "")))
            for part in ("family", "given", "name"):
                allowed.update(re.findall(r"[a-z]+", _fold_author(row.get(part) or "")))
    head_text = raw[:start] if start > 0 else ""
    # Date words are admitted only after the head's first "(" (the year note):
    # before it, "March", "May" or "Press" is a surname.
    names_text, paren, year_note = head_text.partition("(")
    head = re.findall(r"[a-z]{2,}", _fold_author(names_text))
    note = re.findall(r"[a-z]{2,}", _fold_author(year_note)) if paren else []
    return (
        bool(head) and head[0] != "and" and bool(families.intersection(head))
        and all(word in allowed for word in head)
        and all(word in allowed or word in _ENTRY_HEAD_DATE_WORDS for word in note)
    )


_GROUP_NAME = re.compile(r"\b(?:Collaboration|Consortium|Team|Group)\b", re.IGNORECASE)

def _parsed_author_names(ref: dict) -> list[str]:
    from .matching.authors import _name_family
    names = [name for name in ref.get("authors") or () if isinstance(name, str)]
    if not names and isinstance(ref.get("first_author"), str):
        names = [ref["first_author"]]
    return [name for name in names if len(_name_family(name)) >= 2]


def _parsed_author_families(ref: dict) -> list[str]:
    from .matching.authors import _name_family
    names = _parsed_author_names(ref)
    return [family for family in map(_name_family, names) if len(family) >= 2]


def _declared_doi_record_contradicts_citation(ref: dict, target: object) -> bool:
    """Whether the exact declared-DOI Crossref record is demonstrably another work."""
    doi = _normalized_doi(ref.get("doi"))
    if (
        not doi or not isinstance(target, dict)
        or target.get("status") not in {"resolved", "identifier_mismatch"}
    ):
        return False
    context = target.get("_selected_crossref_title_context")
    if (
        target.get("via") not in {"crossref", "crossref+doi.org"}
        or not isinstance(context, dict) or context.get("provider") != "crossref"
        or _normalized_doi(context.get("record_id")) != doi
        or not isinstance(context.get("scoring_message"), dict)
        or _source_doi_consistent(ref) is not True
    ):
        return False
    # Finalization and adjudication must agree: a chapter cited with its own
    # book's DOI and an entry the record closes are never contradicted. A
    # printed registered title is no such shield: "<record title> in <topic>"
    # under invented authors and coordinates is still another work.
    if (
        _declared_book_doi_of_cited_part(ref, target) is not None
        or _declared_doi_record_closes_entry(ref, target)
    ):
        return False
    from .adjudication_declared_record import record_contradicts_citation
    record_titles = [context.get("primary_title"), target.get("matched_title")]
    record_titles.extend(row.get("title") for row in target.get("matched_title_aliases") or ()
                         if isinstance(row, dict))
    return record_contradicts_citation(
        ref,
        record_titles=record_titles,
        record_authors=context["scoring_message"].get("author") or (),
        record_year=target.get("matched_year"),
        containers=_crossref_container_names(target, context),
        volume=target.get("matched_volume"),
        issue=target.get("matched_issue"),
        page=target.get("matched_page"),
    )


def _declared_doi_other_work(
    ref: dict, result: dict, attempts: list[dict] | None = None,
) -> dict | None:
    """Find a native exact-DOI title contradiction grounded in the original text."""
    doi = _normalized_doi(ref.get("doi"))
    raw = ref.get("raw_entry")
    if not doi or not isinstance(ref.get("title"), str) or not ref["title"].strip():
        return None
    source_grounded = _source_doi_consistent(ref) is True
    alternate_relation_valid = False
    selected_identifier = result.get("resolved_identifier")
    if (
        isinstance(selected_identifier, dict)
        and selected_identifier.get("validated_via")
        == "datacite:publisher_linked_pdf_relation"
    ):
        from .evidence.published_edition import (
            publisher_linked_pdf_relation_admission_is_valid,
        )

        alternate_relation_valid = publisher_linked_pdf_relation_admission_is_valid(
            ref, result, attempts,
        )
    from .matching.authors import _genuine_author_conflict
    from .adjudication_declared_identifier import declared_doi_title_translated
    from .adjudication_declared_title import (
        declared_article_doi_cited_as_book as _declared_article_doi_cited_as_book,
    )
    from .matching.titles import _titles_exactly_match, title_flag, title_overlap
    from .evidence.title_language import written_in_another_script
    from .matching.entry_closure import _LINKS, entry_prints_no_title
    from .matching.generic_title_terms import shared_terms_are_generic
    arxiv_context = result.get("_arxiv_selected_publication_context")
    arxiv_selected = (
        result.get("status") == "resolved" and result.get("via") == "arxiv_search"
        and isinstance(arxiv_context, dict)
    )
    for target in [result, *(attempts or ())]:
        if not isinstance(target, dict) or target.get("status") not in {"resolved", "identifier_mismatch"}:
            continue
        if _has_bound_declared_doi_coordinate_proof(ref, target, attempts):
            continue
        native_titles = []
        context = target.get("_selected_crossref_title_context")
        if context is None and arxiv_selected and target is not result:
            context = target.get("_declared_crossref_title_context")
        exact_crossref = (
            target.get("via") in {"crossref", "crossref+doi.org"}
            and isinstance(context, dict) and context.get("provider") == "crossref"
            and _normalized_doi(context.get("record_id")) == doi
            and isinstance(context.get("scoring_message"), dict)
        )
        if exact_crossref and _declared_article_doi_cited_as_book(ref, target):
            # A book citation carrying a journal article's DOI names another work,
            # whatever its title overlap (chapter/book same
            # container cases are not journal-article records and never get here).
            titles = _exact_crossref_native_titles(target, doi)
            return {"title": titles[0] if titles else "",
                    "via": target.get("via"), "source_grounded": source_grounded}
        if exact_crossref:
            if _titles_exactly_match(ref["title"], context.get("primary_title")) and not (
                _declared_doi_record_contradicts_citation(ref, target)
            ):
                continue
            if target is not result and _arxiv_and_crossref_may_be_same_work(result, context, doi):
                continue
            # This private context is attached only by the exact-DOI adapter;
            # search candidates and enrichment identifiers are not bindings.
            native_titles = _exact_crossref_native_titles(target, doi)
        proof = target.get("_datacite_native_doi_proof")
        if proof is not None:
            if (
                alternate_relation_valid
                and target.get("via") == "identifier_validation:datacite"
                and _normalized_doi(target.get("identifier_value")) == doi
            ):
                # The preprint registration title mismatch remains a metadata
                # discrepancy. A fully revalidated publisher-linked PDF chain
                # proves it is the cited edition of this same registered work.
                continue
            from .providers.datacite import _native_doi_record_from_proof
            try:
                record = _native_doi_record_from_proof(proof, expected_doi=doi)
            except (ValueError, TypeError):
                continue
            titles = (record.get("attributes") or {}).get("titles") or []
            native_titles = [row.get("title") for row in titles if isinstance(row, dict)]
        native_titles = [value for value in native_titles if isinstance(value, str) and value.strip()]
        if _registered_title_printed_in_entry(raw, native_titles, target.get("work_type")) and not (
            exact_crossref and _declared_doi_record_contradicts_citation(ref, target)
        ):
            # The parsed title is garbled, not contradicting: the registered
            # title itself is printed in the citation that declares this DOI,
            # and neither its parsed authors nor its coordinates exclude it.
            continue
        if exact_crossref and (
            declared_doi_title_translated(ref, target)
            or written_in_another_script(_LINKS.sub(" ", str(raw or "")), native_titles, ref.get("year"),
                                         target.get("matched_year"))
        ):
            continue
        if exact_crossref and _declared_book_doi_of_cited_part(ref, target):
            # A chapter cited with its own book's DOI names the book as its
            # container; finalization decides whether it is corroborated.
            continue
        if exact_crossref and (
            _declared_doi_record_closes_entry(ref, target)
            or entry_prints_no_title(
                raw, _parsed_author_names(ref), _crossref_container_names(target, context),
                [target.get(f"matched_{field}") for field in ("year", "volume", "issue", "page")])
            and not _declared_doi_record_contradicts_citation(ref, target)
        ):
            # A titleless citation whose parsed "title" is its own container
            # or coordinates: the record explains every word of the entry, or
            # all but the authors, which alone never make it another work.
            continue
        flags = [
            "mismatch" if shared_terms_are_generic(value, ref["title"], ref["title"])
            and title_flag(title_overlap(value, ref["title"])) == "warn"
            else title_flag(title_overlap(value, ref["title"]))
            for value in native_titles
        ]
        other_work = bool(flags) and all(flag == "mismatch" for flag in flags)
        if not other_work and exact_crossref and native_titles:
            # Shared title words do not make the record the cited work when
            # the parsed authors or the cited coordinates contradict it.
            other_work = _declared_doi_record_contradicts_citation(ref, target)
        if (
            not other_work and exact_crossref and target is not result
            and flags and all(flag in {"warn", "mismatch"} for flag in flags)
            and arxiv_selected
            and _titles_exactly_match(ref["title"], result.get("matched_title"))
            and arxiv_context.get("author_match") is True
            and _genuine_author_conflict(target.get("metadata_match"), title_equivalent=False)
            and not any(_titles_exactly_match(ref["title"], title) for title in native_titles)
        ):
            # Shared title words alone are inconclusive. The selected preprint
            # corroborates the cited title and first author, whereas the exact
            # DOI record contradicts both and has no matching title alias.
            other_work = True
        if other_work:
            return {"title": native_titles[0], "via": target.get("via"),
                    "source_grounded": source_grounded}
    from .adjudication_declared_record import europepmc_doi_other_work
    substitute = europepmc_doi_other_work(ref, [result, *(attempts or ())]) if source_grounded else None
    return {**substitute, "source_grounded": True} if substitute else None


def _normalized_doi(value: object) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    return text.rstrip(".,;)")


def _doi_within_one_edit(declared: object, corrected: object) -> bool:
    """Whether two distinct DOIs share a registrant prefix and differ by one typo.

    One typo is a single substitution, insertion, deletion or adjacent
    transposition (optimal string alignment distance 1).
    """
    first = _normalized_doi(declared)
    second = _normalized_doi(corrected)
    if not first or not second or first == second:
        return False
    first_prefix, first_sep, _ = first.partition("/")
    second_prefix, second_sep, _ = second.partition("/")
    if not (first_sep and second_sep and first_prefix == second_prefix):
        return False
    if abs(len(first) - len(second)) > 1:
        return False
    if len(first) == len(second):
        diffs = [i for i, (a, b) in enumerate(zip(first, second)) if a != b]
        if len(diffs) == 1:
            return True
        return (
            len(diffs) == 2 and diffs[1] == diffs[0] + 1
            and first[diffs[0]] == second[diffs[1]]
            and first[diffs[1]] == second[diffs[0]]
        )
    shorter, longer = sorted((first, second), key=len)
    index = next(
        (i for i, (a, b) in enumerate(zip(shorter, longer)) if a != b), len(shorter),
    )
    return shorter[index:] == longer[index + 1:]


def _selected_result_doi(result: dict[str, Any]) -> str:
    """Return only a DOI carried by the selected candidate itself.

    ``result['identifiers']`` is intentionally excluded: enrichment copies its
    identifiers there, so reading it back would mistake one provider's assertion
    for independent corroboration.
    """
    direct = _normalized_doi(result.get("doi"))
    if direct:
        return direct
    for link in result.get("fulltext_links") or ():
        if not isinstance(link, dict):
            continue
        url = str(link.get("url") or "").strip()
        if re.match(r"^https?://(?:dx\.)?doi\.org/", url, flags=re.IGNORECASE):
            doi = _normalized_doi(url)
            if doi:
                return doi
    return ""


def _retraction_notice_free_title(candidate: dict) -> str | None:
    """Title of a retracted candidate without the publisher's retraction marker.

    Only a candidate whose own record says it is retracted qualifies, so an
    unretracted work whose title merely begins with the word is compared as is.
    """
    title = candidate.get("matched_title")
    if candidate.get("retracted") is not True or not isinstance(title, str):
        return None
    return strip_title_marker(title) or None


def _recovery_title_comparison(ref: dict, candidate: dict) -> tuple[Any, Any]:
    """Candidate title and cited-title score used by identifier recovery.

    A retracted candidate is compared without its registry notice prefix;
    every other candidate keeps its scored ``metadata_match`` title overlap.
    """
    notice_free = _retraction_notice_free_title(candidate)
    if notice_free is None:
        return candidate.get("matched_title"), (candidate.get("metadata_match") or {}).get("title_overlap")
    from .matching.titles import _title_match_score
    return notice_free, _title_match_score(ref.get("title"), notice_free)


def _doi_recovery_bibliography_matches(ref: dict, candidate: dict, *, require_complete: bool = True) -> bool:
    """Require comparison of every supplied bibliographic identity dimension."""
    from .matching.titles import _titles_exactly_match
    if any(ref.get(field) for field in ("publisher", "editors", "edition", "place", "series", "chapter")):
        return False
    for field in ("pmid", "arxiv_id", "isbn"):
        value = ref.get(field)
        if value and str(candidate.get(field) or "").casefold() != str(value).casefold():
            return False
    match = candidate.get("metadata_match") or {}
    # The registry prepends its retraction notice to the title of a retracted
    # work; the citation names the work, not the notice.
    matched_title, title_score = _recovery_title_comparison(ref, candidate)
    if (not ref.get("title") or not matched_title
            or match.get("author_match") is not True
            or not isinstance(title_score, (int, float))
            or title_score < 0.90
            or match.get("ordinal_conflict") or match.get("metadata_conflict")
            or candidate.get("ordinal_conflict") or candidate.get("metadata_conflict")):
        return False
    if require_complete and not _titles_exactly_match(ref.get("title"), matched_title):
        return False
    if ref.get("year") is not None and (
        match.get("year_match") is False or require_complete and match.get("year_match") is not True
    ):
        return False
    comparisons = match.get("coordinate_comparisons") or []
    if any(row.get("status") == "mismatch" or require_complete and row.get("status") != "match"
           for row in comparisons if isinstance(row, dict)):
        return False
    compared = {row.get("kind") for row in comparisons if isinstance(row, dict)}
    required = {row.get("kind") for row in ref.get("cited_coordinates") or () if isinstance(row, dict)}
    for field, kind in (("container_title", "container"), ("journal", "container"),
                        ("volume", "volume"), ("issue", "issue"),
                        ("page_range", "article_page_range"), ("pages", "article_page_range")):
        if ref.get(field):
            required.add(kind)
    if require_complete and not required <= compared:
        return False
    cited = ref.get("authors")
    if not isinstance(cited, list) or not cited:
        # A surname anchor does not preserve the supplied initials or coauthors.
        return False
    observed = candidate.get("matched_author_records")
    receipt = candidate.get("selected_metadata_receipt")
    if isinstance(receipt, dict) and receipt.get("provider") == "datacite":
        # The DataCite creators projection feeds reconciliation only; recovery
        # keeps reading the native proof (or nothing) exactly as before.
        observed = None
    if not observed and candidate.get("_datacite_native_doi_proof"):
        from .providers.datacite import _native_doi_record_from_proof
        selected = (candidate.get("resolved_identifier") or {}).get("value") or candidate.get("doi")
        try:
            record = _native_doi_record_from_proof(candidate["_datacite_native_doi_proof"],
                                                  expected_doi=_normalized_doi(selected))
        except (ValueError, TypeError):
            return False
        creators = (record.get("attributes") or {}).get("creators") or []
        observed = [{"family": row.get("familyName"), "given": row.get("givenName")}
                    for row in creators if isinstance(row, dict) and row.get("familyName")]
        if len(observed) != len(creators):
            candidate = dict(candidate)
            candidate["matched_authors"] = [row.get("name") for row in creators if isinstance(row, dict)]
            observed = None
    context = candidate.get("_selected_crossref_title_context") or {}
    if not observed and isinstance(context, dict):
        observed = (context.get("scoring_message") or {}).get("author")
    if not observed:
        observed = []
        for index, name in enumerate(candidate.get("matched_authors") or ()):
            words = _fold_author(name).split()
            family = _fold_author(match.get("matched_first_author")) if index == 0 else ""
            if not family and len(words) == 1:
                family = words[0]
            if family and words[-len(family.split()):] == family.split():
                observed.append({"family": family, "given": " ".join(words[:-len(family.split())])})
            elif len(words) == 1:
                observed.append({"family": words[0]})
            else:
                observed.append({"name": name})
    if not observed:
        return not require_complete
    if len(cited) != len(observed):
        return False
    incomplete = False
    for index, (source, target) in enumerate(zip(cited, observed)):
        if not isinstance(target, dict):
            return False
        family = _fold_author(target.get("family"))
        given = _fold_author(target.get("given"))
        if not family and target.get("name"):
            family = _fold_author(match.get("matched_first_author")) if index == 0 else ""
            name = _fold_author(target["name"])
            if family and name.endswith(" " + family):
                given = name[:-(len(family) + 1)]
            else:
                incomplete = True
                continue
        if isinstance(source, dict):
            source_family = _fold_author(source.get("family"))
            source_given = _fold_author(source.get("given"))
        else:
            value = str(source or "").strip()
            words = _fold_author(value).split()
            family_words = family.split()
            if not family_words:
                return False
            if "," in value:
                source_family, source_given = map(_fold_author, value.split(",", 1))
            elif words[:len(family_words)] == family_words:
                source_family = family
                source_given = " ".join(words[len(family_words):])
            elif words[-len(family_words):] == family_words:
                source_family = family
                source_given = " ".join(words[:-len(family_words)])
            else:
                return False
        if not family or family != source_family:
            return False
        if source_given:
            if not given:
                incomplete = True
                continue
            left, right = source_given.split(), given.split()
            if not right or len(left) != len(right):
                # Compact initials (AB) and spaced initials (A B) are equivalent.
                if not given or source_given.replace(" ", "") != "".join(word[0] for word in right):
                    return False
            elif any(a != b and not (a[0] == b[0] and (len(a) == 1 or len(b) == 1))
                     for a, b in zip(left, right)):
                return False
    return not (require_complete and incomplete)


def _independent_biomedical_identifier_corroboration(
    result: dict[str, Any],
    attempts: list[dict[str, Any]] | None,
) -> bool:
    """Lock a metadata candidate corroborated by DOI *and* PMID.

    This covers citations whose title contains a conservative abbreviation or
    typographical error: the selected catalogue record must already agree on
    author, year, and at least two editorial coordinates, then an independent
    PubMed/Europe PMC enrichment must return the selected DOI plus a PMID.
    """
    metadata_match = result.get("metadata_match")
    if not isinstance(metadata_match, dict):
        return False
    if (
        result.get("resolution_basis") != "metadata_search"
        or metadata_match.get("author_match") is not True
        or metadata_match.get("year_match") is not True
        or metadata_match.get("ordinal_conflict") is True
        or metadata_match.get("metadata_conflict") is True
        or (metadata_match.get("title_overlap") or 0) < 0.65
    ):
        return False
    coordinate_matches = sum(
        1
        for comparison in metadata_match.get("coordinate_comparisons") or ()
        if isinstance(comparison, dict) and comparison.get("status") == "match"
    )
    if coordinate_matches < 2:
        return False
    selected_doi = _selected_result_doi(result)
    if not selected_doi:
        return False
    return any(
        isinstance(attempt, dict)
        and attempt.get("enrichment_only") is True
        and attempt.get("status") == "resolved"
        and attempt.get("via") in {"europepmc", "pubmed"}
        and _normalized_doi(attempt.get("doi")) == selected_doi
        and bool(str(attempt.get("pmid") or "").strip())
        and bool(attempt.get("abstract"))
        for attempt in attempts or ()
    )


def _is_crossref_same_work_correction(result: dict[str, Any]) -> bool:
    resolved_identifier = result.get("resolved_identifier")
    return bool(
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == "crossref:unique_same_work_correction"
        and resolved_identifier.get("type") == "doi"
        and resolved_identifier.get("value")
    )
