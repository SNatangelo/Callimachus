"""Deterministic BibTeX and RIS import/export for the persistent catalogue."""
from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from core.app.library import catalog, catalog_metadata
from core.fetch.storage import content_store


class BibliographyError(ValueError):
    """A bibliography file is malformed or cannot be represented safely."""

    def __init__(self, message: str, *, reason_code: str | None = None,
                 reason_params: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.reason_params = dict(reason_params or {})


_IDENTIFIER_FIELDS = {"doi": "DOI", "pmid": "PMID", "pmcid": "PMCID", "arxiv_id": "arXiv ID", "isbn": "ISBN", "url": "URL"}


def _refuse_identity_conflict(conn: Any, index: int, identity: dict[str, Any]) -> None:
    """Refuse an entry whose identifier already names a different work.

    The work may be in the Library already or come from an earlier entry of the
    same file: either way the entry would rewrite that work's title, authors
    and year under an identifier that is not its own.
    """
    identifier = catalog.conflicting_identifier(conn, identity)
    if identifier is not None:
        scheme, _, value = identifier.partition(":")
        field = _IDENTIFIER_FIELDS[scheme]
        value = str(identity.get("url") or value) if scheme == "url" else value  # As written in the file.
        raise BibliographyError(
            f"bibliography record {index}: its {field} {value} already names "
            "another work; the file was not imported",
            reason_code="bibliography_identity_conflict",
            reason_params={"record": index, "field": field, "value": value},
        )


_MONTHS = {
    "jan": "January", "feb": "February", "mar": "March", "apr": "April",
    "may": "May", "jun": "June", "jul": "July", "aug": "August",
    "sep": "September", "oct": "October", "nov": "November", "dec": "December",
}
_BIB_FIELD_MAP = {
    "title": "title", "subtitle": "subtitle", "journal": "journal",
    "journaltitle": "journal", "journal_abbrev": "journal_abbrev",
    "shortjournal": "journal_abbrev", "volume": "volume", "number": "issue",
    "issue": "issue", "pages": "pages", "page": "pages", "year": "year",
    "date": "publication_date", "publication_date": "publication_date",
    "booktitle": "booktitle", "publisher": "publisher", "address": "publisher_place",
    "location": "publisher_place", "edition": "edition", "series": "series",
    "chapter": "chapter", "url": "url", "website": "website", "abstract": "abstract",
    "language": "language", "note": "note", "doi": "doi", "pmid": "pmid",
    "pmcid": "pmcid", "arxiv_id": "arxiv_id", "isbn": "isbn", "issn": "issn",
}


def _skip_space(text: str, index: int, *, commas: bool = False) -> int:
    while index < len(text) and (text[index].isspace() or (commas and text[index] == ",")):
        index += 1
    return index


def _read_group(text: str, index: int, opening: str, closing: str) -> tuple[str, int]:
    if index >= len(text) or text[index] != opening:
        raise BibliographyError("expected a balanced value group")
    start = index + 1
    depth = 1
    index += 1
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if opening == '"' and char == "{":
            nested, index = _read_group(text, index, "{", "}")
            continue
        if char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return text[start:index], index + 1
        index += 1
    raise BibliographyError("unterminated BibTeX value group")


def _read_entry_group(text: str, index: int, opening: str, closing: str) -> tuple[str, int]:
    start = index + 1
    depth = 1
    braces = 0
    quoted = False
    escaped = False
    index += 1
    while index < len(text):
        char = text[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif not quoted and opening == "{" and char == "{":
            depth += 1
        elif not quoted and opening == "{" and char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index], index + 1
        elif not quoted and opening == "(" and char == "{":
            braces += 1
        elif not quoted and opening == "(" and char == "}":
            braces = max(0, braces - 1)
        elif not quoted and braces == 0 and char == opening:
            depth += 1
        elif not quoted and braces == 0 and char == closing:
            depth -= 1
            if depth == 0:
                return text[start:index], index + 1
        index += 1
    raise BibliographyError("unterminated BibTeX entry")


def _read_atom(text: str, index: int, closing: str, macros: dict[str, str]) -> tuple[str, int]:
    index = _skip_space(text, index)
    if index >= len(text):
        raise BibliographyError("missing BibTeX field value")
    if text[index] == "{":
        return _read_group(text, index, "{", "}")
    if text[index] == '"':
        return _read_group(text, index, '"', '"')
    start = index
    while index < len(text) and text[index] not in ",#}" and text[index] != closing and not text[index].isspace():
        if text[index] == "\\" and index + 1 < len(text):
            index += 2
        else:
            index += 1
    atom = text[start:index].strip()
    if not atom:
        raise BibliographyError("empty BibTeX field value")
    return macros.get(atom.casefold(), atom), index


def _read_value(text: str, index: int, closing: str, macros: dict[str, str]) -> tuple[str, int]:
    pieces: list[str] = []
    while True:
        atom, index = _read_atom(text, index, closing, macros)
        pieces.append(atom)
        index = _skip_space(text, index)
        if index < len(text) and text[index] == "#":
            index += 1
            continue
        return "".join(pieces).strip(), index


def _split_top_level(value: str, token: str) -> list[str]:
    result: list[str] = []
    start = 0
    depth = 0
    escaped = False
    index = 0
    lower = value.casefold()
    while index < len(value):
        char = value[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth = max(0, depth - 1)
        elif depth == 0 and lower.startswith(token.casefold(), index):
            result.append(value[start:index].strip())
            index += len(token)
            start = index
            continue
        index += 1
    result.append(value[start:].strip())
    return [item for item in result if item]


def _strip_outer_braces(value: str) -> str:
    value = value.strip()
    if value.startswith("{") and value.endswith("}"):
        return value[1:-1].strip()
    return value


def _person(value: str) -> dict[str, str]:
    raw = value.strip()
    if raw.startswith("{") and raw.endswith("}"):
        literal = _strip_outer_braces(raw)
        return {"name": literal, "literal": literal}
    parts = [part.strip() for part in _split_top_level(raw, ",")]
    if len(parts) >= 2:
        family_words = _strip_outer_braces(parts[0]).split()
        particles: list[str] = []
        while len(family_words) > 1 and family_words[0][:1].islower():
            particles.append(family_words.pop(0))
        family = " ".join(family_words)
        suffix = _strip_outer_braces(parts[1]) if len(parts) >= 3 else ""
        given = _strip_outer_braces(parts[-1])
        return {key: value for key, value in {
            "name": " ".join(part for part in (given, family) if part),
            "given": given, "family": family, "particle": " ".join(particles), "suffix": suffix,
        }.items() if value}
    clean = _strip_outer_braces(raw)
    words = clean.split()
    if len(words) <= 1:
        return {"name": clean, "literal": clean}
    particles = []
    while len(words) > 2 and words[-2][:1].islower():
        particles.insert(0, words.pop(-2))
    family = words[-1]
    given = " ".join(words[:-1])
    particle = " ".join(particles)
    family_name = " ".join(part for part in (particle, family) if part)
    return {key: value for key, value in {
        "name": " ".join(part for part in (given, family_name) if part),
        "given": given, "family": family, "particle": particle,
    }.items() if value}


def _parse_bibtex(text: str) -> list[dict[str, Any]]:
    macros = dict(_MONTHS)
    records: list[dict[str, Any]] = []
    keys: set[str] = set()
    index = 0
    while index < len(text):
        at = text.find("@", index)
        if at < 0:
            if text[index:].strip():
                raise BibliographyError("unexpected text outside BibTeX entries")
            break
        if text[index:at].strip():
            raise BibliographyError("unexpected text outside BibTeX entries")
        index = at + 1
        match = re.match(r"[A-Za-z][A-Za-z0-9_-]*", text[index:])
        if not match:
            raise BibliographyError("BibTeX entry has no type")
        entry_type = match.group(0).casefold()
        index += match.end()
        index = _skip_space(text, index)
        if index >= len(text) or text[index] not in "{":
            if index >= len(text) or text[index] != "(":
                raise BibliographyError("BibTeX entry has no opening delimiter")
        opening = text[index]
        closing = "}" if opening == "{" else ")"
        index += 1
        if entry_type in {"comment", "preamble"}:
            _body, index = _read_entry_group(text, index - 1, opening, closing)
            continue
        if entry_type == "string":
            name_match = re.match(r"\s*([A-Za-z][A-Za-z0-9_-]*)\s*=", text[index:])
            if not name_match:
                raise BibliographyError("malformed BibTeX string macro")
            macro = name_match.group(1).casefold()
            index += name_match.end()
            value, index = _read_value(text, index, closing, macros)
            index = _skip_space(text, index)
            if index < len(text) and text[index] == ",":
                index = _skip_space(text, index + 1)
            if index >= len(text) or text[index] != closing:
                raise BibliographyError("malformed BibTeX string macro terminator")
            macros[macro] = value
            index += 1
            continue
        body, index = _read_entry_group(text, index - 1, opening, closing)
        comma = None
        nesting = 0
        quoted = False
        escaped = False
        for pos, char in enumerate(body):
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"' and nesting == 0:
                quoted = not quoted
            elif not quoted and char == "{":
                nesting += 1
            elif not quoted and char == "}":
                nesting -= 1
            elif not quoted and nesting == 0 and char == ",":
                comma = pos
                break
        if comma is None:
            raise BibliographyError("BibTeX entry has no citation key")
        key = body[:comma].strip()
        if not key or key in keys:
            raise BibliographyError("BibTeX citation key is empty or duplicated")
        keys.add(key)
        fields: dict[str, str] = {}
        pos = comma + 1
        while pos < len(body):
            pos = _skip_space(body, pos, commas=True)
            if pos >= len(body):
                break
            field_match = re.match(r"[A-Za-z][A-Za-z0-9_-]*\s*=", body[pos:])
            if not field_match:
                raise BibliographyError(f"malformed BibTeX field in {key}")
            field_name = field_match.group(0).split("=", 1)[0].strip().casefold()
            pos += field_match.end()
            value, pos = _read_value(body, pos, closing, macros)
            fields[field_name] = value
            pos = _skip_space(body, pos)
            if pos < len(body):
                if body[pos] != ",":
                    raise BibliographyError(f"malformed BibTeX field separator in {key}")
                pos = _skip_space(body, pos + 1)
        records.append(_bib_record(entry_type, key, fields, text[at:index]))
    if not records:
        raise BibliographyError("bibliography file contains no records")
    return records


def _bib_record(entry_type: str, key: str, fields: dict[str, str], raw: str) -> dict[str, Any]:
    metadata: dict[str, Any] = {"entry_type": entry_type, "raw_entry": raw.strip()}
    for name, value in fields.items():
        target = _BIB_FIELD_MAP.get(name)
        if target:
            metadata[target] = value
    for person_field in ("author", "editor"):
        if fields.get(person_field):
            metadata["authors" if person_field == "author" else "editors"] = [
                _person(name) for name in _split_top_level(fields[person_field], " and ")
            ]
    metadata["source_kind"] = "chapter" if entry_type in {"incollection", "inbook", "inproceedings"} else entry_type
    if metadata.get("year") and str(metadata["year"]).isdigit():
        metadata["year"] = int(metadata["year"])
    return metadata


_RIS_TYPE = {
    "JOUR": "article", "JFULL": "article", "BOOK": "book", "CHAP": "incollection",
    "CONF": "inproceedings", "CPAPER": "inproceedings", "RPRT": "report",
    "THES": "thesis", "ELEC": "online", "WEB": "online", "GEN": "misc",
}


def _parse_ris(text: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    current: dict[str, list[str]] | None = None
    current_raw: list[str] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        match = re.match(r"^([A-Z0-9]{2})\s{2}-\s?(.*)$", line)
        if match:
            tag, value = match.group(1), match.group(2).strip()
            if tag == "TY":
                if current is not None:
                    raise BibliographyError(f"nested RIS record at line {line_number}")
                current = {}
                current["TY"] = [value]
                current_raw = [line]
            elif current is None:
                raise BibliographyError(f"RIS field outside a record at line {line_number}")
            else:
                current_raw.append(line)
                if tag == "ER":
                    records.append(_ris_record(current, "\n".join(current_raw)))
                    current = None
                    current_raw = []
                else:
                    current.setdefault(tag, []).append(value)
            continue
        if line[:1].isspace() and current is not None:
            if current_raw:
                previous = current_raw[-1]
                current_raw[-1] = previous + "\n" + line.strip()
            for values in reversed(list(current.values())):
                values[-1] += " " + line.strip()
                break
            else:
                raise BibliographyError(f"orphan RIS continuation at line {line_number}")
            continue
        raise BibliographyError(f"malformed RIS line {line_number}")
    if current is not None:
        raise BibliographyError("RIS record is missing ER terminator")
    if not records:
        raise BibliographyError("bibliography file contains no records")
    return records


def _ris_record(fields: dict[str, list[str]], raw: str) -> dict[str, Any]:
    first = lambda *tags: next((fields[tag][0] for tag in tags if fields.get(tag)), None)
    record_type = first("TY") or "GEN"
    entry_type = _RIS_TYPE.get(record_type.upper(), "misc")
    metadata: dict[str, Any] = {"entry_type": entry_type, "source_kind": "chapter" if record_type.upper() == "CHAP" else entry_type, "raw_entry": raw}
    title = first("TI", "T1")
    if title:
        metadata["title"] = title
    venue = first("T2", "JF", "JO")
    if venue:
        if record_type.upper() in {"JOUR", "JFULL"}:
            metadata["journal"] = venue
        else:
            metadata["booktitle"] = venue
    for tags, field in (
        (("PY", "Y1"), "year"), (("VL",), "volume"), (("IS",), "issue"),
        (("PB",), "publisher"), (("CY",), "publisher_place"), (("UR",), "url"),
        (("AB",), "abstract"), (("LA",), "language"), (("N1",), "note"),
        (("DO",), "doi"), (("SN",), "isbn"),
    ):
        value = first(*tags)
        if value:
            metadata[field] = int(value[:4]) if field == "year" and value[:4].isdigit() else value
    start, end = first("SP"), first("EP")
    if start or end:
        metadata["page_start"], metadata["page_end"] = start, end
        metadata["pages"] = "-".join(part for part in (start, end) if part)
    authors = [*fields.get("AU", []), *fields.get("A1", [])]
    if authors:
        metadata["authors"] = [_person(author) for author in authors]
    editors = [*fields.get("ED", []), *fields.get("A2", [])]
    if editors:
        metadata["editors"] = [_person(editor) for editor in editors]
    if first("SN") and ";" in first("SN"):
        isbn, issn = (part.strip() for part in first("SN").split(";", 1))
        metadata["isbn"] = isbn or None
        metadata["issn"] = issn or None
    return metadata


def _load_records(path: str | os.PathLike[str]) -> tuple[list[dict[str, Any]], str, str]:
    source = Path(path).expanduser()
    try:
        text = source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise BibliographyError("bibliography file cannot be read as UTF-8") from exc
    suffix = source.suffix.casefold()
    if suffix == ".bib" or (not suffix and text.lstrip().startswith("@")):
        return _parse_bibtex(text), "bibtex", source.name
    if suffix == ".ris" or (not suffix and re.search(r"(?m)^TY\s{2}-", text)):
        return _parse_ris(text), "ris", source.name
    raise BibliographyError("bibliography file must have a .bib or .ris extension")


def import_file(
    path: str | os.PathLike[str],
    run_dir: str,
    *,
    environ: dict[str, str] | None = None,
    before_mutation: Callable[[], None] | None = None,
    after_mutation: Callable[[], None] | None = None,
) -> dict[str, Any]:
    records, format_name, filename = _load_records(path)
    prepared: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for index, record in enumerate(records, 1):
        try:
            ref = {
                key: record[key] for key in (
                    "title", "year", "doi", "pmid", "pmcid", "arxiv_id", "isbn", "issn",
                    "url", "authors", "raw_entry", "source_kind", "booktitle", "edition",
                ) if record.get(key) not in (None, "")
            }
            metadata = catalog_metadata._normalize_metadata(record, ref)
            identity = catalog_metadata._identity_ref(ref, metadata)
            if not content_store.identity_aliases_for_ref(identity):
                raise ValueError("entry has no stable catalogue identity")
            prepared.append((identity, metadata))
        except (TypeError, ValueError) as exc:
            raise BibliographyError(f"bibliography record {index} is invalid: {exc}") from exc
    if before_mutation is not None:
        before_mutation()
    conn = content_store._connect(run_dir, environ)
    created: set[str] = set()
    work_ids: set[str] = set()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = {row[0] for row in conn.execute("SELECT work_id FROM works")}
        for index, (identity, metadata) in enumerate(prepared, 1):
            _refuse_identity_conflict(conn, index, identity)
            work_id, _identity_key = content_store._upsert_work(conn, identity, metadata=metadata)
            source_rank, source = catalog_metadata._metadata_rank({"kind": f"{format_name}_import"})
            catalog_metadata._write_metadata(conn, work_id, metadata, source_rank, source)
            catalog_metadata._write_provenance(conn, work_id, catalog_metadata._provenance_row({
                "kind": f"{format_name}_import", "provider": "bibliography_file",
                "origin": filename, "import_filename": filename,
            }))
            work_ids.add(work_id)
        created = work_ids - existing
        conn.commit()
    except Exception as exc:
        if conn.in_transaction:
            conn.rollback()
        if isinstance(exc, BibliographyError):
            raise
        raise BibliographyError("bibliography import was rejected without changes") from exc
    finally:
        conn.close()
    if after_mutation is not None:
        after_mutation()
    return {
        "format": format_name, "records": len(records), "works_created": len(created),
        "works_updated": len(work_ids - created), "works": len(work_ids), "errors": 0,
    }


def _bib_escape(value: Any) -> str:
    text = str(value or "").strip()
    chars = list(text)
    stack: list[int] = []
    escaped = False
    for index, char in enumerate(chars):
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "{":
            stack.append(index)
        elif char == "}":
            if stack:
                stack.pop()
            else:
                chars[index] = r"\}"
    for index in stack:
        chars[index] = r"\{"
    return "".join(chars)


def _person_name(person: Any) -> str:
    if isinstance(person, dict):
        if person.get("literal"):
            return str(person["literal"])
        return " ".join(str(person.get(field) or "").strip() for field in ("given", "particle", "family", "suffix") if person.get(field)) or str(person.get("name") or "")
    return str(person or "")


def _bib_person_name(person: Any) -> str:
    if not isinstance(person, dict) or person.get("literal"):
        return _person_name(person)
    family = " ".join(str(person.get(field) or "").strip() for field in ("particle", "family") if person.get(field))
    given = str(person.get("given") or "").strip()
    suffix = str(person.get("suffix") or "").strip()
    if family and given:
        return f"{family}, {suffix}, {given}" if suffix else f"{family}, {given}"
    return _person_name(person)


def _format_bibtex(item: dict[str, Any]) -> str:
    metadata = item.get("metadata") or {}
    entry_type = re.sub(r"[^a-z0-9_-]", "", str(metadata.get("entry_type") or "misc").casefold()) or "misc"
    key = str(item.get("doi") or item.get("pmid") or item.get("work_id") or "reference")
    key = re.sub(r"[^A-Za-z0-9:_-]", "_", key)
    fields: list[tuple[str, Any]] = []
    for name in (
        "title", "subtitle", "author", "editor", "journal", "journal_abbrev", "volume", "issue",
        "pages", "year", "publication_date", "booktitle", "publisher", "publisher_place", "edition",
        "series", "chapter", "url", "website", "access_date", "abstract", "language", "note",
        "doi", "pmid", "pmcid", "arxiv_id", "isbn", "issn",
    ):
        if name == "author":
            value = metadata.get("authors")
            value = " and ".join(_bib_person_name(person) for person in value or [])
        elif name == "editor":
            value = metadata.get("editors")
            value = " and ".join(_bib_person_name(person) for person in value or [])
        else:
            value = metadata.get(name)
        if value not in (None, "", []):
            fields.append((name, value))
    lines = [f"@{entry_type}{{{key},"]
    lines.extend(f"  {name} = {{{_bib_escape(value)}}}," for name, value in fields)
    if len(lines) > 1:
        lines[-1] = lines[-1].rstrip(",")
    else:
        lines[0] += "}"
        return lines[0]
    lines.append("}")
    return "\n".join(lines)


_RIS_OUT_TYPE = {
    "article": "JOUR", "journal_article": "JOUR", "book": "BOOK", "incollection": "CHAP",
    "inbook": "CHAP", "inproceedings": "CONF", "report": "RPRT", "thesis": "THES",
    "online": "ELEC", "webpage": "ELEC",
}


def _format_ris(item: dict[str, Any]) -> str:
    metadata = item.get("metadata") or {}
    entry_type = str(metadata.get("entry_type") or "misc").casefold()
    rows = [("TY", _RIS_OUT_TYPE.get(entry_type, "GEN"))]
    title = metadata.get("title")
    if title:
        rows.append(("TI", title))
    rows.extend(("AU", _person_name(person)) for person in metadata.get("authors", []))
    rows.extend(("ED", _person_name(person)) for person in metadata.get("editors", []))
    venue = metadata.get("journal") or metadata.get("booktitle")
    if venue:
        rows.append(("T2", venue))
    for field, tag in (
        ("year", "PY"), ("volume", "VL"), ("issue", "IS"), ("publisher", "PB"),
        ("publisher_place", "CY"), ("url", "UR"), ("doi", "DO"), ("abstract", "AB"),
        ("language", "LA"), ("note", "N1"),
    ):
        if metadata.get(field) not in (None, ""):
            rows.append((tag, metadata[field]))
    if metadata.get("pages"):
        pages = str(metadata["pages"])
        start, separator, end = pages.partition("-")
        rows.append(("SP", start))
        if separator and end:
            rows.append(("EP", end))
    if metadata.get("isbn") or metadata.get("issn"):
        rows.append(("SN", "; ".join(str(metadata[key]) for key in ("isbn", "issn") if metadata.get(key))))
    rows.append(("ER", ""))
    return "\n".join(f"{tag}  - {value}" if value != "" else f"{tag}  -" for tag, value in rows)


def export_file(
    path: str | os.PathLike[str], run_dir: str, *, environ: dict[str, str] | None = None,
    work_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Write the whole catalogue, or only ``work_ids`` when a selection is given."""
    if work_ids is not None and not work_ids:
        raise BibliographyError("no works selected for export")
    destination = Path(path).expanduser().absolute()
    suffix = destination.suffix.casefold()
    if suffix == ".bib":
        format_name, formatter = "bibtex", _format_bibtex
    elif suffix == ".ris":
        format_name, formatter = "ris", _format_ris
    else:
        raise BibliographyError("export path must end in .bib or .ris")
    storage_root = Path(content_store.storage_root(run_dir, environ)).resolve()
    if destination.resolve(strict=False).is_relative_to(storage_root):
        raise BibliographyError("bibliography destination cannot be inside the content store")
    page = catalog.inventory(run_dir, environ=environ, limit=None)
    if work_ids is not None:
        selected = {str(work_id) for work_id in work_ids}
        page["items"] = [item for item in page["items"] if item.get("work_id") in selected]
    content = "\n\n".join(formatter(item) for item in page["items"]) + ("\n" if page["items"] else "")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=destination.parent, prefix=".bibliography-", suffix=".tmp", delete=False) as stream:
            temporary = stream.name
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    except OSError as exc:
        if temporary:
            Path(temporary).unlink(missing_ok=True)
        raise BibliographyError("bibliography export could not be written") from exc
    return {"format": format_name, "records": len(page["items"]), "path": str(destination)}
