#!/usr/bin/env python3
# core/resolve/decision_published_unit.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Published-journal-unit proof and published-preprint candidate recognition."""

from __future__ import annotations

import re

try:
    from ..parse.citation_coordinates import (
        _has_closed_parenthesized_journal_tuple,
        _normal as _normal_cited_coordinate,
    )
    from ..parse.reference_classification import _extract_arxiv_doi
    from .matching.coordinates import _has_structurally_titled_article_coordinates
    from .decision_identity_values import _normalize_identity_value
    from .decision_lookup import _resolve_module
except ImportError:  # direct execution fallback
    from parse.citation_coordinates import (
        _has_closed_parenthesized_journal_tuple,
        _normal as _normal_cited_coordinate,
    )
    from parse.reference_classification import _extract_arxiv_doi
    from resolve.matching.coordinates import _has_structurally_titled_article_coordinates
    from resolve.decision_identity_values import _normalize_identity_value
    from resolve.decision_lookup import _resolve_module


def _has_source_spanned_titled_journal_unit(ref: dict) -> bool:
    """Prove a journal unit without treating extraction tail as its metadata.

    This certificate is used only to withhold incompatible discovered units.
    The complete raw citation and all its coordinate spans remain unchanged.
    """
    if _has_structurally_titled_article_coordinates(ref):
        return True
    raw = ref.get("raw_entry")
    year = ref.get("year")
    if not isinstance(raw, str) or type(year) is not int:
        return False
    # A generic scalar proves only the unit being withheld, never a positive
    # identity. Require both the literal author/title grammar and closed tuple.
    if (
        _has_closed_parenthesized_journal_tuple(
            raw, ref.get("cited_coordinates"), year, allow_generic_scalar=True,
        )
        and _has_structurally_titled_article_coordinates(ref, allow_generic_scalar=True)
    ):
        return True
    locators = [
        row for row in ref.get("cited_coordinates") or ()
        if isinstance(row, dict)
        and row.get("kind") in {"article_page_range", "article_locator", "article_number", "elocator"}
    ]
    if len(locators) != 1:
        return False
    spans = locators[0].get("spans")
    if not isinstance(spans, list) or len(spans) != 1 or not isinstance(spans[0], dict):
        return False
    end = spans[0].get("raw_end")
    if type(end) is not int or not 0 < end <= len(raw):
        return False
    boundary = re.match(
        rf"\s*\(\s*{re.escape(str(year))}\s*\)\s*[.;](?=\s|$)", raw[end:],
    )
    if boundary is None:
        return False
    # Revalidate the full author/title/container/volume/locator/year grammar
    # and the original coordinate offsets on this closed literal span.
    return _has_structurally_titled_article_coordinates(
        {**ref, "raw_entry": raw[:end + boundary.end()]},
    )


_MONTH_PREFIX = r"(?:[A-Z][a-z]{2,8}\.?\s+(?:\d{1,2},?\s+)?)?"
# NLM dates the issue after the year: ``2021 Jul;``, ``2021 Jul-Aug;``,
# ``2021 Jul 15;``.
_VANCOUVER_ISSUE_DATE = r"(?:\s+[A-Z][a-z]{2,8}(?:\s*-\s*[A-Z][a-z]{2,8})?(?:\s+\d{1,2})?)?"


def _journal_unit_year_is_bound(
    raw: str,
    year_text: str,
    container: tuple[int, int],
    volume: tuple[int, int],
    locator: tuple[int, int],
) -> bool:
    """Bind the cited year to a source-spanned journal unit in common layouts.

    Accepted, each with nothing but closing punctuation after the locator and
    no second copy of the year inside the unit:

    * NLM/Vancouver ``Journal. 2021;32(7):911-920.`` (year then ``;`` right
      before the volume);
    * IEEE/BibTeX ``Journal, vol. 32, no. 7, pp. 911-920, 2021.`` (one
      comma-separated terminal year, optionally after a month);
    * author-date ``Author (2021). Title. Journal, 32(7), 911-920.`` or
      Harvard ``Author, 2021. Title. Journal, ...`` (one closed year before
      the container).
    """
    year = re.escape(year_text)
    year_token = rf"(?<!\d){year}(?!\d)"
    before_volume = raw[container[1]:volume[0]]
    inside_unit = raw[volume[1]:locator[0]]
    tail = raw[locator[1]:]
    if re.search(year_token, inside_unit):
        return False
    if re.fullmatch(rf"[\s.,]*{year}{_VANCOUVER_ISSUE_DATE}\s*;\s*", before_volume):
        return re.fullmatch(r"[\s.]*", tail) is not None
    if re.search(year_token, before_volume):
        return False
    if re.fullmatch(rf"\s*,\s*{_MONTH_PREFIX}{year}\s*\.?\s*", tail):
        return True
    if re.fullmatch(r"[\s.]*", tail) is None:
        return False
    head = raw[:container[0]]
    closed_years = re.findall(
        rf"\(\s*{year}[a-z]?\s*\)|,\s*{year}[a-z]?\s*\.(?=\s)", head,
    )
    return len(closed_years) == 1


def _has_published_journal_unit(ref: dict | None) -> bool:
    """Whether the raw citation proves a published article unit with coordinates."""
    if not isinstance(ref, dict):
        return False
    raw = str(ref.get("raw_entry") or "")
    if not raw:
        return False
    resolve_mod = _resolve_module()
    normalize_doi = getattr(resolve_mod, "_normalize_doi_value", None)
    literal_doi = normalize_doi(ref.get("doi")) if callable(normalize_doi) else str(ref.get("doi") or "").strip()
    if literal_doi and literal_doi.casefold() in raw.casefold():
        return False
    # An arXiv DOI the citation declares names
    # the preprint whether or not the entry prints it (a PDF link may carry
    # it); its arXiv record, matched by the title and author gates, is the
    # cited identity, as for a written arXiv DOI.  The arXiv DOI the parser
    # only inferred from an arXiv ID printed beside the journal coordinates is
    # that published unit's repository alias, not a declaration, whatever
    # version suffix it carries.
    inferred_arxiv_doi = _extract_arxiv_doi(raw)
    unversioned_doi = re.sub(r"v\d+$", "", literal_doi or "", flags=re.IGNORECASE)
    if (
        literal_doi and re.match(r"10\.48550/arxiv\.", literal_doi, flags=re.IGNORECASE)
        and not (inferred_arxiv_doi and inferred_arxiv_doi.casefold() == unversioned_doi.casefold())
    ):
        return False
    coordinates = ref.get("cited_coordinates")
    if not isinstance(coordinates, list):
        return False
    year = ref.get("year")
    if _has_closed_parenthesized_journal_tuple(raw, coordinates, year):
        return True
    if (
        _has_closed_parenthesized_journal_tuple(
            raw, coordinates, year, allow_generic_scalar=True,
        )
        and _has_source_spanned_titled_journal_unit(ref)
    ):
        return True
    if type(year) is not int:
        return False
    article_like = (
        ref.get("source_kind") == "article_like"
        and ref.get("source_type_confidence") == "high"
    )

    by_kind: dict[str, list[tuple[int, int]]] = {}
    locator_kinds = {"article_page_range", "article_locator", "article_number", "elocator"}
    for item in coordinates:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if kind not in {"container", "volume", "issue", *locator_kinds}:
            continue
        spans = item.get("spans")
        if not isinstance(spans, list) or len(spans) != 1 or not isinstance(spans[0], dict):
            return False
        start, end = spans[0].get("raw_start"), spans[0].get("raw_end")
        if (
            not isinstance(start, int) or isinstance(start, bool)
            or not isinstance(end, int) or isinstance(end, bool)
            or not 0 <= start < end <= len(raw)
            or raw[start:end] != item.get("raw_value")
            or not isinstance(item.get("normalized_value"), str)
            or not item.get("normalized_value")
            or _normal_cited_coordinate(raw[start:end]) != item.get("normalized_value")
        ):
            return False
        by_kind.setdefault(kind, []).append((start, end))
    locator_spans = [span for kind in locator_kinds for span in by_kind.get(kind, [])]
    if (
        len(by_kind.get("container", [])) != 1
        or len(by_kind.get("volume", [])) != 1
        or len(locator_spans) != 1
    ):
        return False
    container = by_kind["container"][0]
    volume = by_kind["volume"][0]
    locator = locator_spans[0]
    if not container[1] <= volume[0] < volume[1] <= locator[0] < locator[1]:
        return False
    issues = by_kind.get("issue", [])
    if not article_like:
        # A classifier miss (e.g. Harvard ``32(7), pp.911-920``) is replaced
        # only by the complete source-spanned volume(issue) journal tuple.
        if len(issues) != 1 or not volume[1] <= issues[0][0] < issues[0][1] <= locator[0]:
            return False
    year_text = str(year)
    between_volume_and_locator = raw[volume[1]:locator[0]]
    if len(re.findall(rf"(?<!\d){re.escape(year_text)}(?!\d)", between_volume_and_locator)) == 1:
        return True
    if _journal_unit_year_is_bound(raw, year_text, container, volume, locator):
        return True
    if (
        len(by_kind.get("article_page_range", [])) != 1
        or by_kind["article_page_range"] != [locator]
    ):
        return False

    # Some standard journal citations put the closed publication year after
    # the complete printed page range, e.g. ``814, 96–107 (2015)``. Accept that
    # shape only when the year is a terminal parenthesized tuple and any
    # following repository annotation is independently source-spanned.
    locator_tail = raw[locator[1]:]
    year_match = re.match(
        rf"^[\s,;.:]*\(\s*{re.escape(year_text)}\s*\)", locator_tail,
    )
    if year_match is None:
        return False
    suffix_start = locator[1] + year_match.end()
    suffix = list(raw[suffix_start:])
    for item in coordinates:
        if not isinstance(item, dict) or item.get("kind") != "repository":
            continue
        spans = item.get("spans")
        if not isinstance(spans, list) or not spans:
            return False
        span_values: list[str] = []
        parsed_spans: list[tuple[int, int]] = []
        for span in spans:
            if not isinstance(span, dict):
                return False
            start, end = span.get("raw_start"), span.get("raw_end")
            if (
                not isinstance(start, int) or isinstance(start, bool)
                or not isinstance(end, int) or isinstance(end, bool)
                or not 0 <= start < end <= len(raw)
            ):
                return False
            parsed_spans.append((start, end))
            span_values.append(raw[start:end])
        if "".join(span_values) != item.get("raw_value"):
            return False
        for start, end in parsed_spans:
            if end <= suffix_start:
                continue
            if start < suffix_start:
                return False
            suffix[start - suffix_start:end - suffix_start] = " " * (end - start)
    suffix_text = "".join(suffix)
    # Use the same bounded catalogue-identifier syntax as Parse's closed
    # parenthesized journal tuple, without depending on a catalogue name.
    suffix_text = re.sub(r"\[[A-Za-z0-9][A-Za-z0-9:./_-]{0,79}\]", "", suffix_text)
    return bool(re.fullmatch(r"[\s\[\](){}.,;:]*", suffix_text))


def _is_published_preprint_candidate(
    ref: dict | None,
    candidate: dict | None,
    attempts: list[dict] | None = None,
) -> bool:
    """Recognize a preprint candidate only against a cited published journal unit.

    A posted-content work type alone is not a version/identity assertion. The
    candidate must carry an existing arXiv identity signal, an explicitly typed
    preprint file, a DOI-bound native Europe PMC preprint record, or a retained
    exact-DOI native record that explicitly declares preprint subtype or relation.
    """
    if not _has_published_journal_unit(ref) or not isinstance(candidate, dict):
        return False
    if candidate.get("via") == "arxiv_search":
        return True
    selected_dois = []
    candidate_doi = _normalize_identity_value("doi", candidate.get("doi"))
    if candidate_doi:
        selected_dois.append(candidate_doi.casefold())
    resolved_identifier = candidate.get("resolved_identifier")
    if isinstance(resolved_identifier, dict) and str(
        resolved_identifier.get("type") or resolved_identifier.get("scheme") or ""
    ).strip().lower() == "doi":
        resolved_doi = _normalize_identity_value("doi", resolved_identifier.get("value"))
        if resolved_doi:
            selected_dois.append(resolved_doi.casefold())
    identifiers = candidate.get("identifiers")
    if isinstance(identifiers, dict):
        identifier_doi = _normalize_identity_value("doi", identifiers.get("doi"))
        if identifier_doi:
            selected_dois.append(identifier_doi.casefold())
    selected_doi = selected_dois[0] if selected_dois and len(set(selected_dois)) == 1 else ""
    if not selected_dois and candidate.get("via") == "crossref":
        declared_doi = _normalize_identity_value("doi", (ref or {}).get("doi"))
        if declared_doi:
            selected_doi = declared_doi.casefold()
    if selected_doi:
        native_attempts = list(attempts or ())
        if candidate.get("via") == "europepmc":
            native_attempts.append(candidate)
        from .providers import crossref_metadata

        proof_sources = []
        if candidate.get("via") == "crossref" and candidate.get("status") == "resolved":
            proof_sources.append(candidate)
        for attempt in native_attempts:
            if not isinstance(attempt, dict) or attempt.get("status") != "resolved":
                continue
            attempt_doi = _normalize_identity_value("doi", attempt.get("doi"))
            if attempt_doi and attempt_doi.casefold() != selected_doi:
                continue
            if attempt.get("via") == "identifier_validation:crossref":
                identifier_doi = _normalize_identity_value(
                    "doi", attempt.get("identifier_value"),
                )
                if (
                    attempt.get("identifier_type") == "doi"
                    and identifier_doi
                    and identifier_doi.casefold() == selected_doi
                ):
                    proof_sources.append(attempt)
            elif attempt.get("via") == "crossref":
                proof_sources.append(attempt)
        if any(
            crossref_metadata._crossref_native_work_proof_is_valid(
                source.get("_crossref_native_work_proof"),
                expected_doi=selected_doi,
            )
            for source in proof_sources
        ):
            return True
        for attempt in native_attempts:
            if (
                not isinstance(attempt, dict)
                or attempt.get("via") != "europepmc"
                or attempt.get("status") != "resolved"
                or str(attempt.get("work_type") or "").strip().casefold() != "preprint"
            ):
                continue
            native_doi = _normalize_identity_value("doi", attempt.get("doi"))
            native_identifiers = attempt.get("identifiers")
            bound_doi = (
                _normalize_identity_value("doi", native_identifiers.get("doi"))
                if isinstance(native_identifiers, dict)
                else ""
            )
            if (
                native_doi
                and bound_doi
                and native_doi.casefold() == selected_doi
                and bound_doi.casefold() == selected_doi
            ):
                return True
        try:
            from .providers import datacite as datacite_provider
        except ImportError:  # pragma: no cover - direct execution fallback
            from providers import datacite as datacite_provider
        for attempt in native_attempts:
            if (
                not isinstance(attempt, dict)
                or attempt.get("via") != "identifier_validation:datacite"
                or attempt.get("status") != "resolved"
                or attempt.get("identifier_type") != "doi"
            ):
                continue
            attempt_doi = _normalize_identity_value(
                "doi", attempt.get("identifier_value"),
            )
            if not attempt_doi or attempt_doi.casefold() != selected_doi:
                continue
            try:
                record = datacite_provider._native_doi_record_from_proof(
                    attempt.get(datacite_provider.DATACITE_NATIVE_DOI_PROOF_FIELD),
                    expected_doi=selected_doi,
                )
            except (TypeError, ValueError):
                continue
            attributes = record.get("attributes")
            if not isinstance(attributes, dict):
                continue
            types = attributes.get("types")
            if isinstance(types, dict) and any(
                str(types.get(key) or "").strip().casefold() == "preprint"
                for key in ("resourceTypeGeneral", "resourceType")
            ):
                return True
            related_identifiers = attributes.get("relatedIdentifiers")
            if not isinstance(related_identifiers, list):
                continue
            for relation in related_identifiers:
                if not isinstance(relation, dict):
                    continue
                related_doi = relation.get("relatedIdentifier")
                if (
                    str(relation.get("relationType") or "").strip().casefold()
                    == "ispreprintof"
                    and str(
                        relation.get("relatedIdentifierType") or ""
                    ).strip().casefold() == "doi"
                    and isinstance(related_doi, str)
                    and related_doi == related_doi.strip()
                    and datacite_provider._DATACITE_DOI_RE.fullmatch(related_doi)
                    is not None
                    and related_doi.casefold() != selected_doi
                ):
                    return True
    resolved = candidate.get("resolved_identifier")
    direct_dois = [candidate.get("doi")]
    arxiv_identity = False
    for mapping in (resolved, identifiers, candidate.get("identity")):
        if not isinstance(mapping, dict):
            continue
        scheme = str(mapping.get("type") or mapping.get("scheme") or "").strip().lower()
        value = mapping.get("value")
        if scheme == "arxiv_id" and value:
            arxiv_identity = True
        elif scheme == "doi" and value:
            direct_dois.append(value)
        direct_dois.append(mapping.get("doi"))
    resolved_scheme = str((resolved or {}).get("type") or (resolved or {}).get("scheme") or "").strip().lower() if isinstance(resolved, dict) else ""
    if resolved_scheme == "arxiv_id":
        return True
    resolve_mod = _resolve_module()
    normalize_doi = getattr(resolve_mod, "_normalize_doi_value", None)
    doi_values = [
        normalized
        for value in direct_dois
        if (normalized := (normalize_doi(value) if callable(normalize_doi) else str(value or "").strip()))
    ]
    if any(re.match(r"^10\.48550/arxiv\.", value, re.IGNORECASE) for value in doi_values):
        return True
    # A candidate carrying a publisher DOI is a published-work identity even if
    # one of its available files is a preprint. File-version evidence is handled
    # separately by the service's content projection guard.
    if doi_values:
        return False
    if arxiv_identity:
        return True
    candidate_ids = candidate.get("candidate_identifiers")
    if isinstance(candidate_ids, dict):
        candidate_doi_raw = candidate_ids.get("doi")
        candidate_doi = (
            normalize_doi(candidate_doi_raw)
            if callable(normalize_doi)
            else str(candidate_doi_raw or "").strip()
        )
        if re.match(r"^10\.48550/arxiv\.", candidate_doi, re.IGNORECASE):
            return True
    content_version_for = getattr(resolve_mod._sources, "content_version_for", None)
    if callable(content_version_for):
        version = content_version_for(
            None, candidate.get("content_version") or candidate.get("version")
        )
        if version == "preprint":
            return True
        if str(candidate.get("work_type") or "").strip().lower() in {"posted-content", "preprint"}:
            links = candidate.get("fulltext_links") or ()
            typed_preprint = any(
                isinstance(link, dict)
                and content_version_for(
                    link.get("url"), link.get("content_version")
                ) == "preprint"
                for link in links
            )
            if typed_preprint:
                return True
    return False
