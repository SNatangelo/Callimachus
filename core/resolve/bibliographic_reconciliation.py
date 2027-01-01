# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Post-Resolve comparison of cited and selected bibliographic metadata."""

from __future__ import annotations

import re

from .matching.titles import (_titles_exactly_match)
from .sources import (_arxiv_citation_identifier_scope)
from core.selected_metadata_receipt import (selected_metadata_receipt_matches)
from typing import (Any)
from .biblio_field_flags import YEAR_IN_FUTURE, field_flags
from core.parse.authoryear_lexicon import entry_marked_unpublished, year_marked_unpublished
from .biblio_author_names import (  # noqa: F401
    _author_name_fields,
    _author_name_parts,
    _matches_with_middle_initial_omitted,
    _ambiguous_surname_initial_order,
    _author_name_equivalent,
)
from .biblio_author_count_rules import (
    _closed_byline_author_count_mismatch,
    _refuted_first_author,
)
from .biblio_authors_status import (  # noqa: F401
    _has_explicit_et_al_marker,
    _authors_status,
    _fully_spelled_author_parts,
    _one_alphabetic_character_edit,
    _one_character_author_list_difference,
)
from .biblio_bylines import (  # noqa: F401
    _closed_bibtex_byline,
    _rendered_bibtex_proceedings,
    _datacite_arxiv_byline,
    _possible_author_keys,
    _bylines_are_clearly_disjoint,
    _confirmed_disjoint_author_byline,
    _declared_doi_byline_discrepancy,
    _complete_selected_arxiv_byline,
    _declares_identifier_or_version,
)
from .biblio_companion import (  # noqa: F401
    _attested_author_order_field,
    _pmlr_companion_author_field,
    _published_edition_title_field,
    _bound_iclr_note_edition,
    _iclr_edition_year_field,
)
from .biblio_compare import (  # noqa: F401
    _coordinate_rows,
    _coordinate_status,
    _year_number,
    _year_refutation_matches,
    _year_status,
    _compare_field,
)
from .biblio_context import (  # noqa: F401
    _attested_container_values_match,
    _cited_part_of_declared_book,
    _declared_doi_title_disagrees,
    _provenance,
    _receipt_origin_via,
    _author_scope_reason,
    _field,
    _metadata_context,
    _eligible_context,
    _selected_identity_status,
    _identity_admitted,
    _cited_title_registered_for_same_work,
    _validated_title_discrepancy,
    _title_status,
)
from .biblio_omission import (  # noqa: F401
    _pmlr_publishers_match,
    _has_internal_author_omission,
    _simple_edition_coordinates,
    _crossref_internal_author_omission,
    _official_venue_key,
    _official_conference_author_field,
    _pmlr_internal_author_omission,
)
from .iclr_author_order import unconfirmed_order_field as _unconfirmed_order_field
from .biblio_values import (  # noqa: F401
    _FIELDS,
    _OBSERVED_KEYS,
    _ET_AL_MARKER,
    _PMLR_COMPANION_AUTHOR_OMISSION,
    _CORROBORATED_AUTHOR_OMISSION,
    _STATUS_PRECEDENCE,
    _replace_integrity_field,
    _string_value,
    _author_values,
    _author_comparison_items,
    _normalized_author_text,
    _cited_full_authors,
    _cited_leading_authors,
    _cited_values,
    _display,
    _normalize_identifier,
    _identity_parts,
    _selected_identity_value,
    _selected_value,
    _venue_variant_fields,
)


def reconcile_bibliographic_metadata(
    reference: dict, resolution: dict, *, pmlr_companion: dict | None = None,
    run_year: int | None = None,
) -> dict:
    """Compare asserted reference fields with the selected record and any bound publisher proof.

    The helper is pure. It uses selected metadata and validates provider
    evidence before comparing complete bylines or an ICLR publication year.
    ``run_year`` is the run's fixed clock for the cited-year advisory; without
    it no year is judged to lie in the future.
    """
    return _reconcile_bibliographic_metadata(
        reference, resolution, pmlr_companion=pmlr_companion, allow_omitted_middle_initial=True,
        run_year=run_year,
    )


def apply_year_in_future_advisory(report: Any, reference: Any, *, run_year: int | None) -> Any:
    """Mark a cited year at least two years after the run year as impossible.

    Only a year row that no record has settled is changed: unresolved
    references, records without a year, and years that could not be compared
    (an unqualified difference from the record year included). A qualified year
    mismatch, a match and the registered-DOI year observation already describe
    the year, so they are kept and never flagged twice. A year the entry marks
    as not yet published ("2028, in press") is an expected date, not flagged.
    """
    if run_year is None or not isinstance(report, dict):
        return report
    from .evidence.doi_venue_observation import YEAR_REASON as registered_doi_year_reason

    year = (report.get("fields") or {}).get("year")
    if (
        not isinstance(year, dict)
        or year.get("status") not in {"not_assessed", "unverified"}
        or year.get("reason") in {YEAR_IN_FUTURE, registered_doi_year_reason}
    ):
        return report
    # Its own reader: the comparison reader stops at 21xx, and "2917" is the plainest impossible year.
    cited = re.fullmatch(r"\s*(\d{4})(?:[-/]\d{1,2}(?:[-/]\d{1,2})?)?\s*", str(year.get("cited") or ""))
    if cited is None:
        return report
    cited_year = cited.group(1)
    if 1900 <= int(cited_year) - 543 <= run_year + 1:
        # A Buddhist-era year ("B.E. 2567" is 2024): a past year in another calendar.
        return report
    reference = reference if isinstance(reference, dict) else {}
    raw_entry = reference.get("raw_entry")
    raw_entry = raw_entry if isinstance(raw_entry, str) and raw_entry.strip() else None
    if raw_entry is not None and not _year_in_date_slot(raw_entry, reference.get("title"), cited_year):
        # "the 2030 Agenda for ...": the generic reader took a title number as the year.
        return report
    in_press = year_marked_unpublished(raw_entry, int(cited_year)) or _unpublished_outside_title(
        raw_entry, reference, int(cited_year),
    )
    if YEAR_IN_FUTURE not in field_flags(
        cited_year=int(cited_year), in_press=in_press, authors=None,
        authors_field_status=None, run_year=run_year,
    ):
        return report
    return _replace_integrity_field(
        report, "year", {**year, "status": "unverified", "reason": YEAR_IN_FUTURE},
    )


def _unpublished_outside_title(raw_entry: str | None, reference: dict, year: int) -> bool:
    """A not-yet-published phrase anywhere in the entry outside its parsed title
    ("Journal. In press.", "To appear in Journal, 2028.", a BibTeX note or pubstate),
    or in a parsed note, status or venue field. An entry whose parsed title is not
    found in it (BibTeX braces, LaTeX) is searched whole: a phrase that might
    belong to the title then spares the year, the fail-closed reading."""
    texts = [reference.get(key) for key in ("note", "pubstate", "journal", "booktitle", "venue")]
    if raw_entry is not None:
        start, end = _title_span(raw_entry, reference.get("title"))
        texts.append(raw_entry[:start] + " " + raw_entry[end:] if start >= 0 else raw_entry)
    return any(isinstance(text, str) and entry_marked_unpublished(text, year) for text in texts)


# A month or season standing after a year ("2105 Jan;", "2099 gen;", "2099 sett;", "2099 Spring"):
# English, Italian, French and German forms. The French "mars" only in lower case: "Mars" is the planet.
_MONTH = (
    r"jan(?:uary?)?|feb(?:ruary?)?|mar(?:ch)?|apr(?:il)?|may|jun[ei]?|jul[iy]?|aug(?:ust)?"
    r"|sept?(?:ember|embre)?|oct(?:ober|obre)?|nov(?:ember)?|dec(?:ember)?|gen(?:naio)?|febbraio|marzo"
    r"|aprile|mag(?:gio)?|giu(?:gno)?|lug(?:lio)?|ago(?:sto)?|sett?(?:embre)?|ott(?:obre)?|novembre"
    r"|dic(?:embre)?|janv(?:ier)?|f[ée]vr?(?:ier)?|(?-i:mars)|avr(?:il)?|mai|juin|juil(?:l|let)?|ao[uû]t"
    r"|d[ée]c(?:embre)?|j[äa]n(?:ner)?|m[äa]rz?|okt(?:ober)?|dez(?:ember)?"
)
_SEASON = r"spring|summer|autumn|fall|winter|primavera|estate|autunno|inverno"
_DATE_WORD = re.compile(rf"{_MONTH}|{_SEASON}", re.IGNORECASE)
# A bibliographic word or identifier label standing after a year ("2099 vol. 34", "ICML 2099 pp. 1",
# "2099 Suppl 1;", "2099 Bd. 34 S. 100", "2099 PMID: 123").
_LOCATOR_WORD = re.compile(
    r"vol(?:ume)?|nr?|no|pp?|pag|suppl|fasc|issue|edn?|epub|cited|accessed|available"
    r"|bd|jg|heft|h|s|doi|pmid|pmcid|arxiv|isbn|issn",
    re.IGNORECASE,
)
# The word a date or locator word may run on into ("Epub ahead", "Available from", "Accessed
# January", "vol XII", "Heft III", "Suppl A", "arXiv preprint"): any other next word makes the
# pair prose ("the 2028 Summer Olympics", "in 2030 may fall short", "the 2030 available evidence").
_ROMAN = r"(?=[mdclxvi])m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
_MONTH_AFTER = re.compile(rf"on|{_DATE_WORD.pattern}", re.IGNORECASE)
_CONTINUATION = {
    "epub": re.compile(rf"ahead|{_MONTH_AFTER.pattern}", re.IGNORECASE),
    "accessed": _MONTH_AFTER,
    "cited": _MONTH_AFTER,
    "available": re.compile(r"from|at|online", re.IGNORECASE),
    "arxiv": re.compile(r"preprint|e|eprints?", re.IGNORECASE),
    "suppl": re.compile(rf"{_ROMAN}|(?-i:[A-Z])", re.IGNORECASE),
    **{word: re.compile(_ROMAN, re.IGNORECASE) for word in (
        "vol", "volume", "n", "nr", "no", "p", "pp", "pag", "fasc", "issue", "bd", "jg", "heft", "h", "s",
    )},
}
# A locator word that may follow a month or another locator word ("2099 Spring vol 3"): the
# numbering words; an English one ("no", "issue", "s") only before a number ("2099 Spring no. 2",
# "2099 May issue 5"), never before prose ("may no child", "no issue will").
_FOLLOWING_LOCATOR = re.compile(
    r"vol(?:ume)?|nr|pp|pag|suppl|fasc|bd|jg|heft|doi|pmid|pmcid|isbn|issn", re.IGNORECASE,
)
# After a month: a second month closing the date ("2099 Jul Aug;34(7)", never a season: "may fall
# short"), or a dating word ("2099 Jan Epub ahead of print", "2099 Dec arXiv:2101.00001").
_MONTH_THEN = re.compile(r"epub|cited|accessed|available|arxiv", re.IGNORECASE)
_SECOND_MONTH = re.compile(_MONTH, re.IGNORECASE)
# A URL or DOI: a number inside one ("vision2030.gov.sa", "10.1787/energy-2050") is no date.
# It ends at a BibTeX brace or quote, so a field glued to it ("doi={...},year={2099}") stays.
_LOCATOR = re.compile(r'(?:https?://|www\.|doi:\s*|\b10\.\d{4,9}/)[^\s{}"<>]*', re.IGNORECASE)
_WORD_AFTER_YEAR = re.compile(r"\s*(?::\s*)?([^\W\d_]+)(?:\s+([^\W\d_]+)(\.?\s*\d)?(\s*(?:[;:,(]|\Z))?)?")
_GAP_BEFORE_TITLE = re.compile(r"\s*(?:[:.,]\s*)?")


def _is_date_word(word: str, following: str | None, numbered: bool, closed: bool) -> bool:
    """Whether a word after a year makes it a date: a month or locator word not running on into prose.

    ``numbered``: a number follows ``following``; ``closed``: a number, a mark (";:,(") or the end.
    """
    if not (_DATE_WORD.fullmatch(word) or _LOCATOR_WORD.fullmatch(word)):
        return False
    if following is None or _FOLLOWING_LOCATOR.fullmatch(following):
        return True
    if numbered and _LOCATOR_WORD.fullmatch(following):
        return True
    if _DATE_WORD.fullmatch(word) and (
        _MONTH_THEN.fullmatch(following) or (closed and _SECOND_MONTH.fullmatch(following))
    ):
        return True
    continuation = _CONTINUATION.get(word.casefold())
    return continuation is not None and continuation.fullmatch(following) is not None


def _title_span(raw_entry: str, title: object) -> tuple[int, int]:
    """The title's span in the entry, read across line wraps (the parser collapses their whitespace).

    Whitespace runs are collapsed with a map back to the entry, so the search is a
    plain substring search: (-1, -1) when the title is not there.
    """
    wanted = " ".join(title.split()) if isinstance(title, str) else ""
    if not wanted:
        return -1, -1
    collapsed, offsets = [], []
    for index, char in enumerate(raw_entry):
        if char.isspace():
            if collapsed and collapsed[-1] == " ":
                continue
            char = " "
        collapsed.append(char)
        offsets.append(index)
    at = "".join(collapsed).find(wanted)
    return (offsets[at], offsets[at + len(wanted) - 1] + 1) if at >= 0 else (-1, -1)


def _year_in_date_slot(raw_entry: str, title: object, year: str) -> bool:
    """True when ``year`` stands as a date somewhere outside the parsed title.

    An occurrence is no date when it is inside the parsed title, inside a URL or
    DOI, or runs on into prose ("the 2030 Agenda for", "Vision 2030 for a", "by
    2050: a roadmap", "the 2028 Summer Olympics") without an opening bracket
    before it. Any other occurrence is a date: "(2105: a reprint)", "(2105).",
    "2105 Jan;", "2099: 34:", "2099 34(12)", "2099 [cited", "year = {2099},",
    "2099 vol. 34", "2099 Epub ahead of print", and a year right before the
    located title ("Colombo, L., 2099: <title>"). The title is located across
    line wraps: the parser collapses their whitespace.
    """
    masked = _LOCATOR.sub(lambda match: " " * len(match.group()), raw_entry)
    start, end = _title_span(raw_entry, title)
    for match in re.finditer(rf"(?<!\w){year}[a-z]?(?!\w)", masked):
        if start <= match.start() < end:
            continue
        if start >= match.end() and _GAP_BEFORE_TITLE.fullmatch(masked, match.end(), start):
            return True
        if masked[match.start() - 1:match.start()] in ("(", "["):
            return True
        word = _WORD_AFTER_YEAR.match(masked, match.end())
        if word is None or _is_date_word(
            word.group(1), word.group(2), word.group(3) is not None, word.group(3, 4) != (None, None),
        ):
            return True
    return False


def _reconcile_bibliographic_metadata(
    reference: dict, resolution: dict, *, pmlr_companion: dict | None,
    allow_omitted_middle_initial: bool, run_year: int | None = None,
) -> dict:
    reference = reference if isinstance(reference, dict) else {}
    resolution = resolution if isinstance(resolution, dict) else {}
    profile = resolution.get("evidence_profile")
    adjudication = profile.get("bibliographic_adjudication") if isinstance(profile, dict) else None
    source_identity = (
        _string_value(adjudication.get("identity_status"))
        if isinstance(adjudication, dict) else None
    )
    source_identity_state = _string_value(resolution.get("identity_state"))
    resolution_basis = _string_value(resolution.get("resolution_basis"))
    context = _eligible_context(resolution)
    receipt = selected_metadata_receipt_matches(resolution)
    cited_values = _cited_values(reference)
    fields: dict[str, dict[str, Any]] = {}
    coordinate_rows = _coordinate_rows(reference, resolution)
    identity_scheme, identity_value = _identity_parts(resolution)
    selected_doi = _normalize_identifier("doi", identity_value) if (
        identity_scheme and identity_scheme.casefold() == "doi"
        and isinstance(resolution.get("identity"), dict)
        and resolution["identity"].get("is_strong") is True
    ) else None
    bound_doi = bool(selected_doi)
    identity_admitted = _identity_admitted(resolution)
    title_discrepancy = _validated_title_discrepancy(reference, resolution)
    cited_title = _display(reference.get("title"), "title")
    selected_title = _string_value(resolution.get("matched_title"))
    work_coherent = bool(
        cited_title and selected_title
        and _titles_exactly_match(cited_title, selected_title)
    )
    first_author_only = (
        not _author_values(_cited_full_authors(reference))
        and _display(reference.get("first_author"), "authors") is not None
    )
    leading_authors = _cited_leading_authors(reference) if first_author_only else None
    if leading_authors is not None:
        cited_values["authors"] = leading_authors

    for field in _FIELDS:
        cited = cited_values.get(field)
        asserted_value = _display(cited, field)
        observed, metadata_field = _selected_value(
            field, reference, resolution, receipt=receipt,
        )
        observed_value = _display(observed, field)
        if asserted_value is None:
            refuted = _refuted_first_author(adjudication) if field == "authors" and context else None
            if refuted is not None:
                # Parse read no authors, yet the adjudication refuted the cited first
                # author: the row records that scope instead of leaving it out.
                fields[field] = _field(
                    refuted[0], refuted[1], "unverified", "author_list_scope_unqualified",
                    resolution, None, receipt,
                )
            continue
        if not context:
            fields[field] = _field(
                asserted_value, None, "not_assessed", "no_selected_metadata",
                resolution, None, receipt,
            )
            continue
        author_scope_reason = (
            _author_scope_reason(resolution, metadata_field, receipt)
            if field == "authors"
            and (
                observed_value is not None
                or resolution.get("selected_metadata_receipt") is not None
            )
            else None
        )
        if field == "authors" and author_scope_reason and (
            observed_value is not None
            or author_scope_reason in {
                "author_list_scope_unqualified", "author_projection_lossy",
                "author_projection_order_unpreserved", "author_projection_receipt_stale",
            }
        ):
            status, reason = "unverified", author_scope_reason
        elif (
            field == "venue"
            and observed_value is None
            and (
                resolution.get("matched_journal_abbrev")
                or resolution.get("matched_booktitle")
                or (
                    resolution.get("selected_metadata_receipt") is not None
                    and receipt is None
                )
            )
        ):
            status = "unverified"
            reason = (
                "venue_variant_receipt_stale"
                if resolution.get("selected_metadata_receipt") is not None
                else "venue_alias_unattested"
            )
        else:
            status, reason = _compare_field(
                field, cited, observed, resolution,
                coordinate_rows=coordinate_rows,
                bound_doi=bound_doi,
                identity_admitted=identity_admitted,
                title_discrepancy=title_discrepancy,
                raw_entry=_string_value(reference.get("raw_entry")),
                entry_venues=tuple(
                    value for key in ("journal", "booktitle", "venue", "publisher")
                    if (value := _string_value(reference.get(key)))
                ),
                first_author_only=first_author_only,
                work_coherent=work_coherent,
                allow_omitted_middle_initial=allow_omitted_middle_initial,
                venue_alias_attested=(
                    field == "venue"
                    and receipt is not None
                    and metadata_field in {"matched_journal_abbrev", "matched_booktitle"}
                    and metadata_field in _venue_variant_fields(reference)
                    and _attested_container_values_match(reference, receipt)
                ),
            )
            if (
                field == "title" and status in {"identity_conflict", "mismatch"}
                and _cited_title_registered_for_same_work(reference, resolution, cited_title)
            ):
                status, reason = "unverified", "title_translation_possible"
            if field == "authors" and leading_authors is not None and observed_value is not None:
                # "A, B, et al.": the verdict checks the authors that are listed.
                status, reason = "unverified", "author_list_open"
        if (
            field == "authors" and status == "mismatch" and reason == "authors_mismatch"
            and _one_character_author_list_difference(cited, observed)
            and context and resolution.get("status") == "resolved"
            and source_identity == "identified"
            and isinstance(adjudication, dict)
            and adjudication.get("outcome") == "identified"
            and adjudication.get("check_status") == "complete"
            and adjudication.get("refutations") == []
            and identity_admitted and work_coherent
            and author_scope_reason is None and receipt is not None
            and selected_doi is not None
            and _normalize_identifier("doi", reference.get("doi")) == selected_doi
            and receipt["record_identity"]["scheme"] == "doi"
            and _normalize_identifier("doi", receipt["record_identity"]["value"]) == selected_doi
            and resolution.get("work_type") in {"journal-article", "proceedings-article"}
        ):
            metadata_match = profile.get("metadata_match") if isinstance(profile, dict) else None
            cited_year = _year_number(cited_values.get("year"))
            selected_year = _year_number(resolution.get("matched_year"))
            profile_year = (
                _year_number(metadata_match.get("matched_year"))
                if isinstance(metadata_match, dict) else None
            )
            profile_has_year = (
                isinstance(metadata_match, dict) and metadata_match.get("matched_year") is not None
            )
            year_anchor = bool(
                cited_year
                and (
                    selected_year == cited_year
                    or (
                        selected_year is None
                        and profile_year == cited_year
                        and isinstance(metadata_match, dict)
                        and metadata_match.get("year_match") is True
                    )
                )
            )
            year_conflict = bool(
                selected_year is not None and selected_year != cited_year
                or profile_has_year and (
                    profile_year != cited_year
                    or metadata_match.get("year_match") is not True
                )
                or isinstance(metadata_match, dict) and (
                    metadata_match.get("year_match") is False
                    or metadata_match.get("year_mismatch_plausible") is True
                )
                or (
                    _year_number(resolution.get("publication_date")) is not None
                    and _year_number(resolution.get("publication_date")) != cited_year
                )
            )
            version_declared = any(
                _string_value(reference.get(version_field)) is not None
                for version_field in ("version", "edition", "arxiv_version", "cited_version")
            )
            structured_arxiv, textual_arxiv = _arxiv_citation_identifier_scope(reference)
            versioned_arxiv_citation = any(
                version is not None
                for _identifier, version in structured_arxiv.union(textual_arxiv)
            )
            if year_anchor and not year_conflict and not version_declared and not versioned_arxiv_citation:
                status, reason = "unverified", "authors_possible_single_character_typo"
        if (
            field == "title" and reason == "title_comparison_inconclusive" and identity_admitted
            and _declared_doi_title_disagrees(
                reference, resolution, selected_doi, asserted_value, observed_value,
            )
        ):
            # The author, venue and coordinates may all agree with the DOI: a wrong
            # title, so a field to correct and not a suspicion about the DOI.
            status, reason = "mismatch", "title_mismatch"
        if (
            field == "title" and reason == "bound_doi_title_conflict"
            and not any(reference.get(key) for key in ("doi", "pmid", "isbn", "url"))
            and not any(_arxiv_citation_identifier_scope(reference))
        ):
            # The citation prints no identifier or address: a DOI that only the
            # search found cannot conflict with it. Its title differs, still an error.
            status, reason = "mismatch", "title_mismatch"
        if (
            field == "title" and status in {"identity_conflict", "mismatch"}
            and reason in {"bound_doi_title_conflict", "title_mismatch"}
            and identity_admitted
            and _cited_part_of_declared_book(reference, resolution, receipt, selected_doi) is not None
        ):
            # A chapter cited with its own book's DOI differs from the registered
            # title by construction; whether Parse filled the venue does not change it.
            status, reason = "unverified", "title_comparison_inconclusive"
        if (
            field == "authors"
            and status == "unverified"
            and reason == "author_list_count_difference"
            and receipt is not None
            and selected_doi is not None
            and identity_admitted
            and work_coherent
            and author_scope_reason is None
            and _confirmed_disjoint_author_byline(reference, resolution, receipt, selected_doi)
        ):
            status, reason = "mismatch", "authors_mismatch"
        if (
            field == "authors" and reason == "author_list_count_difference"
            and receipt is not None and receipt["provider"] == "crossref"
            and selected_doi is not None and resolution.get("status") == "resolved"
            and source_identity == "identified" and not adjudication.get("refutations")
            and author_scope_reason is None
            and _crossref_internal_author_omission(reference, resolution, receipt, selected_doi)
        ):
            status, reason = "mismatch", _CORROBORATED_AUTHOR_OMISSION
        if (
            field == "authors" and status == "unverified"
            and reason == "author_list_count_difference"
            and receipt is not None and selected_doi is not None
            and resolution.get("status") == "resolved"
            and source_identity == "identified"
            and isinstance(adjudication, dict) and adjudication.get("refutations") == []
            and identity_admitted and work_coherent
            and author_scope_reason is None
            and _closed_byline_author_count_mismatch(reference, resolution, receipt, selected_doi)
        ):
            status, reason = "mismatch", "authors_mismatch"
        if field == "authors" and receipt is not None and receipt["provider"] == "arxiv":
            source = _closed_bibtex_byline(reference)
            rendered = _rendered_bibtex_proceedings(reference) if source is None else None
            if source is None:
                cited_authors = rendered[0] if rendered is not None else None
            else:
                cited_authors = None if _declares_identifier_or_version(reference, source[2]) else source[0]
            selected_authors = _complete_selected_arxiv_byline(resolution, receipt)
            if (
                cited_authors is not None and selected_authors is not None and work_coherent
                and len(cited_authors) == len(selected_authors)
                and _bylines_are_clearly_disjoint(
                    cited_authors, selected_authors, allow_dotted_middle_initials=True,
                )
            ):
                status, reason = "mismatch", "authors_mismatch"
            elif status == "mismatch":
                status, reason = "unverified", "author_list_scope_unqualified"
        if field == "authors" and receipt is not None and receipt["provider"] == "pmlr":
            if (
                reason == "author_list_count_difference"
                and author_scope_reason is None and work_coherent
                and _selected_identity_status(resolution) == "identified"
                and _pmlr_internal_author_omission(reference, resolution, receipt)
            ):
                status, reason = "mismatch", "authors_internal_omission"
            elif status == "mismatch":
                status, reason = "unverified", "author_list_scope_unqualified"
        if (
            field == "authors"
            and receipt is not None and receipt["provider"] == "semantic_scholar"
            and metadata_field == "matched_author_records"
            and _receipt_origin_via(resolution) == "semantic_scholar_search"
        ):
            if status == "mismatch":
                status, reason = "unverified", "semantic_scholar_byline_discrepancy_unconfirmed"
            elif reason in {"author_list_count_difference", "author_list_open"}:
                # Such a byline may be partial: it never shows an author was skipped.
                status, reason = "unverified", "author_list_scope_unqualified"
        if status in {"match", "mismatch", "identity_conflict", "version_difference"} and (
            not _string_value(resolution.get("via"))
            or metadata_field is None
            or not metadata_field.strip()
        ):
            status, reason = "unverified", "metadata_provenance_unavailable"
        fields[field] = _field(
            asserted_value, observed_value, status, reason, resolution,
            metadata_field if observed_value is not None else None,
            receipt,
        )

    authors = fields.get("authors")
    if (
        authors is not None and authors["status"] == "unverified"
        and source_identity == "identified" and not adjudication.get("refutations")
        and resolution.get("status") == "resolved"
    ):
        edition_authors = _official_conference_author_field(reference, resolution, authors["cited"])
        if edition_authors is not None:
            fields["authors"] = edition_authors
    if authors is not None and resolution.get("status") == "resolved":
        attested_order = _attested_author_order_field(reference, resolution, authors)
        if attested_order is None:
            attested_order = _unconfirmed_order_field(reference, resolution, authors)
        if attested_order is not None:
            fields["authors"] = attested_order

    if (
        "title" in fields and source_identity == "identified"
        and resolution.get("status") == "resolved" and not adjudication.get("refutations")
    ):
        edition_title = _published_edition_title_field(reference, resolution, fields["title"])
        if edition_title is not None:
            fields["title"] = edition_title

    if (
        work_coherent and receipt is not None and receipt["provider"] == "arxiv"
        and fields.get("year", {}).get("status") in {"match", "unverified"}
    ):
        edition_year = _iclr_edition_year_field(reference, resolution, receipt)
        if edition_year is not None:
            fields["year"] = edition_year

    if work_coherent and receipt is not None and selected_doi is not None and isinstance(adjudication, dict):
        declared_doi_byline = _declared_doi_byline_discrepancy(
            reference, resolution, receipt, adjudication, selected_doi,
        )
        if declared_doi_byline is not None:
            fields["authors"] = declared_doi_byline

    asserted_statuses = [item["status"] for item in fields.values()]
    if not context or not asserted_statuses or all(
        field_status == "not_assessed" for field_status in asserted_statuses
    ):
        status = "NOT_ASSESSED"
    else:
        aggregate_statuses = asserted_statuses
        if "not_assessed" in asserted_statuses:
            aggregate_statuses = [*asserted_statuses, "unverified"]
        status = next(
            (aggregate for field_status, aggregate in _STATUS_PRECEDENCE if field_status in aggregate_statuses),
            "CONSISTENT" if all(field_status == "match" for field_status in aggregate_statuses) else "NOT_ASSESSED",
        )
    complete = bool(asserted_statuses) and all(
        field_status in {"match", "mismatch", "identity_conflict", "version_difference"}
        for field_status in asserted_statuses
    )
    report = {
        "version": 1,
        "status": status,
        "source_identity": source_identity,
        "source_identity_state": source_identity_state,
        "resolution_basis": resolution_basis,
        "complete": complete,
        "fields": fields,
    }
    report = apply_year_in_future_advisory(report, reference, run_year=run_year)
    fields, status = report["fields"], report["status"]
    # A stored report may predate the advisory: judge both sides alike.
    previous = apply_year_in_future_advisory(
        resolution.get("bibliographic_integrity"), reference, run_year=run_year,
    )
    if isinstance(previous, dict):
        previous_venue = (previous.get("fields") or {}).get("venue")
        current_venue = fields.get("venue")
        if (
            resolution.get("via") in {"crossref", "crossref+doi.org", "crossref_metadata"}
            and isinstance(previous_venue, dict)
            and previous_venue.get("reason") == "registered_doi_venue_name_differs"
            and (current_venue is None or current_venue.get("status") in {"not_assessed", "unverified"})
        ):
            from .evidence.doi_venue_observation import recorded_venue_citation_matches

            if recorded_venue_citation_matches(reference, resolution, previous_venue):
                report = _replace_integrity_field(report, "venue", previous_venue)
                fields = report["fields"]
                status = report["status"]
        previous_year = (previous.get("fields") or {}).get("year")
        current_year = fields.get("year")
        if (
            isinstance(previous_year, dict)
            and previous_year.get("reason") == "registered_doi_publication_year_differs"
            and isinstance(current_year, dict)
            and current_year.get("status") == "unverified"
        ):
            from .evidence.doi_venue_observation import recorded_publication_year_citation_matches

            if recorded_publication_year_citation_matches(reference, resolution, previous_year):
                report = _replace_integrity_field(report, "year", previous_year)
                fields = report["fields"]
                status = report["status"]
        previous_title = (previous.get("fields") or {}).get("title")
        if isinstance(previous_title, dict):
            from .evidence.same_edition_title import retained_same_edition_title_observation

            retained_title = retained_same_edition_title_observation(
                reference, resolution, previous_title,
            )
            if retained_title is not None:
                retained_report = _replace_integrity_field(report, "title", retained_title)
                if previous != retained_report:
                    previous_venue = (previous.get("fields") or {}).get("venue")
                    current_venue = fields.get("venue")
                    if (
                        isinstance(previous_venue, dict)
                        and previous_venue.get("reason") == "registered_doi_venue_name_differs"
                        and isinstance(current_venue, dict)
                        and current_venue.get("status") == "unverified"
                    ):
                        from .evidence.doi_venue_observation import retained_venue_observation_matches

                        if retained_venue_observation_matches(reference, resolution, previous_venue):
                            retained_report = _replace_integrity_field(
                                retained_report, "venue",
                                {**current_venue, "reason": "registered_doi_venue_name_differs"},
                            )
                if previous == retained_report:
                    report = retained_report
                    fields = report["fields"]
                    status = report["status"]
    authors = fields.get("authors")
    if (
        isinstance(pmlr_companion, dict)
        and authors is not None and authors["status"] in {"unverified", "not_assessed"}
        and resolution.get("status") == "resolved"
        and resolution_basis == "metadata_search"
        and resolution.get("via") != "pmlr_search"
        and isinstance(adjudication, dict)
        and source_identity in {"identified", "not_identified"}
        and not adjudication.get("refutations")
    ):
        cited = authors["cited"]
        companion = _pmlr_companion_author_field(reference, resolution, pmlr_companion, cited)
        if companion is not None:
            companion_fields = {**fields, "authors": companion}
            return {
                **report,
                "status": status if status == "IDENTITY_CONFLICT" else "METADATA_DISCREPANCY",
                "complete": all(field["status"] in {"match", "mismatch", "identity_conflict", "version_difference"}
                                for field in companion_fields.values()),
                "fields": companion_fields,
            }
    if isinstance(previous, dict) and isinstance(fields.get("venue"), dict):
        from .evidence.doi_venue_observation import REASON, retained_venue_observation_matches

        # A finalized observation belongs to this exact citation and selected
        # record. Recognizing an omitted initial can update just the assessment
        # of the same author values without changing either source.
        previous_venue = (previous.get("fields") or {}).get("venue")
        if (
            fields["venue"]["status"] == "unverified"
            and isinstance(previous_venue, dict)
            and retained_venue_observation_matches(reference, resolution, previous_venue)
        ):
            advisory_fields = {**fields, "venue": {**fields["venue"], "reason": REASON}}
            retained_report = {**report, "fields": advisory_fields}
            if previous == retained_report:
                return retained_report
            if (
                allow_omitted_middle_initial and authors is not None
                and authors["reason"] == "authors_middle_initial_omission_match"
            ):
                strict_report = _reconcile_bibliographic_metadata(
                    reference, resolution, pmlr_companion=pmlr_companion, allow_omitted_middle_initial=False,
                    run_year=run_year,
                )
                if previous == strict_report and strict_report["fields"]["venue"]["reason"] == REASON:
                    return retained_report
    return report
