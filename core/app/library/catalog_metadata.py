# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Metadata, author, provenance and link normalization for the typed catalogue."""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import urlsplit

from core.fetch.admission.identity_warnings import FOREIGN_IDENTIFIER
from core.fetch.storage import content_store


COORDINATE_IDENTITY_PROOF_FIELD = "coordinate_identity_proof"
_COORDINATE_IDENTITY_PROOF_ROLES = ("top", "evidence_payload", "evidence_profile")
_IDENTIFIER_FIELDS = ("doi", "pmid", "pmcid", "arxiv_id", "isbn", "issn")
_METADATA_COLUMNS = (
    "subtitle", "entry_type", "source_kind", "journal", "journal_abbrev", "volume",
    "issue", "pages", "page_start", "page_end", "article_number", "publication_date",
    "booktitle", "publisher", "publisher_place", "edition", "series", "chapter", "website",
    "site_name", "access_date", "abstract", "language", "note", "raw_entry", "issn",
)
_METADATA_ALLOWED = {
    "type", "entry_type", "source_kind", "title", "subtitle", "journal", "journal_abbrev",
    "volume", "issue", "pages", "page_start", "page_end", "article_number", "year",
    "publication_date", "booktitle", "publisher", "publisher_place", "edition", "series",
    "chapter", "url", "website", "site_name", "access_date", "abstract", "language", "note",
    "raw_entry", "doi", "pmid", "pmcid", "arxiv_id", "isbn", "issn", "authors", "author_names",
    "editors", "container_title",
}
_PROVENANCE_FIELDS = {
    "kind", "provider", "method", "via", "resolution_basis", "status", "identity_state",
    "identity_scheme", "identity_value", "checked_at", "source_url", "retrieved_at", "origin",
    "import_filename", "response_sha256", "content_sha256", "existence_confidence", "identity_status",
    "match_signal", "match_score", "identity_note", "supplied_by", "supplied_via",
    "extraction_method", "content_version", "provenance_relation", "source_text_id", "library_item_id",
}
_PROVENANCE_TEXT = tuple(sorted(_PROVENANCE_FIELDS - {"match_score"}))
_PROVENANCE_RANK = {
    "manual": 100, "exact_identifier": 90, "resolve": 85, "fetch": 80,
    "guided_fetch": 75, "web_metadata": 70, "user_library_review": 60,
    "library_backup_import": 40, "bibtex_import": 35, "ris_import": 35,
}
_AUTHOR_FIELDS = ("name", "given", "family", "particle", "suffix", "literal", "orcid")
_LINK_FIELDS = {
    "url", "content_type", "intended_application", "availability", "site", "relation", "version", "content_version", "license", "title",
    "source", "discovered_via", "identity_context", "identity_contexts", "identity_context_conflict", "provenance",
}
_UNCACHED_LINK_CONTEXT_FIELDS = {
    "canonical_url", "landing_page_url", "expected_document_title", "official",
    "official_document_relation", "first_author",
}
_LINK_CONTEXT_FIELDS = {
    "title", "authors", "year", "identifiers", "provider", "provider_record_id",
    "source_confidence", "canonical_host", "canonical_url", "document_relation",
} | _UNCACHED_LINK_CONTEXT_FIELDS


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _coordinate_identity_proof_carriers(
    value: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    from core.resolve.evidence.coordinate_identity import (
        normalize_coordinate_identity_proof,
    )

    carriers: list[tuple[str, Any]] = []
    if value.get(COORDINATE_IDENTITY_PROOF_FIELD) is not None:
        carriers.append(("top", value[COORDINATE_IDENTITY_PROOF_FIELD]))
    evidence_payload = value.get("evidence_payload")
    if isinstance(evidence_payload, Mapping) and evidence_payload.get(COORDINATE_IDENTITY_PROOF_FIELD) is not None:
        carriers.append(("evidence_payload", evidence_payload[COORDINATE_IDENTITY_PROOF_FIELD]))
    evidence_profile = value.get("evidence_profile")
    if isinstance(evidence_profile, Mapping) and evidence_profile.get(COORDINATE_IDENTITY_PROOF_FIELD) is not None:
        carriers.append(("evidence_profile", evidence_profile[COORDINATE_IDENTITY_PROOF_FIELD]))
    if not carriers:
        return None, ()
    normalized = [
        (role, normalize_coordinate_identity_proof(proof))
        for role, proof in carriers
    ]
    proof = normalized[0][1]
    if any(item != proof for _, item in normalized[1:]):
        raise ValueError("selected coordinate proof projections disagree")
    roles = tuple(
        role for role in _COORDINATE_IDENTITY_PROOF_ROLES
        if role in {name for name, _ in normalized}
    )
    return proof, roles


def _author(value: Any) -> dict[str, str] | None:
    if isinstance(value, str):
        name = _clean_text(value)
        return {"name": name} if name else None
    if not isinstance(value, dict) or set(value) - set(_AUTHOR_FIELDS):
        return None
    author = {key: cleaned for key, raw in value.items() if (cleaned := _clean_text(raw))}
    if not author.get("name"):
        if author.get("literal"):
            author["name"] = author["literal"]
        else:
            family = " ".join(part for part in (author.get("particle"), author.get("family")) if part)
            author["name"] = " ".join(part for part in (author.get("given"), family) if part)
    return author if author.get("name") else None


def _authors(value: Any) -> list[dict[str, str]]:
    if value is None:
        return []
    if isinstance(value, str):
        # Keep the common BibTeX/RIS author separators; structured imports pass lists.
        value = re.split(r"\s+and\s+|\s*;\s*", value, flags=re.IGNORECASE)
    if not isinstance(value, (list, tuple)):
        value = [value]
    result: list[dict[str, str]] = []
    for raw in value:
        parsed = _author(raw)
        if parsed:
            result.append(parsed)
        elif isinstance(raw, dict):
            raise ValueError("author record contains unsupported fields")
    return result


def _surname(author: dict[str, str] | None) -> str | None:
    if not author:
        return None
    if author.get("family"):
        return author["family"]
    name = author.get("name", "")
    if "," in name:
        return name.split(",", 1)[0].strip() or None
    return name.split()[-1] if name.split() else None


def _normalize_metadata(metadata: dict | None, ref: dict) -> dict[str, Any]:
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be an object")
    unknown = set(metadata) - _METADATA_ALLOWED
    if unknown:
        raise ValueError("unsupported metadata fields: " + ", ".join(sorted(unknown)))
    result = dict(metadata)
    if "author_names" in result and "authors" not in result:
        result["authors"] = result.pop("author_names")
    container = result.pop("container_title", None)
    if container and not result.get("journal") and not result.get("booktitle"):
        if str(result.get("type") or result.get("entry_type") or "").casefold() in {"article", "journal_article"}:
            result["journal"] = container
        else:
            result["booktitle"] = container
    if "type" in result and "entry_type" not in result:
        result["entry_type"] = result.pop("type")
    normalized: dict[str, Any] = {}
    for field in _METADATA_ALLOWED - {"authors", "author_names", "editors", "container_title", "type"}:
        value = result.get(field, ref.get(field))
        if field == "year" and value not in (None, ""):
            if isinstance(value, bool):
                raise ValueError("year must be an integer")
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("year must be an integer") from exc
            if not 1 <= value <= 9999:
                raise ValueError("year must be between 1 and 9999")
        elif value is not None and not isinstance(value, str):
            raise ValueError(f"metadata field {field} must be text")
        normalized[field] = _clean_text(value) if isinstance(value, str) else value
    normalized["authors"] = _authors(result.get("authors", ref.get("authors")))
    normalized["editors"] = _authors(result.get("editors"))
    if not normalized.get("pages") and (normalized.get("page_start") or normalized.get("page_end")):
        normalized["pages"] = "–".join(part for part in (normalized.get("page_start"), normalized.get("page_end")) if part)
    return normalized


def without_accepted_page_doi(
    ref: dict, resolution: dict | None, source_metadata: Any, accepted: Any,
) -> tuple[Any, str | None]:
    """The metadata to check and store, and the DOI of the page the user accepted.

    Only a DOI that conflicts with the cited work is taken out, and only when
    the answer accepts a foreign identifier: it never describes the cited work.
    """
    doi = source_metadata.get("doi") if isinstance(source_metadata, dict) else None
    if not doi or FOREIGN_IDENTIFIER not in (accepted or ()):
        return source_metadata, None
    try:
        validate_source_metadata_identity(ref, resolution, {"doi": doi})
    except ValueError:
        return {key: value for key, value in source_metadata.items() if key != "doi"}, doi
    return source_metadata, None


def validate_source_metadata_identity(
    ref: dict, resolution: dict | None, source_metadata: dict,
) -> dict[str, Any]:
    """Keep operator-edited source metadata from changing the admitted work identity.

    Descriptive fields remain available to enrich the catalogue. Identifier,
    title, year, author, chapter, and edition fields are retained only when
    they agree with identity evidence already attached to the run. Validated
    strong Resolve metadata takes precedence over a citation's parsed display.
    """
    if not isinstance(ref, dict) or not isinstance(source_metadata, dict):
        raise ValueError("source metadata identity context is invalid")
    # Repository reference DTOs retain parsed identity evidence in the typed
    # bibliography snapshot; use the same context at staging and admission.
    ref = dict(ref)
    parsed = ref.get("bibliographic_parse")
    fields = parsed.get("fields") if isinstance(parsed, dict) else None
    if isinstance(fields, dict):
        for name, field in fields.items():
            if isinstance(field, dict) and "value" in field and ref.get(name) in (None, "", [], {}):
                ref[name] = field["value"]
    metadata = _normalize_metadata(source_metadata, {})
    resolved = resolution or {}
    if not isinstance(resolved, dict):
        raise ValueError("source metadata Resolve context is invalid")

    primary_identity = resolved.get("identity")
    strong_resolved = (
        resolved.get("status") == "resolved"
        and isinstance(primary_identity, dict)
        and primary_identity.get("is_strong") is True
        and primary_identity.get("class_") in {"global", "authority_local"}
    )
    resolved_identifier = resolved.get("resolved_identifier")
    if not isinstance(resolved_identifier, dict):
        resolved_identifier = {}
    identifiers: dict[str, set[str]] = {
        field: set() for field in (*_IDENTIFIER_FIELDS, "issn")
    }
    for field in identifiers:
        raw = ref.get(field)
        if raw not in (None, ""):
            identifiers[field].add(str(raw))
        for name in (f"canonical_{field}", field):
            raw = resolved.get(name)
            if raw not in (None, ""):
                identifiers[field].add(str(raw))
        if str(resolved_identifier.get("type") or "").casefold() == field:
            raw = resolved_identifier.get("value")
            if raw not in (None, ""):
                identifiers[field].add(str(raw))
        resolved_identity = resolved.get("identity")
        if (
            isinstance(resolved_identity, dict)
            and str(resolved_identity.get("scheme") or "").casefold() == field
        ):
            raw = resolved_identity.get("value")
            if raw not in (None, ""):
                identifiers[field].add(str(raw))

    canonicalizers = {
        "doi": content_store._canon_doi,
        "pmid": content_store._canon_pmid,
        "pmcid": content_store._canon_pmcid,
        "arxiv_id": content_store._canon_arxiv,
        "isbn": content_store._canon_isbn,
        "issn": lambda value: re.sub(r"[^0-9Xx]", "", str(value or "")).upper() or None,
    }
    for field, values in identifiers.items():
        value = metadata.get(field)
        if value in (None, ""):
            continue
        observed = canonicalizers[field](str(value))
        expected = {canonicalizers[field](item) for item in values}
        expected.discard(None)
        if expected and (len(expected) != 1 or observed not in expected):
            raise ValueError(f"source metadata {field} conflicts with the cited or resolved identity")
        if not expected:
            metadata.pop(field, None)

    expected_titles = [
        ref.get("title"), resolved.get("matched_title"),
        resolved.get("resolved_title"),
    ]
    recovered_titles = [resolved.get("matched_title"), resolved.get("resolved_title")]
    if strong_resolved and any(isinstance(value, str) and value.strip() for value in recovered_titles):
        expected_titles = recovered_titles
    expected_titles = [value for value in expected_titles if isinstance(value, str) and value.strip()]
    title = metadata.get("title")
    if title not in (None, ""):
        webpage_title_branding = False
        if (
            str(ref.get("source_kind") or "").strip().casefold() == "webpage_like"
            and str(source_metadata.get("source_kind") or "").strip().casefold() == "webpage_like"
        ):
            cited_url = ref.get("url")
            captured_url = source_metadata.get("url")

            def valid_http_url(value: Any) -> bool:
                if not isinstance(value, str) or not value.strip():
                    return False
                try:
                    parsed_url = urlsplit(value.strip())
                    return parsed_url.scheme.casefold() in {"http", "https"} and bool(parsed_url.hostname)
                except ValueError:
                    return False

            if (
                valid_http_url(cited_url)
                and valid_http_url(captured_url)
                and urlsplit(cited_url.strip()).path.rstrip("/")
                == urlsplit(captured_url.strip()).path.rstrip("/")
                and content_store._canon_url(cited_url) == content_store._canon_url(captured_url)
            ):
                title_prefix, separator, brand = str(title).partition(" | ")
                webpage_title_branding = bool(
                    separator
                    and title_prefix.strip()
                    and brand.strip()
                )
        if expected_titles and not all(
            _title_compatible(value, title)
            or (
                webpage_title_branding
                and " ".join(title_prefix.casefold().split())
                == " ".join(value.casefold().split())
            )
            for value in expected_titles
        ):
            raise ValueError("source metadata title conflicts with the cited or resolved identity")
        if not expected_titles:
            metadata.pop("title", None)

    expected_years = (
        [resolved.get("matched_year")]
        if strong_resolved and resolved.get("matched_year") is not None
        else [ref.get("year"), ref.get("ay_year"), resolved.get("matched_year")]
    )
    expected_years = [
        int(value) for value in expected_years
        if isinstance(value, (int, str)) and not isinstance(value, bool)
        and str(value).strip().isdigit() and 1 <= int(value) <= 9999
    ]
    year = metadata.get("year")
    if year is not None:
        if expected_years and any(year != value for value in expected_years):
            recorded_years = ", ".join(str(value) for value in sorted(set(expected_years)))
            raise ValueError(
                f"Source year conflict: supplied {year}; recorded {recorded_years}. "
                "Review metadata and reference."
            )
        if not expected_years:
            metadata.pop("year", None)

    recovered_people = _authors(resolved.get("matched_author_records") or resolved.get("matched_authors"))
    expected_people = recovered_people if strong_resolved and recovered_people else _authors(ref.get("authors"))
    if not expected_people:
        expected_people = recovered_people
    # A parsed surname hint is authoritative over display strings such as
    # "Smith J", whose final token is an initial rather than the family name.
    expected_surname = (
        _surname(recovered_people[0])
        if strong_resolved and recovered_people
        else _clean_text(ref.get("ay_surname") or ref.get("first_author_surname") or ref.get("first_author"))
        or (_surname(expected_people[0]) if expected_people else None)
    )
    incoming_people = metadata.get("authors") or []
    incoming_surname = _surname(incoming_people[0]) if incoming_people else None
    if incoming_surname:
        if expected_surname and content_store._norm_text(incoming_surname) != content_store._norm_text(expected_surname):
            raise ValueError("source metadata authors conflict with the cited or resolved identity")
        if not expected_surname:
            metadata.pop("authors", None)

    expected_kind = str(ref.get("source_kind") or "").strip().casefold()
    incoming_kind = str(metadata.get("source_kind") or "").strip().casefold()
    chapter_kinds = {"chapter", "chapter_like", "book_chapter"}
    if incoming_kind:
        if expected_kind and ((incoming_kind in chapter_kinds) != (expected_kind in chapter_kinds)):
            raise ValueError("source metadata source_kind conflicts with the cited work type")
        if not expected_kind:
            metadata.pop("source_kind", None)

    expected_booktitle = ref.get("booktitle")
    booktitle = metadata.get("booktitle")
    if booktitle not in (None, ""):
        if isinstance(expected_booktitle, str) and expected_booktitle.strip():
            if not _title_compatible(expected_booktitle, booktitle):
                raise ValueError("source metadata booktitle conflicts with the cited work")
        else:
            metadata.pop("booktitle", None)

    expected_edition = ref.get("edition")
    edition = metadata.get("edition")
    if edition not in (None, ""):
        if isinstance(expected_edition, str) and expected_edition.strip():
            if str(expected_edition).casefold() != str(edition).casefold():
                raise ValueError("source metadata edition conflicts with the cited work")
        else:
            metadata.pop("edition", None)

    # A page's URL and raw entry remain capture provenance. They must not add
    # a catalogue identity alias or replace the manuscript's original citation.
    metadata.pop("url", None)
    metadata.pop("raw_entry", None)
    return {
        key: value for key, value in metadata.items()
        if value not in (None, "", [], {})
    }


def _parsed_surname_of(author: dict[str, str], parsed: Any) -> str | None:
    """The parser's cited surname when it is this author's family name.

    Only an author without a structured family may match on whole words of the
    display name; with a family, a cited given name is never a surname.
    """
    surname = content_store._norm_text(parsed) if isinstance(parsed, str) else ""
    if not surname:
        return None
    family = content_store._norm_text(author.get("family") or "")
    if family:
        return parsed if surname == family else None
    shown = content_store._norm_text(author.get("name") or author.get("literal") or "")
    return parsed if f" {surname} " in f" {shown} " else None


def _identity_ref(ref: dict, metadata: dict[str, Any]) -> dict[str, Any]:
    result = dict(ref)
    for field in (*_IDENTIFIER_FIELDS, "url", "title", "year", "raw_entry", "source_kind", "booktitle", "edition"):
        value = metadata.get(field)
        if result.get(field) in (None, "") and value not in (None, ""):
            result[field] = value
    first_author = metadata["authors"][0] if metadata["authors"] else None
    if first_author:
        result["authors"] = metadata["authors"]
        # The parser/manual-review path may already have validated a surname
        # separately from a display-form author string such as "Doe J".
        # Keep that identity hint; derive one from structured metadata only
        # when no explicit surname was supplied. The citation parser records
        # the cited surname as text in ``first_author``; the display name's
        # last word would be the initials of a Vancouver/NLM author. It is
        # used only when it names this first author, so a wrong cited author
        # never replaces the provider's surname in the Library.
        surname = _clean_text(
            result.get("ay_surname") or result.get("first_author_surname")
            or _parsed_surname_of(first_author, result.get("first_author"))
        ) or _surname(first_author)
        if surname:
            result["first_author_surname"] = surname
            result["ay_surname"] = surname
    elif not (result.get("ay_surname") or result.get("first_author_surname")):
        # A closed byline the parser could not read in full carries the cited
        # surname in ``first_author`` but no ``authors`` list; use it as the
        # same surname hint, so reads and writes derive one weak key.
        cited = _clean_text(result.get("first_author"))
        if cited:
            result["first_author_surname"] = cited
            result["ay_surname"] = cited
    return result


def _metadata_rank(provenance: dict[str, Any] | None) -> tuple[int, str]:
    source = "manual" if provenance is None else str(
        provenance.get("kind") or provenance.get("provider") or provenance.get("method") or "manual"
    ).casefold()
    return _PROVENANCE_RANK.get(source, 10), source


def _provenance_row(value: dict | None) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("provenance must be an object")
    unknown = set(value) - _PROVENANCE_FIELDS
    if unknown:
        raise ValueError("unsupported provenance fields: " + ", ".join(sorted(unknown)))
    row: dict[str, Any] = {}
    for field in _PROVENANCE_TEXT:
        raw = value.get(field)
        if raw is not None and not isinstance(raw, str):
            raise ValueError(f"provenance field {field} must be text")
        row[field] = _clean_text(raw) if raw is not None else None
    score = value.get("match_score")
    if score is not None and (type(score) not in (float, int) or not 0 <= float(score) <= 1):
        raise ValueError("provenance match_score must be between 0 and 1")
    row["match_score"] = None if score is None else float(score)
    for field in ("response_sha256", "content_sha256"):
        digest = row[field]
        if digest is not None and not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"provenance {field} must be lowercase SHA-256")
    row["kind"] = _clean_text(value.get("kind"))
    row["recorded_at"] = content_store._now()
    return row


# When a record was made, not what it says.
_PROVENANCE_DATES = frozenset({"retrieved_at", "checked_at", "recorded_at"})


def _write_provenance(conn: sqlite3.Connection, work_id: str, value: dict[str, Any] | None) -> None:
    """Record where the work came from.

    Every analysis that uses a source says so again.  Among records that differ
    only in their dates the first and the latest are kept, so the history of a
    source does not grow with each use.
    """
    if value is None:
        return
    columns = (
        "kind", "provider", "method", "source_url", "retrieved_at", "origin", "import_filename",
        "identity_state", "resolution_basis", "status", "identity_scheme", "identity_value", "checked_at",
        "via", "response_sha256", "content_sha256", "existence_confidence", "identity_status",
        "match_signal", "match_score", "identity_note", "supplied_by", "supplied_via",
        "extraction_method", "content_version", "provenance_relation", "source_text_id", "library_item_id",
        "recorded_at",
    )
    all_values = {**value, "recorded_at": value.get("recorded_at") or content_store._now()}
    same = [column for column in columns if column not in _PROVENANCE_DATES]
    conn.execute(
        "DELETE FROM work_provenance WHERE provenance_id IN ("
        f"SELECT provenance_id FROM work_provenance WHERE work_id=? AND {' AND '.join(f'{c} IS ?' for c in same)} "
        "ORDER BY provenance_id LIMIT -1 OFFSET 1)",
        (work_id, *(all_values.get(column) for column in same)),
    )
    conn.execute(
        f"INSERT INTO work_provenance(work_id,{','.join(columns)}) VALUES({','.join('?' for _ in range(len(columns)+1))})",
        (work_id, *(all_values.get(column) for column in columns)),
    )


def _write_metadata(
    conn: sqlite3.Connection,
    work_id: str,
    metadata: dict[str, Any],
    source_rank: int,
    source: str,
    *,
    first_author_surname: str | None = None,
) -> None:
    row = conn.execute("SELECT metadata_rank FROM works WHERE work_id=?", (work_id,)).fetchone()
    if row is None:
        raise ValueError("library work disappeared during metadata update")
    trusted_update = source_rank >= int(row["metadata_rank"])
    columns = {field: metadata.get(field) for field in _METADATA_COLUMNS}
    # Title, year, identifiers and URL already have typed columns in works.
    columns.update({
        "title": metadata.get("title"), "year": metadata.get("year"),
        "doi": content_store._canon_doi(metadata.get("doi")), "pmid": metadata.get("pmid"),
        "arxiv_id": metadata.get("arxiv_id"), "pmcid": metadata.get("pmcid"),
        "isbn": content_store._canon_isbn(metadata.get("isbn")), "url": metadata.get("url"),
    })
    assignments: list[str] = []
    values: list[Any] = []
    for field, value in columns.items():
        if value in (None, ""):
            continue
        if trusted_update:
            assignments.append(f"{field}=?")
            values.append(value)
        else:
            assignments.append(f"{field}=COALESCE({field},?)")
            values.append(value)
    if trusted_update:
        assignments.extend(("metadata_rank=?", "metadata_source=?"))
        values.extend((source_rank, source))
    if assignments:
        values.append(work_id)
        conn.execute(f"UPDATE works SET {','.join(assignments)},updated_at=? WHERE work_id=?", (*values[:-1], content_store._now(), values[-1]))
    authors_changed = False
    for role in ("author", "editor"):
        authors = metadata["authors"] if role == "author" else metadata["editors"]
        if not authors:
            continue
        existing = int(conn.execute("SELECT COUNT(*) FROM work_authors WHERE work_id=? AND role=?", (work_id, role)).fetchone()[0])
        if trusted_update or not existing:
            conn.execute("DELETE FROM work_authors WHERE work_id=? AND role=?", (work_id, role))
            for ordinal, author in enumerate(authors):
                conn.execute(
                    "INSERT INTO work_authors(work_id,role,ordinal,name,given,family,particle,suffix,literal,orcid) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (work_id, role, ordinal, author["name"], author.get("given"), author.get("family"),
                     author.get("particle"), author.get("suffix"), author.get("literal"), author.get("orcid")),
                )
            authors_changed = authors_changed or role == "author"
    if authors_changed:
        first = metadata["authors"][0]
        surname = first_author_surname or _surname(first)
        conn.execute(
            "UPDATE works SET first_author_name=?,first_author_given=?,first_author_family=?,first_author_surname=?,updated_at=? WHERE work_id=?",
            (first["name"], first.get("given"), first.get("family"), surname, content_store._now(), work_id),
        )


def _read_metadata(conn: sqlite3.Connection, work: sqlite3.Row) -> dict[str, Any]:
    data = {field: work[field] for field in _METADATA_COLUMNS if work[field] is not None}
    for field in ("title", "year", *_IDENTIFIER_FIELDS, "url"):
        if work[field] is not None:
            data[field] = work[field]
    data["authors"] = [dict(row) for row in conn.execute(
        "SELECT name,given,family,particle,suffix,literal,orcid FROM work_authors WHERE work_id=? AND role='author' ORDER BY ordinal", (work["work_id"],)
    )]
    data["editors"] = [dict(row) for row in conn.execute(
        "SELECT name,given,family,particle,suffix,literal,orcid FROM work_authors WHERE work_id=? AND role='editor' ORDER BY ordinal", (work["work_id"],)
    )]
    if data["authors"]:
        first = data["authors"][0]
        data["first_author"] = first
        data["first_author_surname"] = work["first_author_surname"]
    return data


def _read_provenance(conn: sqlite3.Connection, work_id: str) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(
        "SELECT kind,provider,method,source_url,retrieved_at,origin,import_filename,identity_state,resolution_basis,status,identity_scheme,identity_value,checked_at,via,response_sha256,content_sha256,existence_confidence,identity_status,match_signal,match_score,identity_note,supplied_by,supplied_via,extraction_method,content_version,provenance_relation,source_text_id,library_item_id,recorded_at FROM work_provenance WHERE work_id=? ORDER BY provenance_id",
        (work_id,),
    )]


def _validate_link_context(context: Any) -> tuple[list[dict[str, str]], dict[str, str], Any, int | None]:
    if not isinstance(context, dict) or set(context) - _LINK_CONTEXT_FIELDS:
        raise ValueError("resolution link identity context is invalid")
    for field in ("expected_document_title", "official_document_relation", "first_author"):
        if context.get(field) is not None and not isinstance(context[field], str):
            raise ValueError(f"resolution link {field} must be text")
    if context.get("official") is not None and type(context["official"]) is not bool:
        raise ValueError("resolution official must be boolean")
    landing_url = context.get("landing_page_url")
    if landing_url is not None:
        if not isinstance(landing_url, str) or not landing_url or any(c.isspace() for c in landing_url):
            raise ValueError("resolution landing_page_url must be an HTTP(S) URL")
        try:
            parsed_landing = urlsplit(landing_url)
        except ValueError as exc:
            raise ValueError("resolution landing_page_url must be an HTTP(S) URL") from exc
        if parsed_landing.scheme.casefold() not in {"http", "https"} or not parsed_landing.hostname:
            raise ValueError("resolution landing_page_url must be an HTTP(S) URL")
    canonical_url = context.get("canonical_url")
    if canonical_url is not None:
        if not isinstance(canonical_url, str) or not canonical_url or any(char.isspace() for char in canonical_url):
            raise ValueError("resolution canonical_url must be an HTTP(S) URL")
        try:
            parsed_canonical_url = urlsplit(canonical_url)
        except ValueError as exc:
            raise ValueError("resolution canonical_url must be an HTTP(S) URL") from exc
        if parsed_canonical_url.scheme.casefold() not in {"http", "https"} or not parsed_canonical_url.hostname:
            raise ValueError("resolution canonical_url must be an HTTP(S) URL")
    authors = _authors(context.get("authors"))
    identifiers = context.get("identifiers") or {}
    if not isinstance(identifiers, dict) or any(not isinstance(key, str) or not isinstance(value, str) for key, value in identifiers.items()):
        raise ValueError("resolution link identifiers are invalid")
    confidence = context.get("source_confidence")
    if confidence is not None and (type(confidence) not in (float, int) or not 0 <= float(confidence) <= 1):
        raise ValueError("resolution link confidence is invalid")
    year = context.get("year")
    if year is not None and (type(year) is not int or not 1 <= year <= 9999):
        raise ValueError("resolution link year is invalid")
    if context.get("canonical_host") is not None and type(context.get("canonical_host")) is not bool:
        raise ValueError("resolution canonical_host must be boolean")
    return authors, identifiers, confidence, year


def _normalize_links(raw: Any, kind: str) -> list[dict[str, Any]]:
    if raw in (None, []):
        return []
    if not isinstance(raw, list):
        raise ValueError("resolution links must be a list")
    result = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - _LINK_FIELDS:
            raise ValueError("resolution link contains unsupported fields")
        url = _clean_text(item.get("url"))
        if not url:
            continue
        for field in ("intended_application", "availability", "site"):
            if item.get(field) is not None and not isinstance(item.get(field), str):
                raise ValueError(f"resolution link {field} must be text")
        context = item.get("identity_context") or {}
        authors, identifiers, confidence, year = _validate_link_context(context)
        if "identity_contexts" in item:
            contexts = item["identity_contexts"]
            if not isinstance(contexts, list) or not contexts:
                raise ValueError("resolution link identity contexts must be a nonempty list")
            for alternate in contexts:
                if not isinstance(alternate, dict):
                    raise ValueError("resolution link identity context is invalid")
                if not alternate:
                    raise ValueError("resolution link identity contexts must contain nonempty contexts")
                _validate_link_context(alternate)
        if "identity_context_conflict" in item and type(item["identity_context_conflict"]) is not bool:
            raise ValueError("resolution link identity context conflict must be boolean")
        if "provenance" in item:
            provenance = item["provenance"]
            if (
                not isinstance(provenance, list) or not provenance
                or any(not isinstance(value, str) or not value.strip() for value in provenance)
            ):
                raise ValueError("resolution link provenance is invalid")
        result.append({
            "kind": kind, "url": url,
            "content_type": _clean_text(item.get("content_type")),
            "intended_application": _clean_text(item.get("intended_application")),
            "availability": _clean_text(item.get("availability")),
            "site": _clean_text(item.get("site")),
            "relation": _clean_text(item.get("relation")), "version": _clean_text(item.get("version")),
            "content_version": _clean_text(item.get("content_version")),
            "license": _clean_text(item.get("license")), "title": _clean_text(item.get("title")),
            "source": _clean_text(item.get("source")), "discovered_via": _clean_text(item.get("discovered_via")),
            "identity_title": _clean_text(context.get("title")), "identity_year": year,
            "identity_provider": _clean_text(context.get("provider")),
            "identity_provider_record_id": _clean_text(context.get("provider_record_id")),
            "identity_source_confidence": None if confidence is None else float(confidence),
            "identity_canonical_host": context.get("canonical_host"),
            "identity_document_relation": _clean_text(context.get("document_relation")),
            "authors": authors, "identifiers": identifiers,
        })
    return result


def _title_compatible(left: Any, right: Any) -> bool:
    left_norm = content_store._norm_text(_clean_text(left) or "")
    right_norm = content_store._norm_text(_clean_text(right) or "")
    if not left_norm or not right_norm or left_norm == right_norm:
        return True
    left_words, right_words = set(left_norm.split()), set(right_norm.split())
    overlap = len(left_words & right_words) / max(1, len(left_words | right_words))
    return SequenceMatcher(a=left_norm, b=right_norm).ratio() >= 0.88 and overlap >= 0.75
