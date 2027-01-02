# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source published-relation unit extraction from the cited reference."""

from __future__ import annotations

import hashlib
import re
import unicodedata

from .constants import _ARXIV_ID_VALUE


def _text_sha256(value: bytes | str) -> str:
    raw = value if isinstance(value, bytes) else str(value).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _name_tokens(value: object) -> list[str]:
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.findall(r"[^\W\d_]+", text, re.UNICODE)


def _source_first_author(raw: str, container_start: int) -> dict | None:
    """Read one initialed first-author name before the source container span."""
    prefix = raw[:container_start]
    # "L. Marchetti and N. Okafor, ..." names its first author before "and".
    first = re.split(r",|\s+(?:and|&)\s+", prefix, maxsplit=1)[0].strip()
    initial_first = re.fullmatch(
        r"(?P<initials>(?:[A-ZÀ-Þ]\.(?:\s*-\s*[A-ZÀ-Þ]\.)?)"
        r"(?:\s*[A-ZÀ-Þ]\.){0,3})\s+(?P<family>[^,;.!?]+?)\s*",
        first,
        re.UNICODE,
    )
    if initial_first is not None:
        initials_text = initial_first.group("initials")
        family_text = initial_first.group("family").strip(" .")
    else:
        # Surname-first bibliographies put the initial sequence after the first
        # comma. Accept only a closed initialized head; uninitialized names do
        # not provide enough source evidence for this relation certificate.
        surname_first = re.match(
            r"\s*(?P<family>[^,;.!?]+?)\s*,\s*"
            r"(?P<initials>(?:[A-ZÀ-Þ](?:\s*-\s*[A-ZÀ-Þ])?\.?)"
            r"(?:\s+[A-ZÀ-Þ](?:\s*-\s*[A-ZÀ-Þ])?\.?) {0,3})"
            r"(?=\s*(?:[,;]|\band\b|&|$))",
            prefix,
            re.UNICODE | re.IGNORECASE,
        )
        if surname_first is None:
            return None
        initials_text = surname_first.group("initials")
        family_text = surname_first.group("family").strip(" .")
    family_tokens = _name_tokens(family_text)
    initials = "".join(token[0] for token in _name_tokens(initials_text) if token)
    if not family_tokens or not initials:
        return None
    return {
        "family": family_text,
        "family_tokens": family_tokens,
        "initials": initials,
        "literal": first,
    }


def _native_name_matches_source(name: object, author: dict) -> bool:
    if not isinstance(name, str) or not name.strip():
        return False
    family_tokens = author.get("family_tokens")
    if not isinstance(family_tokens, list) or not family_tokens:
        return False
    if "," in name:
        family_text, given_text = name.split(",", 1)
        native_family = _name_tokens(family_text)
        given_tokens = _name_tokens(given_text)
    else:
        tokens = _name_tokens(name)
        if len(tokens) <= len(family_tokens):
            return False
        native_family = tokens[-len(family_tokens):]
        given_tokens = tokens[:-len(family_tokens)]
    native_initials = "".join(token[0] for token in given_tokens)
    source_initials = author.get("initials")
    # A citation or a record may omit a middle initial ("L. Marchetti" against
    # "Luca M. Marchetti"); the first initial and the order must still agree.
    return bool(
        native_family == family_tokens
        and native_initials and isinstance(source_initials, str) and source_initials
        and (
            native_initials.startswith(source_initials)
            or source_initials.startswith(native_initials)
        )
    )


def _source_published_relation_unit(ref: dict) -> dict | None:
    """Rebuild one complete, closed, source-spanned journal unit and arXiv ID."""
    raw = ref.get("raw_entry")
    if (
        not isinstance(raw, str) or not raw
        or ref.get("source_type") != "article"
        or ref.get("source_kind") != "article_like"
        or ref.get("source_type_confidence") != "high"
        or type(ref.get("year")) is not int
    ):
        return None
    if ref.get("pmid") or ref.get("isbn"):
        return None
    literal_dois = list(re.finditer(r"\b10\.\d{4,9}/[^\s\]}>]+", raw, re.I))
    if literal_dois:
        return None

    try:
        from core.parse.citation_coordinates import (
            _has_closed_parenthesized_journal_tuple,
            _initialed_author_container_boundary,
            _literal_coordinate_span,
            _surname_first_author_list_end,
            extract_cited_coordinates,
        )
    except ImportError:  # pragma: no cover - direct execution fallback
        from parse.citation_coordinates import (
            _has_closed_parenthesized_journal_tuple,
            _initialed_author_container_boundary,
            _literal_coordinate_span,
            _surname_first_author_list_end,
            extract_cited_coordinates,
        )

    title = ref.get("title")
    fresh = extract_cited_coordinates(raw, title if isinstance(title, str) else None)
    coordinates = ref.get("cited_coordinates")
    if not isinstance(coordinates, list):
        return None
    relevant_kinds = {
        "repository", "container", "volume", "issue", "article_page_range",
        "article_locator", "article_number", "elocator",
    }
    if any(
        [row for row in coordinates if isinstance(row, dict) and row.get("kind") == kind]
        != [row for row in fresh if isinstance(row, dict) and row.get("kind") == kind]
        for kind in relevant_kinds
    ):
        return None

    repository_rows = [
        row for row in coordinates
        if isinstance(row, dict) and row.get("kind") == "repository"
    ]
    if len(repository_rows) != 1:
        return None
    repository = repository_rows[0]
    repository_span = _literal_coordinate_span(raw, repository)
    if repository_span is None:
        return None
    id_match = re.fullmatch(
        rf"arXiv(?:\s+preprint)?\s*:\s*(?P<id>{_ARXIV_ID_VALUE})",
        str(repository.get("raw_value") or ""),
        re.I,
    )
    all_ids = list(re.finditer(rf"\barXiv(?:\s+preprint)?\s*:\s*({_ARXIV_ID_VALUE})\b", raw, re.I))
    if id_match is None or len(all_ids) != 1:
        return None
    arxiv_id = id_match.group("id")
    id_span = (
        repository_span[0] + id_match.start("id"),
        repository_span[0] + id_match.end("id"),
    )
    if raw[id_span[0]:id_span[1]] != arxiv_id:
        return None
    expected_preprint_doi = f"10.48550/arxiv.{arxiv_id}".casefold()
    cited_doi = str(ref.get("doi") or "").strip()
    if cited_doi and cited_doi.casefold() != expected_preprint_doi:
        return None

    if not _has_closed_parenthesized_journal_tuple(
        raw, coordinates, ref["year"], allow_generic_scalar=True,
    ):
        return None
    by_kind: dict[str, list[dict]] = {}
    for row in coordinates:
        if isinstance(row, dict) and row.get("kind") in relevant_kinds:
            by_kind.setdefault(row["kind"], []).append(row)
    locator_kinds = ("article_page_range", "article_locator", "article_number", "elocator")
    if (
        len(by_kind.get("container", [])) != 1
        or len(by_kind.get("volume", [])) != 1
        or len(by_kind.get("issue", [])) > 1
        or sum(len(by_kind.get(kind, [])) for kind in locator_kinds) != 1
    ):
        return None
    container = by_kind["container"][0]
    volume = by_kind["volume"][0]
    locator_kind = next(kind for kind in locator_kinds if by_kind.get(kind))
    locator = by_kind[locator_kind][0]
    container_span = _literal_coordinate_span(raw, container)
    volume_span = _literal_coordinate_span(raw, volume)
    locator_span = _literal_coordinate_span(raw, locator)
    if not container_span or not volume_span or not locator_span:
        return None

    title_span = None
    if isinstance(title, str) and title:
        title_matches = list(re.finditer(re.escape(title), raw))
        if len(title_matches) != 1:
            return None
        title_span = title_matches[0].span()
        if (
            title_span[0] >= container_span[0]
            or title_span[1] > container_span[0]
            or not re.fullmatch(r"\s*[.,;:]\s*", raw[title_span[1]:container_span[0]])
        ):
            return None
    else:
        prefix = raw[:container_span[0]]
        boundaries = {
            boundary
            for boundary in (
                _initialed_author_container_boundary(prefix),
                _surname_first_author_list_end(prefix),
            )
            if isinstance(boundary, int)
            and re.fullmatch(r"\s*[,;.]?\s*", prefix[boundary:])
        }
        if len(boundaries) != 1:
            return None

    author = _source_first_author(raw, container_span[0])
    if author is None:
        return None
    issue = by_kind.get("issue", [None])[0]
    issue_span = _literal_coordinate_span(raw, issue) if issue else None
    if issue is not None and issue_span is None:
        return None
    return {
        "raw_sha256": _text_sha256(raw),
        "arxiv_id": arxiv_id,
        "repository_raw_value": repository["raw_value"],
        "repository_span": list(repository_span),
        "arxiv_id_span": list(id_span),
        "year": ref["year"],
        "title": title if isinstance(title, str) else None,
        "title_span": list(title_span) if title_span else None,
        "author": {
            "family": author["family"],
            "family_tokens": author["family_tokens"],
            "initials": author["initials"],
            "literal": author["literal"],
        },
        "container": container["raw_value"],
        "container_span": list(container_span),
        "volume": volume["raw_value"],
        "volume_span": list(volume_span),
        "issue": issue["raw_value"] if issue else None,
        "issue_span": list(issue_span) if issue_span else None,
        "locator_kind": locator_kind,
        "locator": locator["raw_value"],
        "locator_span": list(locator_span),
    }


def declared_doi_is_cited_preprint(ref: dict) -> bool:
    """Whether the citation's DOI is the arXiv DOI of the arXiv ID its entry
    prints for the published relation (so the entry itself grounds it)."""
    unit = _source_published_relation_unit(ref)
    doi = str(ref.get("doi") or "").strip().casefold()
    return bool(unit and doi and doi == f"10.48550/arxiv.{unit['arxiv_id']}".casefold())
