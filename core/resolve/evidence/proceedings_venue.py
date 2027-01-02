# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded report notices from pinned proceedings catalogues and records.

This producer is advisory only. It neither changes the selected Resolve result
nor treats absence from one catalogue as proof that a work does not exist.
"""

from __future__ import annotations

from html.parser import HTMLParser
import hashlib
import html
import re
import unicodedata
from urllib.parse import urljoin
from typing import Any, Callable

from core.parse.bibtex_fields import _read_closed_bibtex_fields
from core.resolve.biblio_values import _replace_integrity_field
from core.shared.proceedings_notice_contract import (
    ACM_CATALOGS,
    NEURIPS_TRACKS,
    PMLR_CATALOGS,
    neurips_record_hash,
)


_BIBTEX_TYPE = re.compile(r"\s*@\s*([A-Za-z][A-Za-z0-9_-]*)\s*[({]")
_YEAR = re.compile(r"(?:19|20)\d{2}\Z", re.ASCII)
_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.I)
_AUTHOR_PLACEHOLDER = re.compile(
    r"(?i)\bet\s+al\b|\band\s+others\b|\\(?:ldots|dots)|…|\.(?:\s*\.)+"
)
_ALLOWED_BIBTEX_FIELDS = {"title", "author", "booktitle", "year", "doi"}
_PROSE_AUTHOR_WORD = r"[^\W\d_]+(?:['’\-][^\W\d_]+)*\.?"
_PROSE_AUTHOR = re.compile(rf"{_PROSE_AUTHOR_WORD}(?:\s+{_PROSE_AUTHOR_WORD})+")
_OUT_OF_SCOPE_REFERENCE_FIELDS = {
    "arxiv_id", "arxiv", "pmid", "pmcid", "isbn", "url", "volume",
    "journal_volume", "issue", "edition", "version", "cited_version",
    "arxiv_version", "identifiers", "cited_coordinates", "track",
    "conference_track", "event_track", "proceedings_track", "pages",
    "page_range", "article_page_range", "article_number", "publisher",
}
_HTML_ACCEPT = "text/html,application/xhtml+xml"
_NEURIPS_HOST = "https://proceedings.neurips.cc"


def _norm(value: object) -> str:
    text = html.unescape(str(value or ""))
    text = "".join(
        char for char in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(char)
    )
    text = re.sub(r"[\u2010-\u2015]", "-", text)
    text = re.sub(r"(\w)-\s+(\w)", r"\1\2", text)
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _lossless_venue_key(value: object) -> str | None:
    if type(value) is not str:
        return None
    key = " ".join(value.casefold().split())
    return key or None


def _doi(value: object) -> str | None:
    if type(value) is not str or not value.strip():
        return None
    normalized = _DOI_PREFIX.sub("", value.strip()).strip().rstrip(".,;:]")
    return normalized.casefold() or None


def _literal(fields: dict[str, Any], name: str, *, required: bool = True) -> str | None:
    value = fields.get(name)
    if value is None:
        return None if not required else None
    parts, kinds = getattr(value, "parts", None), getattr(value, "kinds", None)
    if (
        type(parts) is not tuple or len(parts) != 1
        or type(kinds) is not tuple or len(kinds) != 1
        or kinds[0] not in {"braced", "quoted"}
        or type(parts[0]) is not str
    ):
        return None
    result = html.unescape(parts[0]).strip()
    return result or None


def _strip_outer_braces(value: str) -> str | None:
    text = value.strip()
    if not text.startswith("{"):
        return text
    depth = 0
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                return None
            if depth == 0:
                if index != len(text) - 1:
                    return text
                return text[1:-1].strip()
    return None if depth else text


def _author_tokens(value: object) -> tuple[str, ...] | None:
    if type(value) is not str:
        return None
    text = html.unescape(value).strip()
    if not text or _AUTHOR_PLACEHOLDER.search(text):
        return None
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.replace("’", "'").replace("‘", "'")
    text = re.sub(r"[\u2010-\u2015]", "-", text)
    if text.count(",") == 1:
        family, given = text.split(",")
        text = f"{given.strip()} {family.strip()}"
    if _PROSE_AUTHOR.fullmatch(text) is None:
        return None
    tokens = tuple(re.findall(r"[^\W\d_]+(?:['-][^\W\d_]+)*\.?", text, re.UNICODE))
    if len(tokens) < 2:
        return None
    if any(not re.search(r"[A-Za-z]", token) for token in tokens):
        return None
    # The first and family tokens must be full names. Initial-only first or
    # family names cannot establish an ordered byline match.
    if len(re.sub(r"[^A-Za-z]", "", tokens[0])) < 2:
        return None
    if len(re.sub(r"[^A-Za-z]", "", tokens[-1])) < 2:
        return None
    return tuple(token.rstrip(".").casefold() + ("." if token.endswith(".") else "")
                 for token in tokens)


def _author_signature(value: object) -> tuple[Any, ...] | None:
    tokens = _author_tokens(value)
    if tokens is None:
        return None
    middle = tokens[1:-1]
    substantive: list[str] = []
    initials: list[tuple[int, str]] = []
    for token in middle:
        letters = re.sub(r"[^a-z]", "", token)
        is_initial = bool(letters and (len(letters) == 1 or token.endswith(".")))
        if is_initial:
            initials.append((len(substantive), letters))
        else:
            substantive.append(token)
    return tokens[0].rstrip("."), tokens[-1].rstrip("."), tuple(substantive), tuple(initials)


def _author_names_compatible(left: object, right: object) -> bool:
    first, second = _author_signature(left), _author_signature(right)
    if first is None or second is None or first[:3] != second[:3]:
        return False
    return all(
        first[3][index] == second[3][index]
        for index in range(min(len(first[3]), len(second[3])))
    )


def _author_lists_compatible(left: object, right: object) -> bool:
    if (type(left) not in {list, tuple} or type(right) not in {list, tuple}
            or not left or len(left) != len(right)):
        return False
    left_keys = [_author_signature(name) for name in left]
    right_keys = [_author_signature(name) for name in right]
    if any(key is None for key in left_keys + right_keys):
        return False
    if len(set(left_keys)) != len(left_keys) or len(set(right_keys)) != len(right_keys):
        return False
    return all(_author_names_compatible(a, b) for a, b in zip(left, right))


def _bibtex_authors(value: str) -> list[str] | None:
    text = _strip_outer_braces(html.unescape(value))
    if not text or _AUTHOR_PLACEHOLDER.search(text):
        return None
    parts: list[str] = []
    start = 0
    depth = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                return None
        elif (depth == 0 and text[index:index + 3].casefold() == "and"
              and index > 0 and text[index - 1].isspace()
              and index + 3 < len(text) and text[index + 3].isspace()):
            part = _strip_outer_braces(text[start:index])
            if not part:
                return None
            parts.append(part)
            index += 3
            while index < len(text) and text[index].isspace():
                index += 1
            start = index
            continue
        index += 1
    if depth != 0:
        return None
    final = _strip_outer_braces(text[start:])
    if not final:
        return None
    parts.append(final)
    keys = [_author_signature(name) for name in parts]
    if any(key is None for key in keys) or len(set(keys)) != len(keys):
        return None
    return parts


def _verified_native_parse(ref: dict[str, Any], raw: str) -> dict[str, Any] | None:
    """Validate the stored Parse DTO against the current native reader output."""
    try:
        from core.parse.reference_readers import parse_entry, validate_parse

        supplied = ref.get("bibliographic_parse")
        current = parse_entry(raw)
        if type(supplied) is not dict or not validate_parse(supplied, raw):
            return None
    except (ImportError, TypeError, ValueError):
        return None
    if any(supplied.get(key) != current.get(key) for key in ("reader", "version", "status", "conflicts")):
        return None
    supplied_fields = supplied.get("fields")
    current_fields = current.get("fields")
    if type(supplied_fields) is not dict or type(current_fields) is not dict:
        return None
    # A reading saved before the printed names were read has everything but them.
    if any(supplied_fields.get(name) != value for name, value in current_fields.items()
           if name != "authors" or name in supplied_fields):
        return None
    extra = set(supplied_fields) - set(current_fields)
    if not extra <= {"doi", "url", "year"}:
        return None
    for name in extra:
        fact = supplied_fields.get(name)
        if (type(fact) is not dict
                or fact.get("rule") != "common-extractor:unique-literal-value"
                or fact.get("value") != ref.get(name)):
            return None
        spans = fact.get("spans")
        if type(spans) is not list or len(spans) != 1 or type(spans[0]) is not dict:
            return None
        start, end, raw_value = spans[0].get("start"), spans[0].get("end"), spans[0].get("raw_value")
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(raw)
                or type(raw_value) is not str or raw[start:end] != raw_value
                or raw_value != str(fact["value"])
                or len(list(re.finditer(re.escape(raw_value), raw))) != 1):
            return None
    return supplied


def _closed_proceedings_text(
    raw: str, native: dict[str, Any], *, library_reuse: bool = False,
) -> tuple[str, list[str], str, int] | None:
    """Use the native title span to delimit an explicit full proceedings citation."""
    fields = native["fields"]
    if native["reader"] != "generic-text" or set(fields) - {"authors"} != {"title", "year"}:
        return None
    title = fields["title"]["value"]
    spans = fields["title"]["spans"]
    if type(title) is not str or len(spans) != 1:
        return None
    start, end = spans[0]["start"], spans[0]["end"]
    prefix = re.fullmatch(r"\s*(.+?)\.\s+", raw[:start], re.S)
    suffix = re.fullmatch(r"\.\s+In\s+([^.,;]+?)\s+(\d{4})\.?\s*", raw[end:], re.I)
    if suffix is None and library_reuse:
        suffix = re.fullmatch(r"\.\s+([^.,;]+?)\.\s+(\d{4})\.\s*", raw[end:])
    year = fields["year"]["value"]
    if prefix is None or suffix is None or type(year) is not int or suffix[2] != str(year):
        return None
    authors = re.split(r"\s*,\s*(?:and\s+|&\s+)?|\s+(?:and|&)\s+", prefix[1], flags=re.I)
    if not all(_PROSE_AUTHOR.fullmatch(author) for author in authors):
        return None
    venue = suffix[1]
    if any(_norm(f"{venue} {year}") in {_norm(alias) for alias in spec.aliases}
           for (_, catalog_year), spec in ACM_CATALOGS.items() if catalog_year == year):
        venue = f"{venue} {year}"
    return title, authors, venue, year


def _citation_fields(
    ref: Any, *, stored: bool = False, library_reuse: bool = False,
) -> dict[str, Any] | None:
    if type(ref) is not dict:
        return None
    raw = ref.get("raw_entry")
    if type(raw) is not str or not raw or raw != unicodedata.normalize("NFC", raw):
        return None
    parse_present = "bibliographic_parse" in ref and (not stored or ref["bibliographic_parse"] is not None)
    native = _verified_native_parse(ref, raw) if parse_present else None
    bibtex_match = _BIBTEX_TYPE.match(raw)
    fields = None
    title = year_value = booktitle = doi_value = None
    authors = None
    native_proceedings = False
    is_bibtex = bool(bibtex_match)
    if is_bibtex:
        if bibtex_match.group(1).casefold() not in {"inproceedings", "conference"}:
            return None
        fields = _read_closed_bibtex_fields(raw)
        if fields is None or set(fields) - _ALLOWED_BIBTEX_FIELDS:
            return None
        title = _literal(fields, "title")
        author_value = _literal(fields, "author")
        booktitle = _literal(fields, "booktitle")
        year_value = _literal(fields, "year")
        if title is None or author_value is None or booktitle is None or year_value is None:
            return None
        authors = _bibtex_authors(author_value)
        if authors is None:
            return None
        if "doi" in fields:
            doi_value = _literal(fields, "doi")
            if doi_value is None:
                return None
        if parse_present and native is None:
            return None
    else:
        if native is None or native.get("status") != "parsed":
            return None
        plain = _closed_proceedings_text(raw, native, library_reuse=library_reuse)
        if plain is None:
            return None
        title, authors, booktitle, year_value = plain
        native_proceedings = True

    if not _YEAR.fullmatch(str(year_value)):
        return None
    year = int(year_value)
    if type(ref.get("year")) is not int or ref["year"] != year:
        return None
    if (type(ref.get("title")) is not str
            or not _titles_exactly_match(title, ref.get("title"))):
        return None
    ref_authors = ref.get("authors")
    # The persisted reference contains the original bibliography entry, but
    # omits the transient projected BibTeX author list.
    # The names read from this same prose are no second byline to compare with.
    own_reading = native_proceedings and ref_authors == (native["fields"].get("authors") or {}).get("value")
    verify_authors = not own_reading and (
        ref_authors is not None or (not native_proceedings and not stored))
    if verify_authors and not _author_lists_compatible(authors, ref_authors):
        return None
    if any(ref.get(key) not in (None, "", [], {}, ()) for key in _OUT_OF_SCOPE_REFERENCE_FIELDS):
        return None
    if doi_value is not None:
        if _doi(doi_value) is None or (
            ref.get("doi") not in (None, "") and _doi(ref.get("doi")) != _doi(doi_value)
        ):
            return None
    elif ref.get("doi") not in (None, ""):
        return None

    venue_values = [booktitle]
    for name in ("venue", "booktitle", "journal"):
        value = ref.get(name)
        if isinstance(value, str) and value.strip():
            venue_values.append(value)
    venue_keys = {_norm(value) for value in venue_values}
    if not venue_keys or "" in venue_keys:
        return None
    return {
        "title": title,
        "authors": list(authors),
        "year": year,
        "doi": _doi(doi_value),
        "venue_keys": venue_keys,
    }


def _citation(ref: Any, *, stored: bool = False) -> dict[str, Any] | None:
    values = _citation_fields(ref, stored=stored)
    if values is None:
        return None
    matches = []
    for key, spec in ACM_CATALOGS.items():
        if values["year"] != key[1]:
            continue
        aliases = {_norm(alias) for alias in spec.aliases}
        if values["venue_keys"] <= aliases:
            matches.append((key, spec))
    if len(matches) != 1:
        return None
    key, spec = matches[0]
    return {**values, "venue": key[0], "catalog": spec}


def _titles_exactly_match(
    left: str | None, right: str | None, *, allow_joined: bool = True,
) -> bool:
    try:
        from core.resolve.matching import titles

        return titles._titles_exactly_match(left, right, allow_joined=allow_joined)
    except (ImportError, TypeError, ValueError):
        return False


def _title_match_score(left: str | None, right: str | None) -> float | None:
    try:
        from core.resolve.matching import titles

        return titles._title_match_score(left, right)
    except (ImportError, TypeError, ValueError):
        return None


def _first_surname(value: object) -> str | None:
    tokens = _author_tokens(value)
    if tokens is None:
        return None
    return tokens[-1].rstrip(".")


def _selected_crossref(
    resolution: Any, citation: dict[str, Any], *, library_reuse: bool = False,
    terminal_prefix: bool = False, internal_gap: bool = False,
) -> tuple[str, list[str]] | None:
    if type(resolution) is not dict or resolution.get("status") != "resolved" or resolution.get("retracted") is True:
        return None
    if resolution.get("via") not in {"crossref", "crossref_metadata", "crossref+doi.org"}:
        return None
    identity = resolution.get("identity")
    identifier = resolution.get("resolved_identifier")
    if (type(identity) is not dict or identity.get("scheme") != "doi"
            or identity.get("is_strong") is not True
            or type(identity.get("value")) is not str
            or type(identifier) is not dict or identifier.get("type") != "doi"
            or type(identifier.get("value")) is not str
            or _doi(identity["value"]) is None
            or _doi(identity["value"]) != _doi(identifier["value"])):
        return None
    selected_doi = _doi(identity["value"])
    if citation["doi"] is not None and selected_doi != citation["doi"]:
        return None
    if (type(resolution.get("matched_title")) is not str
            or not _titles_exactly_match(
                citation["title"], resolution["matched_title"],
                allow_joined=not internal_gap,
            )
            or type(resolution.get("matched_year")) is not int
            or resolution["matched_year"] != citation["year"]):
        return None
    evidence = resolution.get("evidence_profile")
    adjudication = evidence.get("bibliographic_adjudication") if type(evidence) is dict else None
    if (type(adjudication) is not dict
            or adjudication.get("identity_status") != "identified"
            or adjudication.get("outcome") != "identified"
            or adjudication.get("check_status") != ("incomplete" if library_reuse else "complete")):
        return None
    if library_reuse and (
        adjudication.get("refutations") != []
        or evidence.get("checks_completed") != []
        or evidence.get("minimum_checks_completed") is not False
        or identifier.get("validated_via") != "crossref"
    ):
        return None
    authors = _crossref_neurips_receipt_authors(resolution, selected_doi, citation["year"])
    if authors is None:
        return None
    if not library_reuse:
        if internal_gap:
            authors_match = _closed_byline_gap(citation["authors"], authors) == "strict"
        elif terminal_prefix:
            authors_match = _terminal_author_prefix(citation["authors"], authors)
        else:
            authors_match = _author_lists_compatible(citation["authors"], authors)
        if not authors_match:
            return None
    return identity["value"], authors


def _crossref_neurips_receipt_authors(resolution, selected_doi, year):
    if _norm(resolution.get("matched_venue")) != _norm(
        f"Advances in Neural Information Processing Systems {year - 1987}",
    ):
        return None
    try:
        from core.selected_metadata_receipt import selected_metadata_receipt_matches

        receipt = selected_metadata_receipt_matches(resolution)
    except (ImportError, TypeError, ValueError):
        return None
    if (type(receipt) is not dict or receipt.get("provider") != "crossref"
            or receipt.get("record_identity", {}).get("scheme") != "doi"
            or _doi(receipt["record_identity"]["value"]) != _doi(selected_doi)
            or receipt.get("selected_title") != resolution["matched_title"]
            or receipt.get("venue_variants") != [{
                "metadata_field": "matched_venue",
                "source_field": "container-title[0]",
                "value": resolution.get("matched_venue"),
            }]):
        return None
    authors = receipt.get("author_projection")
    if (type(authors) is not dict or authors.get("projection_lossless") is not True
            or authors.get("order_preserved") is not True
            or authors.get("source_array_present") is not True
            or authors.get("source_field") != "author"
            or authors.get("source_item_count") != len(authors.get("records", []))):
        return None
    records = authors.get("records")
    if type(records) is not list or not records:
        return None
    selected_authors = [record.get("name") if type(record) is dict else None for record in records]
    if any(type(name) is not str or not name.strip() for name in selected_authors):
        return None
    return selected_authors


def _crossref_neurips_complete_receipt_authors(resolution, selected_doi, year):
    """Require a lossless Crossref byline with complete person-name records."""
    authors = _crossref_neurips_receipt_authors(resolution, selected_doi, year)
    if authors is None:
        return None
    try:
        from core.selected_metadata_receipt import selected_metadata_receipt_matches

        receipt = selected_metadata_receipt_matches(resolution)
    except (ImportError, TypeError, ValueError):
        return None
    projection = receipt.get("author_projection") if type(receipt) is dict else None
    records = projection.get("records") if type(projection) is dict else None
    if type(records) is not list or len(records) != len(authors):
        return None
    reconstructed = []
    for record, author in zip(records, authors):
        if (type(record) is not dict or not record.get("given") or not record.get("family")
                or record.get("literal") is not None):
            return None
        name = " ".join(
            part for part in (
                record.get("given"), record.get("particle"),
                record.get("family"), record.get("suffix"),
            ) if isinstance(part, str) and part.strip()
        )
        if _literal_author_keys([name]) != _literal_author_keys([author]):
            return None
        reconstructed.append(name)
    if _literal_author_keys(reconstructed) != _literal_author_keys(authors):
        return None
    return authors


class _CatalogParser(HTMLParser):
    """Read the complete ACM proceedings ToC layout used by the pinned pages."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.headers: list[str] = []
        self.sections: list[str] = []
        self.parents: list[str] = []
        self.records: list[dict[str, Any]] = []
        self.row: dict[str, Any] | None = None
        self.active: str | None = None
        self.parts: list[str] = []
        self.byline = False
        self.in_content = False
        self.invalid = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if tag == "div" and attributes.get("id") == "DLcontent":
            self.in_content = True
        if tag == "a" and "DLcitLink" in classes:
            href = attributes.get("href")
            if isinstance(href, str):
                self.parents.append(href.strip())
            else:
                self.invalid = True
        if tag == "a" and "DLtitleLink" in classes:
            if self.row is not None or not self.in_content or not self.sections:
                self.invalid = True
                return
            href = attributes.get("href")
            if not isinstance(href, str) or not href.strip():
                self.invalid = True
                return
            self.row = {"url": href.strip(), "title": "", "authors": []}
            self.active = "a"
            self.parts = []
        elif tag in {"h1", "h2"} and self.in_content is False and tag == "h1":
            self.active = tag
            self.parts = []
        elif tag == "h2" and self.in_content:
            self.active = tag
            self.parts = []
        elif tag == "ul" and "DLauthors" in classes:
            if self.row is None or self.byline:
                self.invalid = True
            self.byline = True
        elif tag == "li" and self.byline:
            self.active = "li"
            self.parts = []

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == self.active:
            value = " ".join("".join(self.parts).split())
            if tag == "h1":
                self.headers.append(value)
            elif tag == "h2":
                self.sections.append(value)
            elif tag == "a" and self.row is not None:
                self.row["title"] = value
            elif tag == "li" and self.row is not None:
                self.row["authors"].append(value)
            self.active = None
            self.parts = []
        if tag == "ul" and self.byline:
            self.byline = False
            if self.row is None:
                self.invalid = True
            else:
                self.records.append(self.row)
                self.row = None


def _parse_catalog(body: bytes, url: str, venue: str, year: int, spec) -> list[dict[str, Any]] | None:
    if not body or b"\x00" in body or not body.rstrip().lower().endswith(b"</body></html>"):
        return None
    try:
        text = body.decode("utf-8-sig", "strict")
        parser = _CatalogParser()
        parser.feed(text)
        parser.close()
    except (UnicodeError, ValueError):
        return None
    parent_url = f"https://dl.acm.org/doi/proceedings/{spec.volume_doi}"
    if (parser.invalid or parser.active is not None or parser.row is not None or parser.byline
            or parser.headers != [spec.heading]
            or parser.parents != [parent_url]
            or len(parser.sections) != spec.section_count
            or not parser.sections or parser.sections[-1] != spec.last_section
            or len(parser.records) != spec.record_count):
        return None
    record_route = re.compile(
        r"https://dl\.acm\.org/doi/" + re.escape(spec.volume_doi) + r"\.[0-9]+\Z"
    )
    seen: set[str] = set()
    for row in parser.records:
        absolute = urljoin(url, row["url"])
        if (not row["title"] or not row["authors"] or not all(row["authors"])
                or record_route.fullmatch(absolute) is None or absolute in seen):
            return None
        seen.add(absolute)
        row["url"] = absolute
        row["doi"] = absolute.removeprefix("https://dl.acm.org/doi/")
    return parser.records


class _NeurIPSIndexParser(HTMLParser):
    """Collect exact-title anchors from an official annual index."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.entries: list[dict[str, str | None]] = []
        self.current: dict[str, str | None] | None = None
        self.active = False
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        attributes = dict(attrs)
        if (attributes.get("title") or "").casefold() != "paper title":
            return
        self._finish()
        href = attributes.get("href")
        self.current = {"href": href.strip() if isinstance(href, str) else None, "title": ""}
        self.active = True
        self.parts = []

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.active:
            assert self.current is not None
            self.current["title"] = " ".join("".join(self.parts).split())
            self.active = False
            self.parts = []

    def _finish(self):
        if self.current is not None:
            self.entries.append(self.current)
            self.current = None

    def close(self):
        super().close()
        self._finish()


class _NeurIPSAuthorIndexParser(HTMLParser):
    """Collect title and author evidence only from the same closed list item."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.records: list[dict[str, Any]] = []
        self.orphan_titles: list[str] = []
        self.current: dict[str, Any] | None = None
        self.active: str | None = None
        self.active_in_record = False
        self.active_href: str | None = None
        self.parts: list[str] = []
        self.invalid = False

    def handle_starttag(self, tag, attrs):
        if self.active == "authors" or (self.active == "title" and tag == "a"):
            self.invalid = True
            return
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if tag == "li":
            if self.current is not None or self.active is not None:
                self.invalid = True
                return
            self.current = {
                "title": None, "href": None, "authors": None,
                "title_count": 0, "author_count": 0, "closed": False,
            }
        elif tag == "a" and (attributes.get("title") or "").casefold() == "paper title":
            if self.active is not None:
                self.invalid = True
                return
            self.active = "title"
            self.active_in_record = self.current is not None
            self.active_href = attributes.get("href")
            self.parts = []
            if self.current is not None:
                self.current["title_count"] += 1
                if self.current["title_count"] > 1:
                    self.invalid = True
        elif tag == "span" and "paper-authors" in classes:
            if self.active is not None:
                self.invalid = True
                return
            self.active = "authors"
            self.active_in_record = self.current is not None
            self.active_href = None
            self.parts = []
            if self.current is not None:
                self.current["author_count"] += 1

    def handle_data(self, data):
        if self.active is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if ((tag == "a" and self.active == "title")
                or (tag == "span" and self.active == "authors")):
            value = " ".join("".join(self.parts).split())
            if self.active_in_record and self.current is not None:
                if self.active == "title":
                    self.current["title"] = value
                    self.current["href"] = self.active_href
                else:
                    self.current["authors"] = value
            elif self.active == "title":
                self.orphan_titles.append(value)
            self.active = None
            self.active_in_record = False
            self.active_href = None
            self.parts = []
        if tag == "li" and self.current is not None:
            if self.active is not None:
                self.invalid = True
            self.current["closed"] = True
            self.records.append(self.current)
            self.current = None

    def close(self):
        super().close()
        if self.active is not None or self.current is not None:
            self.invalid = True


def _index_landing(body: bytes, title: str, year: int) -> str | None:
    if not body or b"\x00" in body or not body.rstrip().lower().endswith(b"</html>"):
        return None
    try:
        parser = _NeurIPSIndexParser()
        parser.feed(body.decode("utf-8-sig", "strict"))
        parser.close()
    except (UnicodeError, ValueError):
        return None
    exact = [
        row for row in parser.entries
        if isinstance(row.get("title"), str) and _titles_exactly_match(title, row["title"])
    ]
    if len(exact) != 1 or not exact[0].get("href"):
        return None
    index_url = f"{_NEURIPS_HOST}/paper/{year}"
    try:
        landing_url = urljoin(index_url, exact[0]["href"])
    except ValueError:
        return None
    dataset_alias = re.fullmatch(
        rf"https://proceedings\.neurips\.cc/paper_files/paper/{year}/hash/"
        r"([a-f0-9]{32})-Abstract-Datasets_and_Benchmarks\.html",
        landing_url,
    )
    if dataset_alias is not None:
        # The annual index's track-specific alias resolves to the canonical
        # public landing route without the track suffix. The landing record
        # must independently attest the Datasets and Benchmarks track below.
        landing_url = (
            f"{_NEURIPS_HOST}/paper_files/paper/{year}/hash/"
            f"{dataset_alias.group(1)}-Abstract.html"
        )
    if neurips_record_hash(landing_url, year) is None:
        return None
    path = landing_url.rsplit("/", 1)[-1]
    if path.endswith("-Abstract-Conference.html"):
        return landing_url
    if path.endswith("-Abstract.html"):
        return landing_url
    return None


def _neurips_index_author_byline(
    body: bytes, title: str, year: int, selected_authors: list[str],
    *, strict_title: bool = False,
) -> dict[str, Any] | None:
    """Bind a complete ordered byline to one canonical row in the annual index."""
    if not body or b"\x00" in body or not body.rstrip().lower().endswith(b"</html>"):
        return None
    try:
        parser = _NeurIPSAuthorIndexParser()
        parser.feed(body.decode("utf-8-sig", "strict"))
        parser.close()
    except (UnicodeError, ValueError):
        return None
    if parser.invalid:
        return None
    matches = [
        row for row in parser.records
        if isinstance(row.get("title"), str) and _titles_exactly_match(
            title, row["title"], allow_joined=not strict_title,
        )
    ]
    if (len(matches) != 1 or any(
        _titles_exactly_match(title, orphan, allow_joined=not strict_title)
        for orphan in parser.orphan_titles
    )):
        return None
    row = matches[0]
    byline = row.get("authors")
    if (row.get("closed") is not True or row.get("title_count") != 1
            or row.get("author_count") != 1 or type(byline) is not str
            or not byline.strip() or type(row.get("href")) is not str
            or not row["href"].strip()):
        return None
    published_authors = [name.strip() for name in byline.split(",")]
    published_keys = _literal_author_keys(published_authors)
    selected_keys = _literal_author_keys(selected_authors)
    if (published_keys is None or selected_keys is None or len(published_authors) < 2
            or published_keys != selected_keys):
        return None
    try:
        record_url = urljoin(f"{_NEURIPS_HOST}/paper/{year}", row["href"])
    except (TypeError, ValueError):
        return None
    if neurips_record_hash(record_url, year) is None:
        return None
    return {"url": record_url, "authors": published_authors}


class _PublicationParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, list[str]] = {}
        self.tracks: list[str] = []
        self.in_track = False
        self.track_parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "meta":
            name = attributes.get("name")
            value = attributes.get("content")
            if isinstance(name, str) and name.startswith("citation_") and isinstance(value, str):
                self.meta.setdefault(name, []).append(value.strip())
        if tag == "span" and "paper-track" in (attributes.get("class") or "").split():
            if self.in_track:
                self.tracks.append("")
            self.in_track = True
            self.track_parts = []

    def handle_data(self, data):
        if self.in_track:
            self.track_parts.append(data)

    def handle_endtag(self, tag):
        if tag == "span" and self.in_track:
            self.tracks.append(" ".join("".join(self.track_parts).split()))
            self.in_track = False
            self.track_parts = []


def _parse_publication(body: bytes, url: str, year: int, doi: str, title: str) -> dict[str, Any] | None:
    if not body or b"\x00" in body or not body.rstrip().lower().endswith(b"</html>"):
        return None
    paper_hash = neurips_record_hash(url, year)
    if paper_hash is None:
        return None
    try:
        parser = _PublicationParser()
        parser.feed(body.decode("utf-8-sig", "strict"))
        parser.close()
    except (UnicodeError, ValueError):
        return None
    meta = parser.meta
    try:
        actual_title = meta["citation_title"]
        authors = meta["citation_author"]
        date = meta["citation_publication_date"]
        journal = meta["citation_journal_title"]
        volume = meta["citation_volume"]
        pdf_url = meta["citation_pdf_url"]
        doi_values = meta["citation_doi"]
    except KeyError:
        return None
    if (len(actual_title) != 1 or not actual_title[0] or not authors or not all(authors)
            or len(date) != 1 or re.fullmatch(rf"{year}-\d{{2}}-\d{{2}}", date[0]) is None
            or journal != ["Advances in Neural Information Processing Systems"]
            or volume != [str(year - 1987)] or len(pdf_url) != 1 or len(doi_values) != 1
            or len(parser.tracks) != 1):
        return None
    if not _titles_exactly_match(title, actual_title[0]) or _doi(doi_values[0]) != _doi(doi):
        return None
    track_value = parser.tracks[0]
    track = NEURIPS_TRACKS.get(track_value)
    if track is None:
        return None
    track_code, pdf_suffix = track
    expected_pdf = (
        f"{_NEURIPS_HOST}/paper_files/paper/{year}/file/{paper_hash}"
        f"-Paper{pdf_suffix}.pdf"
    )
    parsed_path = url.rsplit("/", 1)[-1]
    if ((track_code == "main_conference" and not parsed_path.endswith("-Abstract-Conference.html"))
            or (track_code == "datasets_and_benchmarks" and not parsed_path.endswith("-Abstract.html"))
            or pdf_url[0] != expected_pdf):
        return None
    return {
        "title": actual_title[0],
        "authors": authors,
        "year": year,
        "track": track_code,
        "url": url,
        "pdf_url": expected_pdf,
    }


def _get_bytes(get: Callable[..., Any], url: str) -> tuple[bytes, str] | None:
    try:
        response = get(url, accept=_HTML_ACCEPT)
    except Exception:
        return None
    if (type(response) is not tuple or len(response) != 3
            or type(response[0]) is not int or response[0] != 200
            or type(response[1]) is not bytes or not response[1]
            or type(response[2]) is not str or response[2] != url):
        return None
    if b"\x00" in response[1]:
        return None
    return response[1], hashlib.sha256(response[1]).hexdigest()


def _catalog_candidate_exists(
    citation: dict[str, Any], catalog_records: list[dict[str, Any]], selected_doi: str,
) -> bool:
    try:
        from core.resolve.matching import titles

        warn_threshold = titles.TITLE_WARN_MAX
        mismatch_threshold = titles.TITLE_MISMATCH_MAX
    except (ImportError, AttributeError, TypeError, ValueError):
        return True
    first_author = _first_surname(citation["authors"][0]) if citation["authors"] else None
    for record in catalog_records:
        exact = _titles_exactly_match(citation["title"], record["title"])
        score = _title_match_score(citation["title"], record["title"])
        candidate_first = _first_surname(record["authors"][0]) if record["authors"] else None
        if (
            _doi(record["doi"]) == selected_doi
            or exact
            or (score is not None and score >= warn_threshold)
            or (score is not None and score >= mismatch_threshold and first_author is not None
                and first_author == candidate_first)
        ):
            return True
    return False


def _pmlr_catalog_rows(body, spec, year):
    from core.resolve.providers.pmlr import _canonical_landing_slug, _paper_entries

    try:
        records = _paper_entries(body.decode("utf-8", "strict"), spec.url, year)
    except (UnicodeError, ValueError):
        return None
    if len(records) != spec.record_count or any(
        not row["title"] or not row["authors"]
        or not _canonical_landing_slug(row["landing"], spec.volume)
        for row in records
    ):
        return None
    return [
        {**row, "authors": [name.strip() for name in row["authors"].split(",")], "doi": None}
        for row in records
    ]


def matches_pmlr_venue_notice(ref, notice, catalog_body, publication, selected_doi, result):
    """Recheck the citation binding when a PMLR venue advisory is saved."""
    consulted = notice["consulted_catalog"]
    spec = PMLR_CATALOGS.get((consulted["venue"], consulted["year"]))
    citation = _citation_fields(ref, stored=True, library_reuse=True)
    authors = _crossref_neurips_receipt_authors(result, selected_doi, consulted["year"])
    if (
        spec is None or citation is None or citation["year"] != consulted["year"]
        or authors is None or not _author_lists_compatible(authors, publication["authors"])
        or not _author_lists_compatible(citation["authors"], authors)
        or not citation["venue_keys"] <= spec.aliases
        or citation["doi"] not in (None, _doi(selected_doi))
        or not _titles_exactly_match(citation["title"], publication["title"])
        or not _author_lists_compatible(citation["authors"], publication["authors"])
    ):
        return False
    records = _pmlr_catalog_rows(catalog_body, spec, citation["year"])
    return records is not None and not _catalog_candidate_exists(citation, records, selected_doi)


def _documented_neurips(citation, doi, authors, get):
    year, title = citation["year"], citation["title"]
    index = _get_bytes(get, f"{_NEURIPS_HOST}/paper/{year}")
    url = _index_landing(index[0], title, year) if index else None
    landing = _get_bytes(get, url) if url is not None else None
    if landing is None:
        return None
    body, digest = landing
    publication = _parse_publication(body, url, year, doi, title)
    if publication is None or not _author_lists_compatible(authors, publication["authors"]):
        return None
    return publication, body, digest


def _closed_byline_gap(cited, published):
    """Return strict and possible internal gaps without asserting name aliases."""
    if not 2 <= len(cited) < len(published):
        return None
    positions = []
    for author in cited:
        matches = [i for i, name in enumerate(published) if _author_names_compatible(author, name)]
        if len(matches) != 1:
            return None
        positions.append(matches[0])
    if (
        positions != sorted(set(positions))
        or positions[0] != 0 or positions[-1] != len(published) - 1
        or _author_signature(cited[0]) != _author_signature(published[0])
    ):
        return None
    if all(
        _author_signature(author) == _author_signature(published[position])
        for author, position in zip(cited, positions)
    ):
        return "strict"
    return "shorter_byline"


def _literal_author_keys(authors):
    """Keep accents and initials; normalize only explicit name formatting."""
    if type(authors) not in {list, tuple} or not authors:
        return None
    keys = []
    for author in authors:
        if type(author) is not str or _author_signature(author) is None:
            return None
        name = unicodedata.normalize("NFC", html.unescape(author)).strip()
        if name.count(",") == 1:
            family, given = name.split(",")
            name = f"{given.strip()} {family.strip()}"
        if _PROSE_AUTHOR.fullmatch(name) is None:
            return None
        keys.append(" ".join(name.casefold().split()))
    return keys if len(set(keys)) == len(keys) else None


def _terminal_author_prefix(cited, published):
    left, right = _literal_author_keys(cited), _literal_author_keys(published)
    return (left is not None and right is not None
            and len(left) < len(right) and left == right[:len(left)])


def _terminal_citation_fields(ref, *, lossless_venue: bool = False, strict_title: bool = False):
    """Consume closed BibTeX or its lossless native Parse projection."""
    raw = ref.get("raw_entry")
    if type(raw) is not str or raw != unicodedata.normalize("NFC", raw):
        return None
    if _BIBTEX_TYPE.match(raw):
        if _verified_native_parse(ref, raw) is None:
            return None
        citation = _citation_fields(ref)
        if (citation is None or _literal_author_keys(ref.get("authors"))
                != _literal_author_keys(citation["authors"])):
            return None
        if strict_title and not _titles_exactly_match(
            citation["title"], ref.get("title"), allow_joined=False,
        ):
            return None
        if lossless_venue:
            fields = _read_closed_bibtex_fields(raw)
            booktitle = _literal(fields, "booktitle") if fields is not None else None
            venue_values = [booktitle]
            venue_values.extend(
                ref.get(key) for key in ("venue", "booktitle", "journal")
                if isinstance(ref.get(key), str) and ref[key].strip()
            )
            keys = {_lossless_venue_key(value) for value in venue_values}
            if None in keys:
                return None
            citation["venue_keys"] = keys
        return citation

    from core.parse.reference_readers import (
        literal_bibtex_cited_authors, literal_bibtex_cited_venue, parse_entry, validate_parse,
    )

    proof = ref.get("bibliographic_parse")
    if (type(proof) is not dict or proof.get("status") != "parsed"
            or proof.get("conflicts") or not validate_parse(proof, raw)):
        return None
    current = parse_entry(raw)
    if any(proof.get(key) != current.get(key) for key in ("reader", "version", "status", "conflicts")):
        return None
    fields = proof["fields"]
    byline, venue = fields.get("authors"), fields.get("booktitle")
    if (type(byline) is dict and byline.get("rule") == "bibtex-literal-authors"
            and type(venue) is dict and venue.get("rule") == "bibtex-literal-booktitle"):
        authors, booktitle = byline["value"], venue["value"]
        if (any(span["raw_value"] != author for span, author in zip(byline["spans"], authors))
                or len(venue["spans"]) != 1 or venue["spans"][0]["raw_value"] != booktitle):
            return None
    else:
        authors = literal_bibtex_cited_authors(proof, raw)
        booktitle = literal_bibtex_cited_venue(proof, raw)
        if (proof.get("cited_venue") or {}).get("field") != "booktitle":
            return None
    if _literal_author_keys(authors) is None or not booktitle:
        return None
    if ref.get("authors") and _literal_author_keys(ref["authors"]) != _literal_author_keys(authors):
        return None
    title, year = ref.get("title"), ref.get("year")
    if (type(title) is not str or not title or type(year) is not int
            or not _YEAR.fullmatch(str(year))
            or fields.get("title", {}).get("value") != title
            or fields.get("year", {}).get("value") != year):
        return None
    doi = ref.get("doi")
    if doi not in (None, "") and _doi(doi) is None:
        return None
    expected = f"{' and '.join(authors)}. {title}. {booktitle}. {year}"
    if doi:
        expected += f". doi:{doi}"
    if raw != expected + "." or any(
        ref.get(key) not in (None, "", [], {}, ()) for key in _OUT_OF_SCOPE_REFERENCE_FIELDS
    ):
        return None
    venues = {booktitle, *(ref.get(key) for key in ("venue", "booktitle", "journal")
                             if isinstance(ref.get(key), str) and ref[key].strip())}
    venue_key = _lossless_venue_key if lossless_venue else _norm
    return {"title": title, "authors": authors, "year": year,
            "doi": _doi(doi), "venue_keys": {venue_key(value) for value in venues}}


def terminal_neurips_author_notice(ref, resolution, get, *, library_reuse=False):
    """Report a closed cited prefix only after same-edition publisher proof.

    Qualification precedes network access. Neither the selected work nor its
    existence/adjudication is changed by this post-Resolve observation.
    """
    if type(ref) is not dict or type(resolution) is not dict:
        return {}
    if (resolution.get("status") != "resolved"
            or resolution.get("via") not in {"crossref", "crossref_metadata", "crossref+doi.org"}):
        return {}
    citation = _terminal_citation_fields(ref)
    if (citation is None or not citation["venue_keys"] <= {
        "neurips", "nips", "advances in neural information processing systems",
    }):
        return {}
    integrity = resolution.get("bibliographic_integrity")
    if (type(integrity) is not dict or type(integrity.get("fields")) is not dict
            or integrity.get("source_identity") != "identified"
            or integrity.get("status") == "IDENTITY_CONFLICT"
            or any(field.get("status") == "identity_conflict"
                   for field in integrity["fields"].values() if type(field) is dict)):
        return {}
    selected = _selected_crossref(
        resolution, citation, library_reuse=library_reuse, terminal_prefix=True,
    )
    if selected is None:
        return {}
    doi, authors = selected
    if not _terminal_author_prefix(citation["authors"], authors):
        return {}
    proof = _documented_neurips(citation, doi, authors, get)
    if proof is None:
        return {}
    publication, _body, _digest = proof
    if (_literal_author_keys(authors) != _literal_author_keys(publication["authors"])
            or not _terminal_author_prefix(citation["authors"], publication["authors"])):
        return {}
    return {"bibliographic_integrity": _replace_integrity_field(integrity, "authors", {
        "cited": "; ".join(citation["authors"]),
        "observed": "; ".join(publication["authors"]),
        "status": "mismatch", "reason": "authors_terminal_omission_corroborated_edition",
        "provenance": {
            "provider": "neurips_search", "record_scheme": "url",
            "record_value": publication["url"], "metadata_field": "citation_author",
        },
    })}


def crossref_neurips_internal_author_notice(ref, resolution, get):
    """Warn on a closed internal Crossref byline gap corroborated by the annual index."""
    if type(ref) is not dict or type(resolution) is not dict:
        return {}
    integrity = resolution.get("bibliographic_integrity")
    fields = integrity.get("fields") if type(integrity) is dict else None
    authors_field = fields.get("authors") if type(fields) is dict else None
    if (
        type(fields) is not dict
        or integrity.get("status") != "UNVERIFIED"
        or integrity.get("source_identity") != "identified"
        or type(authors_field) is not dict
        or authors_field.get("status") != "unverified"
        or authors_field.get("reason") != "author_list_count_difference"
        or any(
            type(field) is dict and field.get("status") in {"mismatch", "identity_conflict"}
            for name, field in fields.items() if name != "authors"
        )
        or any(
            type(field) is dict and field.get("status") == "identity_conflict"
            for field in fields.values()
        )
    ):
        return {}
    citation = _terminal_citation_fields(
        ref, lossless_venue=True, strict_title=True,
    )
    if (citation is None or citation["doi"] is not None or not citation["venue_keys"] <= {
        "neurips", "nips", "advances in neural information processing systems",
    }):
        return {}
    selected = _selected_crossref(resolution, citation, internal_gap=True)
    if selected is None:
        return {}
    selected_doi, selected_authors = selected
    receipt_authors = _crossref_neurips_complete_receipt_authors(
        resolution, selected_doi, citation["year"],
    )
    if (receipt_authors is None
            or _literal_author_keys(receipt_authors) != _literal_author_keys(selected_authors)
            or _closed_byline_gap(citation["authors"], receipt_authors) != "strict"):
        return {}
    index_url = f"{_NEURIPS_HOST}/paper/{citation['year']}"
    index = _get_bytes(get, index_url)
    if index is None:
        return {}
    index_body, _index_digest = index
    publication = _neurips_index_author_byline(
        index_body, citation["title"], citation["year"], receipt_authors,
        strict_title=True,
    )
    if publication is None:
        return {}
    return {"bibliographic_integrity": _replace_integrity_field(integrity, "authors", {
        "cited": "; ".join(citation["authors"]),
        "observed": "; ".join(publication["authors"]),
        "status": "mismatch",
        "reason": "authors_internal_omission_corroborated_edition",
        "provenance": {
            "provider": "neurips_search", "record_scheme": "url",
            "record_value": publication["url"], "metadata_field": "paper-authors",
        },
    })}


def library_neurips_review(ref, resolution, get):
    """Compare the current citation with an independently corroborated Library edition."""
    citation = _citation_fields(ref, library_reuse=True)
    if citation is None:
        return {}
    venues, year = citation["venue_keys"], citation["year"]
    neurips = venues <= {"neurips", "nips", "advances in neural information processing systems"}
    spec = PMLR_CATALOGS.get(("AISTATS", year))
    aistats = spec is not None and venues <= spec.aliases
    if not neurips and not aistats:
        return {}
    selected = _selected_crossref(resolution, citation, library_reuse=True)
    if selected is None:
        return {}
    doi, selected_authors = selected
    cited_authors = citation["authors"]
    if aistats:
        if not _author_lists_compatible(cited_authors, selected_authors):
            return {}
        catalog = _get_bytes(get, spec.url)
        if catalog is None or catalog[1] != spec.index_sha256:
            return {}
        records = _pmlr_catalog_rows(catalog[0], spec, year)
        if records is None or _catalog_candidate_exists(citation, records, doi):
            return {}
    else:
        selected_gap = _closed_byline_gap(cited_authors, selected_authors)
        if selected_gap is None:
            return {}

    proof = _documented_neurips(citation, doi, selected_authors, get)
    if proof is None:
        return {}
    publication, body, digest = proof
    if aistats:
        if not _author_lists_compatible(cited_authors, publication["authors"]):
            return {}
        return _venue_evidence(
            {**citation, "venue": "AISTATS", "catalog": spec}, *catalog,
            publication["url"], "NeurIPS", publication["track"], body, digest,
        )
    published_gap = _closed_byline_gap(cited_authors, publication["authors"])
    if published_gap is None:
        return {}
    strict = selected_gap == published_gap == "strict"
    integrity = resolution["bibliographic_integrity"]
    return {"bibliographic_integrity": _replace_integrity_field(
        {**integrity, "source_identity": "identified"}, "authors", {
            "cited": "; ".join(cited_authors), "observed": "; ".join(publication["authors"]),
            "status": "mismatch" if strict else "unverified",
            "reason": (
                "authors_internal_omission_corroborated_edition" if strict
                else "author_list_shorter_than_corroborated_edition"
            ),
            "provenance": {
                "provider": "neurips_search", "record_scheme": "url",
                "record_value": publication["url"], "metadata_field": "citation_author",
            },
        },
    )}


def proceedings_venue_notice(
    ref: dict[str, Any],
    resolution: dict[str, Any],
    get: Callable[..., Any],
) -> dict[str, Any]:
    """Return one bounded ACM proceedings notice and its source evidence.

    ``get`` must be the audited resolver ``_get_bytes_with_final_url`` seam.
    Any missing, redirected, incomplete, malformed or ambiguous evidence yields
    an empty observation. The provider never changes identity or verdict data.
    """
    if type(ref) is not dict or type(resolution) is not dict:
        return {}
    supported_years = {key[1] for key in ACM_CATALOGS}
    if type(ref.get("year")) is not int or ref["year"] not in supported_years:
        return {}
    if resolution.get("status") != "resolved" or resolution.get("via") not in {
        "crossref", "crossref_metadata", "crossref+doi.org", "openalex_search",
    }:
        return {}
    citation = _citation(ref)
    if citation is None:
        return {}
    preprint = None
    if resolution["via"] == "openalex_search":
        from .preprint_edition import selected_preprint, titles_match

        preprint = selected_preprint(resolution)
        if preprint is None:
            return {}
        selected_doi = f"10.48550/arxiv.{preprint[0]}"
        selected_authors = preprint[1]
        if (citation["doi"] not in (None, selected_doi)
                or not titles_match(citation["title"], resolution["matched_title"])
                or not _author_lists_compatible(citation["authors"], selected_authors)):
            return {}
    else:
        selected = _selected_crossref(resolution, citation)
        if selected is None:
            return {}
        selected_doi, selected_authors = selected

    catalog_response = _get_bytes(get, citation["catalog"].url)
    if catalog_response is None:
        return {}
    catalog_body, catalog_sha = catalog_response
    if catalog_sha != citation["catalog"].index_sha256:
        return {}
    catalog_records = _parse_catalog(
        catalog_body,
        citation["catalog"].url,
        citation["venue"],
        citation["year"],
        citation["catalog"],
    )
    if catalog_records is None or _catalog_candidate_exists(citation, catalog_records, selected_doi):
        return {}

    if preprint is not None:
        from .preprint_edition import corroborate_icml

        documented = corroborate_icml(citation, resolution, preprint, get)
        if documented is None:
            return {}
        article_url, evidence = documented
        return _venue_evidence(
            citation, catalog_body, catalog_sha, article_url, "ICML", "main_conference",
            evidence, hashlib.sha256(evidence).hexdigest(),
        )

    proof = _documented_neurips(citation, selected_doi, selected_authors, get)
    if proof is None:
        return {}
    publication, landing_body, landing_sha = proof
    if not _author_lists_compatible(citation["authors"], publication["authors"]):
        return {}

    return _venue_evidence(
        citation, catalog_body, catalog_sha, publication["url"], "NeurIPS",
        publication["track"], landing_body, landing_sha,
    )


def _venue_evidence(citation, catalog_body, catalog_sha, url, publication_venue, track, body, body_sha):
    notice = {
        "status": "no_match_in_consulted_proceedings",
        "consulted_catalog": {
            "url": citation["catalog"].url,
            "venue": citation["venue"],
            "year": citation["year"],
            "index_sha256": catalog_sha,
            "record_count": citation["catalog"].record_count,
        },
        "documented_publication": {
            "url": url,
            "venue": publication_venue,
            "year": citation["year"],
            "track": track,
            "record_sha256": body_sha,
        },
    }
    return {
        "venue_notice": notice,
        "venue_notice_payloads": {
            catalog_sha: catalog_body,
            body_sha: body,
        },
    }
