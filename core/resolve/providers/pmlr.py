#!/usr/bin/env python3
# core/resolve/providers/pmlr.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Official Proceedings of Machine Learning Research (PMLR) fetch provider.

The PMLR catalogue is the authority for mapping a conference/year to its
volume.  Paper URLs are only emitted after a title match on that volume and,
when both sides expose it, a first-author match.
"""

from __future__ import annotations

import html
from html.parser import HTMLParser
import re
import unicodedata
import urllib.parse

try:
    from core.parse.bibtex_fields import _read_closed_bibtex_fields
    from core.selected_metadata_receipt import build_selected_metadata_receipt
except ImportError:  # direct execution
    from parse.bibtex_fields import _read_closed_bibtex_fields
    from selected_metadata_receipt import build_selected_metadata_receipt
from ..matching.authors import _expand_german_umlauts, _name_family
from ..word_lists import record_list
from ._pmlr_pages import CATALOG_URL, _catalog_volumes, _paper_entries, is_listing_page

NAME = "pmlr"
RESOLVE_NAME = "pmlr_search"
OPTIONAL_STAGE = True
CANONICAL_COMPANION = True
RECOVER_NON_RECORD = True
MANIFEST = {"canonical_hosts": ["proceedings.mlr.press", "www.pmlr.org"]}
_OFFICIAL_HOST = "proceedings.mlr.press"
_RESOLVE_PAGE_CACHE: dict[str, str] = {}
_NUMBERED_ICML = re.compile(r"\b(\d+)(?:st|nd|rd|th) (?:international conference on machine learning|icml)\b")

_VENUES = {
    record["conference"]: record["names"]
    for record in record_list("curated_records", "pmlr_conferences", ("conference", "names"))}


def _norm(value: object) -> str:
    text = html.unescape(str(value or ""))
    text = "".join(
        char for char in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(char)
    )
    text = re.sub(r"[\u2010-\u2015]", "-", text)
    text = re.sub(r"(\w)-\s+(\w)", r"\1\2", text)
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def _year(ref: dict) -> int | None:
    try:
        value = int(ref.get("year") or 0)
    except (TypeError, ValueError):
        return None
    return value if 1900 <= value <= 2100 else None


def _venue(ref: dict) -> str | None:
    raw = " ".join(str(ref.get(key) or "") for key in ("venue", "journal", "raw_entry", "url"))
    normalized = _norm(raw)
    for name, markers in _VENUES.items():
        if any(_norm(marker) in normalized for marker in markers):
            return name
    return "pmlr" if "proceedings machine learning research" in normalized else None


def _first_author(ref: dict) -> set[str]:
    for key in ("ay_surname", "surname", "first_author_surname", "first_author"):
        forms = _family_forms(ref.get(key))
        if forms:
            return forms
    raw = str(ref.get("raw_entry") or "")
    title = str(ref.get("title") or "")
    if title:
        match = re.search(re.escape(title), raw, re.I)
        if match:
            raw = raw[:match.start()]
    first = re.split(r"\s+(?:and|&)\s+|,|;", raw, maxsplit=1)[0]
    return _family_forms(first) if len(_norm(first).split()) >= 2 else set()


def _author_surname(value: object) -> str | None:
    first = re.split(r"\s+(?:and|&)\s+|,|;", html.unescape(str(value or "")), maxsplit=1)[0]
    first = re.sub(r"(\w)[-\u2010-\u2015]\s+(\w)", r"\1\2", first)  # line-wrapped name
    # "Shuai LI" ends in a surname written in capitals, not in initials.
    first = re.sub(r"[^\W\d_]{2,}", lambda m: m[0].title() if m[0].isupper() else m[0], first)
    return _name_family(first) or None


def _family_forms(value: object) -> set[str]:
    """The first surname as written, and with ä/ö/ü written ae/oe/ue."""
    text = str(value or "")
    return {key for key in map(_author_surname, (text, _expand_german_umlauts(text))) if key}


def _volume_from_ref(ref: dict) -> int | None:
    for key in ("volume", "journal_volume"):
        try:
            value = int(ref.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return value
    raw = str(ref.get("raw_entry") or "")
    match = re.search(
        r"(?:PMLR|Proceedings of Machine Learning Research)\s*"
        r"(?:,?\s*(?:volume|vol\.?))?\s*(\d{1,4})\b",
        raw,
        re.I,
    )
    if not match:
        return None
    value = int(match.group(1))
    # ``PMLR, 2020`` is publisher + publication year, not volume 2020.
    return None if 1900 <= value <= 2100 else value


def _volume_matches(volume: dict, venue: str | None, year: int | None) -> bool:
    label = _norm(volume.get("label"))
    if year is not None and str(year) not in label:
        return False
    if venue and venue != "pmlr" and not any(_norm(marker) in label for marker in _VENUES[venue]):
        return False
    return True


def _matches(ref: dict, entry: dict) -> bool:
    if _norm(ref.get("title")) != _norm(entry.get("title")):
        return False
    cited_year, entry_year = _year(ref), entry.get("year")
    if cited_year is not None and entry_year is not None and cited_year != entry_year:
        return False
    cited, listed = _first_author(ref), _family_forms(entry.get("authors"))
    return not (cited and listed and not cited & listed)


def _pdf_url(landing: str) -> str:
    parsed = urllib.parse.urlparse(landing)
    path = re.sub(r"\.html?$", ".pdf", parsed.path, flags=re.I)
    return urllib.parse.urlunparse(parsed._replace(path=path))


def candidate_items(ref: dict, **kwargs) -> list[dict]:
    """Find a canonical PMLR landing page and PDF using only official indices."""
    get_fn = kwargs.get("get_fn")
    year, venue, title = _year(ref), _venue(ref), _norm(ref.get("title"))
    if not callable(get_fn) or not title or (not year and not _volume_from_ref(ref)) or not venue:
        return []
    try:
        _status, catalog_body = get_fn(CATALOG_URL, profile="document", timeout=30)
    except Exception:
        return []
    volumes = _catalog_volumes(catalog_body.decode("utf-8", errors="replace"))
    explicit_volume = _volume_from_ref(ref)
    selected = [item for item in volumes if item["volume"] == explicit_volume] if explicit_volume else [item for item in volumes if _volume_matches(item, venue, year)]
    for volume in selected:
        index_url = volume["url"].rstrip("/") + "/"
        try:
            _status, body = get_fn(index_url, profile="document", timeout=30)
        except Exception:
            continue
        for entry in _paper_entries(body.decode("utf-8", errors="replace"), index_url, year):
            if not _matches(ref, entry):
                continue
            context = {"provider": NAME, "canonical_host": True, "provider_record_id": f"v{volume['volume']}", "title": entry["title"], "year": year}
            return [
                {"method": NAME, "url": entry.get("pdf") or _pdf_url(entry["landing"]), "kind": "pdf", "identity_context": context},
                {"method": NAME, "url": entry["landing"], "kind": "landing", "identity_context": context},
            ]
    return []


def _bibtex_entry_type(source: str) -> str | None:
    match = re.match(r"\s*@\s*([A-Za-z]+)\s*[({]", str(source or ""))
    return match.group(1).lower() if match else None


def _bibtex_fields(source: str) -> dict | None:
    if _bibtex_entry_type(source) not in {"inproceedings", "conference"}:
        return None
    return _read_closed_bibtex_fields(source)


def _bibtex_value(fields: dict | None, name: str, *, decode_html: bool = True) -> str | None:
    value = fields.get(name.casefold()) if fields is not None else None
    if value is None or len(value.parts) != 1:
        return None
    result = (html.unescape(value.parts[0]) if decode_html else value.parts[0]).strip()
    return result or None


_AUTHOR_PLACEHOLDER = re.compile(
    r"(?i)\bet\s+al\b|\band\s+others\b|\\(?:ldots|dots)|\.{2,}|…",
)
# Public alias for modules outside this provider that read the same placeholder.
AUTHOR_PLACEHOLDER = _AUTHOR_PLACEHOLDER


def _author_key(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFKC", value).strip().strip("{}").strip()
    if not text or _AUTHOR_PLACEHOLDER.search(text):
        return None
    if text.count(",") == 1:
        family, given = text.split(",")
        text = f"{given.strip()} {family.strip()}"
    return " ".join(text.casefold().split()) or None


def edition_author_key(value: object) -> str | None:
    """Normalize a credible full personal name for exact edition comparisons."""
    key = _author_key(value)
    if key is None or not isinstance(value, str):
        return None
    try:
        from core.resolve.bibliographic_adjudication import _anonymous_source_author
    except ImportError:
        from resolve.bibliographic_adjudication import _anonymous_source_author
    if _anonymous_source_author(value):
        return None
    text = unicodedata.normalize("NFKC", value).strip().strip("{}").strip()
    if text.count(",") == 1:
        family, given = text.split(",")
        text = f"{given.strip()} {family.strip()}"
    parts = text.split()
    if len(parts) < 2:
        return None
    if re.fullmatch(
        r"[^\W\d_]\.?(?:[.\-\u2010-\u2015][^\W\d_]\.?)+",
        parts[0], re.UNICODE,
    ):
        return None
    allowed_punctuation = {".", "'", "’", "-", "‐", "‑", "‒", "–", "—"}
    letter_counts = []
    for part in parts:
        letters = sum(char.isalpha() for char in part)
        if not letters or any(
            not char.isalpha()
            and not unicodedata.category(char).startswith("M")
            and char not in allowed_punctuation
            for char in part
        ):
            return None
        letter_counts.append(letters)
    if letter_counts[0] < 2 or letter_counts[-1] < 2:
        return None
    return key


def edition_title_key(value: object, *, bibtex: bool = False) -> str | None:
    """Normalize rendered titles, with conservative BibTeX case protection."""
    if not isinstance(value, str):
        return None
    text = " ".join(unicodedata.normalize("NFC", value).split())
    if bibtex and "\\" not in text and "$" not in text:
        def unprotect(match: re.Match[str]) -> str:
            content = match.group(1)
            if content and all(
                char.isalpha() or unicodedata.category(char).startswith("M")
                for char in content
            ):
                return content
            return match.group(0)

        text = re.sub(r"(?<!\\)\{([^{}]+)\}", unprotect, text)
        if "{" in text or "}" in text:
            return None
    if text.endswith("."):
        text = text[:-1].rstrip()
    return text or None


def _unwrap_bibtex_name(value: str) -> str | None:
    text = value.strip()
    if not text:
        return None
    if text.startswith("{") and text.endswith("}"):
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
                if depth == 0 and index != len(text) - 1:
                    break
        else:
            if depth == 0:
                text = text[1:-1].strip()
    text = " ".join(text.split())
    return text if _author_key(text) is not None else None


def _explicit_author_names(value: object) -> list[str] | None:
    """Parse only a complete BibTeX author list with explicit named entries."""
    if not isinstance(value, str):
        return None
    text = html.unescape(value).strip()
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
        elif (
            depth == 0
            and text[index:index + 3].casefold() == "and"
            and index > 0 and text[index - 1].isspace()
            and index + 3 < len(text) and text[index + 3].isspace()
        ):
            part = _unwrap_bibtex_name(text[start:index])
            if part is None:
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
    final = _unwrap_bibtex_name(text[start:])
    if final is None:
        return None
    parts.append(final)
    keys = [edition_author_key(name) for name in parts]
    if any(key is None for key in keys) or len(set(keys)) != len(keys):
        return None
    return parts


def _matched_published_author_records(
    landing_authors: object, bibtex_author_value: object,
) -> list[dict[str, str]] | None:
    if not isinstance(landing_authors, list) or not landing_authors:
        return None
    authors = [
        html.unescape(author).strip()
        for author in landing_authors
        if isinstance(author, str) and author.strip()
    ]
    if len(authors) != len(landing_authors):
        return None
    bibtex_authors = _explicit_author_names(bibtex_author_value)
    keys = [edition_author_key(author) for author in authors]
    if (
        bibtex_authors is None
        or len(authors) != len(bibtex_authors)
        or any(key is None for key in keys)
        or len(set(keys)) != len(keys)
        or keys != [edition_author_key(author) for author in bibtex_authors]
    ):
        return None
    return [{"name": author} for author in authors]


def _edition_index_first_author(value: object) -> str | None:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if not isinstance(value, str) or not value.strip():
        return None
    first = re.split(
        r"\s+(?:and|&)\s+|\s*,\s*|\s*;\s*",
        value.strip(), maxsplit=1, flags=re.I,
    )[0]
    return edition_author_key(first)


def _edition_index_author_matches(index_authors: object, landing_author: object) -> bool:
    index_first = _edition_index_first_author(index_authors)
    landing_first = edition_author_key(landing_author)
    return bool(index_first and landing_first and index_first == landing_first)


class _LandingProofMetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.values: list[str] = []
        self.pdf_values: list[str | None] = []
        self.invalid = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "meta":
            return
        metadata_keys = [value for key, value in attrs if key in {"name", "property"}]
        if any(isinstance(key, str) and key.casefold() == "citation_pdf_url" for key in metadata_keys):
            # HTMLParser has already decoded these attributes. Keep ambiguous
            # tags visible so duplicate declarations cannot look like one URL.
            contents = [value for key, value in attrs if key == "content"]
            self.pdf_values.append(
                contents[0] if len(metadata_keys) == 1 and len(contents) == 1 else None,
            )
            return
        names = [value for key, value in attrs if key.casefold() == "name"]
        if not any(
            isinstance(value, str) and value.strip().casefold() == "citation_author"
            for value in names
        ):
            return
        contents = [value for key, value in attrs if key.casefold() == "content"]
        if (
            len(names) != 1
            or not isinstance(names[0], str)
            or names[0].strip().casefold() != "citation_author"
            or len(contents) != 1
            or not isinstance(contents[0], str)
            or not contents[0].strip()
        ):
            self.invalid = True
            return
        self.values.append(html.unescape(contents[0]).strip())


class _BibtexBlockParser(HTMLParser):
    """Collect actual closed code[id=bibtex] blocks, rejecting duplicates."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict[str, object]] = []
        self.active: dict[str, object] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.active is not None:
            self.active["invalid"] = True
            return
        if tag.casefold() != "code":
            return
        ids = [value for key, value in attrs if key.casefold() == "id"]
        if any(isinstance(value, str) and value.casefold() == "bibtex" for value in ids):
            block: dict[str, object] = {
                "parts": [], "closed": False,
                "invalid": len(ids) != 1 or ids[0] != "bibtex",
            }
            self.blocks.append(block)
            self.active = block

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.active is not None:
            self.active["invalid"] = True
            return
        if tag.casefold() == "code" and any(
            key.casefold() == "id" and isinstance(value, str)
            and value.casefold() == "bibtex" for key, value in attrs
        ):
            self.blocks.append({"parts": [], "closed": False, "invalid": True})

    def handle_endtag(self, tag: str) -> None:
        if self.active is None:
            return
        if tag.casefold() == "code":
            self.active["closed"] = True
            self.active = None
        else:
            self.active["invalid"] = True

    def handle_data(self, data: str) -> None:
        if self.active is not None:
            self.active["parts"].append(data)


def _landing_proof_metadata(body: str) -> _LandingProofMetaParser | None:
    parser = _LandingProofMetaParser()
    try:
        parser.feed(body or "")
        parser.close()
    except Exception:
        return None
    return parser


def _single_embedded_bibtex(body: str) -> str | None:
    parser = _BibtexBlockParser()
    try:
        parser.feed(body or "")
        parser.close()
    except Exception:
        return None
    if (
        len(parser.blocks) != 1
        or parser.active is not None
        or not parser.blocks[0]["closed"]
        or parser.blocks[0]["invalid"]
    ):
        return None
    value = "".join(parser.blocks[0]["parts"]).strip()
    return value or None


def _bibtex_matches_selected_landing(fields: dict | None, metadata: dict) -> bool:
    if fields is None:
        return False
    try:
        year = int(_bibtex_value(fields, "year") or "")
        volume = int(_bibtex_value(fields, "volume") or "")
    except (TypeError, ValueError):
        return False
    bibtex_title = edition_title_key(_bibtex_value(fields, "title"), bibtex=True)
    landing_title = edition_title_key(metadata["title"])
    return bool(
        bibtex_title is not None and bibtex_title == landing_title
        and year == metadata["year"]
        and volume == metadata["volume"]
        and _normalize_page_range(_bibtex_value(fields, "pages")) == metadata["page"]
        and _norm(_bibtex_value(fields, "booktitle")) == _norm(metadata["booktitle"])
        and _bibtex_value(fields, "url") == metadata["landing_url"]
        and _canonical_pdf_url_matches(
            _bibtex_value(fields, "pdf", decode_html=False), metadata["pdf_url"],
        )
    )


def _main_icml_venue(value: object) -> bool:
    normalized = _norm(value)
    if normalized in {"icml", "international conference on machine learning"}:
        return True
    return bool(re.fullmatch(
        r"proceedings of (?:the )?(?:\d+(?:st|nd|rd|th) )?"
        r"international conference on machine learning",
        normalized,
    ))


def _structured_icml_venue(ref: dict, fields: dict | None) -> bool:
    values = [
        str(ref.get(key) or "").strip()
        for key in ("venue", "booktitle", "journal")
        if str(ref.get(key) or "").strip()
    ]
    if fields is not None:
        booktitle = _bibtex_value(fields, "booktitle")
        if not booktitle:
            return False
        values.append(booktitle)
        if "journal" in fields:
            values.append(_bibtex_value(fields, "journal"))
    return bool(values) and all(_main_icml_venue(value) for value in values)


def _icml_editions(*values: object) -> set[str]:
    return {number for value in values for number in _NUMBERED_ICML.findall(_norm(value))}


def _resolve_author_surname(value: object) -> str | None:
    first = re.split(r"\s+(?:and|&)\s+|,|;", str(value or ""), maxsplit=1)[0]
    names = first.split()
    if not names:
        return None
    last = unicodedata.normalize("NFC", names[-1]).replace("'", "").replace("\u2019", "")
    parts = re.split(r"[-\u2010-\u2015]", last)
    if len(parts) > 1 and any(not part.isascii() or not part.isalpha() for part in (
        "".join(char for char in unicodedata.normalize("NFKD", part) if not unicodedata.combining(char))
        for part in parts
    )):
        return None
    return _author_surname(value)


def _projected_proceedings_fields(ref: dict) -> dict | None:
    record = ref.get("bibliographic_parse")
    fields = record.get("fields") if isinstance(record, dict) else None
    if not isinstance(fields, dict):
        return None
    booktitle = fields.get("booktitle")
    if isinstance(booktitle, dict) and booktitle.get("rule") == "bibtex-literal-booktitle":
        return fields
    return None


def _projected_byline(ref: dict, fields: dict) -> list[str] | None:
    from core.parse.reference_readers import validate_parse

    booktitle = fields["booktitle"]
    byline = fields.get("authors") or {}
    authors = ref.get("authors")
    if (
        validate_parse(ref["bibliographic_parse"], ref.get("raw_entry") or "")
        and booktitle["value"] == ref.get("booktitle")
        and booktitle["spans"][0]["raw_value"] == booktitle["value"]
        and byline.get("rule") == "bibtex-literal-authors"
        and isinstance(authors, list)
        and byline["value"] == authors
        and [span["raw_value"] for span in byline["spans"]] == authors
    ):
        return authors
    return None


def _cited_first_author_names(ref: dict, fields: dict | None) -> list:
    """Every place where the citation states its first author."""
    projected = _projected_proceedings_fields(ref)
    if projected is not None:
        return (_projected_byline(ref, projected) or [])[:1]
    names = [
        ref[key]
        for key in ("first_author", "first_author_surname", "ay_surname", "surname")
        if ref.get(key)
    ]
    authors = ref.get("authors")
    if isinstance(authors, (list, tuple)) and authors:
        names.append(authors[0])
    if fields is not None:
        names.append(_bibtex_value(fields, "author"))
    return names


def _cited_first_author(ref: dict, fields: dict | None = None) -> str | None:
    candidates = {_resolve_author_surname(name) for name in _cited_first_author_names(ref, fields)}
    return next(iter(candidates)) if len(candidates) == 1 and None not in candidates else None


def _exact_first_author(ref: dict, authors: object, fields: dict | None = None) -> str | None:
    """The first surname that citation and record share, None when they differ."""
    if isinstance(authors, (list, tuple)):
        authors = authors[0] if authors else None
    if not _cited_first_author(ref, fields) or not _resolve_author_surname(authors):
        return None
    cited = set().union(*map(_family_forms, _cited_first_author_names(ref, fields)))
    return min(cited & _family_forms(authors), default=None)


def _has_declared_hard_identifier(ref: dict, fields: dict | None) -> bool:
    identifiers_to_check = ("doi", "pmid", "pmcid", "isbn", "url", "arxiv_id")
    if any(str(ref.get(field) or "").strip() for field in identifiers_to_check):
        return True
    identifiers = ref.get("identifiers")
    if isinstance(identifiers, dict) and any(
        str(identifiers.get(field) or "").strip() for field in identifiers_to_check
    ):
        return True
    from core.parse.parsing_common import _rejoin_wrapped_doi, _rejoin_wrapped_doi_registrant
    from .arxiv import _ARXIV_ID_VALUE

    if fields is None:
        source = str(ref.get("raw_entry") or "")
    else:
        if not fields.keys().isdisjoint(("doi", "url", "eprint", "arxiv_id", "pmid", "pmcid", "isbn")):
            return True
        source = " ".join(
            " ".join(fields[name].parts) for name in ("note", "howpublished") if name in fields
        )
    raw = _rejoin_wrapped_doi(_rejoin_wrapped_doi_registrant(source))
    return bool(re.search(
        rf"(?i)\b(?:https?://|10\.\d{{4,9}}/\S|arxiv(?:\s+preprint)?\s*:?\s*{_ARXIV_ID_VALUE}\b"
        r"|(?:arxiv|pmid|pmcid|isbn)\s*:?\s*(?:PMC)?\d)", raw,
    ))


def _has_declared_volume(ref: dict, fields: dict | None) -> bool:
    if any(str(ref.get(field) or "").strip() for field in ("volume", "journal_volume")):
        return True
    if fields is not None:
        return "volume" in fields
    return _volume_from_ref(ref) is not None


def _source_year_matches(year: int, fields: dict | None) -> bool:
    if fields is None:
        return True
    source_year = _bibtex_value(fields, "year")
    return bool(source_year and source_year.isdigit() and int(source_year) == year)


def _declared_pages(ref: dict, fields: dict | None) -> tuple[str | None, bool]:
    values = []
    for field in ("pages", "page_range", "article_page_range"):
        raw_value = ref.get(field)
        if raw_value is not None and str(raw_value).strip():
            values.append(str(raw_value))
    if fields is not None and "pages" in fields:
        bibtex_pages = _bibtex_value(fields, "pages")
        if not bibtex_pages:
            return None, False
        values.append(bibtex_pages)
    if fields is None:
        from core.parse.citation_coordinates import extract_cited_coordinates

        stored = ref.get("cited_coordinates")
        coordinates = stored if isinstance(stored, (list, tuple)) else ()
        extracted = extract_cited_coordinates(
            str(ref.get("raw_entry") or ""), str(ref.get("title") or ""),
        )
        values.extend(
            coordinate.get("raw_value") for coordinate in (*coordinates, *extracted)
            if isinstance(coordinate, dict) and coordinate.get("kind") == "chapter_page_range"
        )
    if not values:
        return None, True
    normalized = {_normalize_page_range(value) for value in values}
    if None in normalized or len(normalized) != 1:
        return None, False
    return next(iter(normalized)), True


def _normalize_page_range(value: object) -> str | None:
    text = re.sub(r"\s+", "", str(value or ""))
    text = re.sub(r"[\u2010-\u2015]+", "-", text)
    text = re.sub(r"-{2,}", "-", text)
    match = re.fullmatch(r"(\d+)(?:-(\d+))?", text)
    if not match:
        return None
    first, last = int(match.group(1)), int(match.group(2) or match.group(1))
    if first <= 0 or last < first:
        return None
    return f"{first}-{last}"


def supports(ref: dict) -> bool:
    """Route only structured, volume-free ICML proceedings citations."""
    from core.resolve import service as resolve_mod

    if not isinstance(ref, dict):
        return False
    raw = str(ref.get("raw_entry") or "")
    fields = _bibtex_fields(raw) if raw.lstrip().startswith("@") else None
    if raw.lstrip().startswith("@") and fields is None:
        return False
    title = resolve_mod._article_title_candidate(ref)
    year = ref.get("year")
    return bool(
        resolve_mod._article_like_resolution_candidate(ref)
        and _structured_icml_venue(ref, fields)
        and type(year) is int and 1980 <= year <= 2100
        and _source_year_matches(year, fields)
        and title and len(_norm(title).split()) >= 4
        and (not ref.get("title") or resolve_mod._titles_exactly_match(title, ref["title"]))
        and (fields is None or resolve_mod._titles_exactly_match(title, _bibtex_value(fields, "title")))
        and _cited_first_author(ref, fields)
        and not _has_declared_hard_identifier(ref, fields)
        and not _has_declared_volume(ref, fields)
        and _declared_pages(ref, fields)[1]
    )


def _single_meta(meta: dict[str, list[str]], name: str) -> str | None:
    values = meta.get(name) or []
    return values[0] if len(values) == 1 and values[0] else None


def _landing_metadata(body: str, landing_url: str) -> dict | None:
    from .jmlr import _MetaParser
    from ..matching.titles import _titles_exactly_match

    parser = _MetaParser()
    parser.feed(body or "")
    meta = parser.meta
    citation_fields = (
        "citation_publisher", "citation_title", "citation_publication_date",
        "citation_inbook_title", "citation_conference_title",
        "citation_firstpage", "citation_lastpage",
        "citation_abstract_html_url", "citation_pdf_url",
    )
    if any(len(meta.get(name, ())) > 1 for name in citation_fields):
        return None
    citation = {name: _single_meta(meta, name) for name in citation_fields}
    authors = meta.get("citation_author") or []
    match = re.search(
        r"<code\b(?=[^>]*\bid=[\"']bibtex[\"'])[^>]*>(.*?)</code>",
        body or "", re.I | re.S,
    )
    bibtex = html.unescape(match.group(1)).strip() if match else ""
    fields = _bibtex_fields(bibtex)
    if (
        fields is None
        or not citation["citation_title"]
        or not citation["citation_publication_date"]
        or not citation["citation_abstract_html_url"]
        or not citation["citation_pdf_url"]
        or len(authors) < 1
    ):
        return None
    year_match = re.match(r"\s*((?:19|20)\d{2})(?:\b|[/\-])", citation["citation_publication_date"])
    try:
        year = int(year_match.group(1)) if year_match else None
        volume = int(_bibtex_value(fields, "volume") or "")
        bibtex_year = int(_bibtex_value(fields, "year") or "")
    except (TypeError, ValueError):
        return None
    slug = _canonical_landing_slug(landing_url, volume)
    if slug is None:
        return None
    canonical_pdf = f"https://{_OFFICIAL_HOST}/v{volume}/{slug}/{slug}.pdf"
    proof_meta = _landing_proof_metadata(body)
    if proof_meta is None or len(proof_meta.pdf_values) != 1:
        return None
    first_page = citation["citation_firstpage"]
    last_page = citation["citation_lastpage"]
    bibtex_pages = _normalize_page_range(_bibtex_value(fields, "pages"))
    if not (
        year and volume and bibtex_year == year
        and first_page and first_page.isdigit()
        and last_page and last_page.isdigit()
    ):
        return None
    page_range = _normalize_page_range(f"{first_page}-{last_page}")
    citation_venues = [
        citation[name]
        for name in ("citation_inbook_title", "citation_conference_title")
        if citation[name]
    ]
    bibtex_booktitle = _bibtex_value(fields, "booktitle")
    bibtex_url = _bibtex_value(fields, "url")
    bibtex_pdf = _bibtex_value(fields, "pdf", decode_html=False)
    bibtex_title = _bibtex_value(fields, "title")
    bibtex_first_author = _resolve_author_surname(_bibtex_value(fields, "author"))
    if not (
        _norm(citation["citation_publisher"]) == "pmlr"
        and page_range and bibtex_pages == page_range
        and citation_venues and all(_main_icml_venue(value) for value in citation_venues)
        and bibtex_booktitle and _main_icml_venue(bibtex_booktitle)
        and _titles_exactly_match(bibtex_title, citation["citation_title"])
        and bibtex_first_author
        and bibtex_first_author == _resolve_author_surname(authors[0])
        and bibtex_url == citation["citation_abstract_html_url"] == landing_url
        and _canonical_pdf_url_matches(proof_meta.pdf_values[0], canonical_pdf)
        and _canonical_pdf_url_matches(bibtex_pdf, canonical_pdf)
    ):
        return None
    metadata = {
        "title": citation["citation_title"],
        "authors": [html.unescape(value).strip() for value in authors if str(value).strip()],
        "year": year,
        "volume": volume,
        "page_start": first_page,
        "page_end": last_page,
        "page": page_range,
        "venue": citation_venues[0],
        "booktitle": bibtex_booktitle,
        "edition_numbers": _icml_editions(bibtex_booktitle, *citation_venues),
        "pdf_url": canonical_pdf,
        "landing_url": citation["citation_abstract_html_url"],
    }
    embedded_fields = _bibtex_fields(_single_embedded_bibtex(body) or "")
    citation_authors = proof_meta.values if not proof_meta.invalid else None
    author_records = _matched_published_author_records(
        citation_authors, _bibtex_value(embedded_fields, "author"),
    )
    if (
        citation_authors == metadata["authors"]
        and _bibtex_matches_selected_landing(embedded_fields, metadata)
        and author_records
    ):
        metadata["qualified_author_records"] = author_records
    return metadata


def _catalog_main_icml_volume(volume: dict, cited_year: int) -> bool:
    try:
        number = int(volume.get("volume"))
    except (TypeError, ValueError):
        return False
    label = _norm(volume.get("label"))
    label = re.sub(rf"^volume {number}\s*", "", label)
    if label == f"proceedings of icml {cited_year}":
        return True
    expected = re.sub(rf"\s+{cited_year}$", "", label)
    return bool(label.endswith(f" {cited_year}") and _main_icml_venue(expected))


def _canonical_landing_slug(url: str, volume: int) -> str | None:
    parsed = urllib.parse.urlparse(str(url or ""))
    match = re.fullmatch(rf"/v{volume}/([A-Za-z0-9][A-Za-z0-9._-]*)\.html", parsed.path)
    if (
        parsed.scheme != "https" or parsed.netloc != _OFFICIAL_HOST
        or parsed.query or parsed.fragment or match is None
    ):
        return None
    return match.group(1)


def _canonical_pdf_url_matches(value: object, canonical: str) -> bool:
    """Match a canonical PMLR PDF URL, allowing only its legacy HTTP spelling."""
    return isinstance(value, str) and value in (
        canonical,
        canonical.replace("https://", "http://", 1),
    )


def _read_official_page(resolve_mod, url: str, *, cache: bool = False) -> str | None:
    if cache and url in _RESOLVE_PAGE_CACHE:
        return _RESOLVE_PAGE_CACHE[url]
    status, body, final_url = resolve_mod._get_with_final_url(
        url, accept="text/html,application/xhtml+xml",
    )
    if status != 200 or final_url != url:
        return None
    if cache:  # the catalogue and the volume indices
        if body is None or not is_listing_page(url, body):
            return None
        _RESOLVE_PAGE_CACHE[url] = body
    return body


def _unverified(reason: str) -> dict:
    return {"status": "unverified", "via": RESOLVE_NAME, "reason": reason}


def _unanswered(reason: str) -> dict:
    return {"status": "unresolved", "via": RESOLVE_NAME, "reason": f"network: {reason}"}


def _resolved_candidate(metadata: dict, slug: str, profile: dict) -> dict:
    result = {
        "status": "resolved", "via": RESOLVE_NAME,
        "matched_title": metadata["title"], "matched_authors": metadata["authors"],
        "matched_volume": str(metadata["volume"]),
        "matched_page": metadata["page"],
        "matched_page_start": metadata["page_start"],
        "matched_page_end": metadata["page_end"],
        "matched_booktitle": metadata["booktitle"],
        "record_id": slug,
        "reason": (
            "PMLR official catalog, volume index, and landing metadata match. "
            f"{metadata['booktitle']}, volume {metadata['volume']}, pages {metadata['page']}."
        ),
        "resolution_basis": "metadata_search", "existence_confidence": "high",
        "metadata_match": profile, "retracted": False, "fulltext_exists": True,
        "fulltext_availability": {
            "status": "available", "scope": "location", "observed_by": RESOLVE_NAME,
        },
        "oa_status": "open", "work_type": "conference paper",
        "fulltext_links": [
            {
                "url": metadata["pdf_url"], "content_type": "application/pdf",
                "content_version": "published",
            },
            {
                "url": metadata["landing_url"], "content_type": "html",
                "content_version": "published",
            },
        ],
    }
    author_records = metadata.get("qualified_author_records")
    if (
        isinstance(author_records, list)
        and author_records
        and [record.get("name") for record in author_records] == metadata["authors"]
    ):
        landing_url = metadata["landing_url"]
        try:
            receipt = build_selected_metadata_receipt(
                provider="pmlr",
                record_identity={"scheme": "url", "value": landing_url},
                selected_title=metadata["title"],
                selected_identifiers=[{"scheme": "url", "value": landing_url}],
                author_source_field="citation_author+bibtex.author",
                author_source_array_present=True,
                author_source_item_count=len(author_records),
                retained_source_indexes=list(range(len(author_records))),
                matched_author_records=author_records,
                venue_variants=[{
                    "metadata_field": "matched_booktitle",
                    "source_field": "bibtex.booktitle",
                    "value": metadata["booktitle"],
                }],
            )
        except (TypeError, ValueError):
            receipt = None
        if receipt is not None:
            result["matched_author_records"] = author_records
            result["selected_metadata_receipt"] = receipt
    return result


def discover(ref: dict) -> dict | None:
    """Resolve a volume-free ICML citation through the official PMLR edition."""
    from core.resolve import service as resolve_mod

    if not supports(ref):
        return _unverified("not a supported structured ICML proceedings citation")
    title = resolve_mod._article_title_candidate(ref)
    year = ref["year"]
    raw = str(ref.get("raw_entry") or "")
    source_fields = _bibtex_fields(raw) if raw.lstrip().startswith("@") else None
    try:
        catalog = _read_official_page(resolve_mod, CATALOG_URL, cache=True)
        if catalog is None:
            return _unanswered("PMLR official catalog unavailable")
        volumes = [
            item for item in _catalog_volumes(catalog)
            if _catalog_main_icml_volume(item, year)
        ]
        if len(volumes) != 1:
            return _unverified("PMLR catalog has no unique main ICML volume for cited year")
        volume = int(volumes[0]["volume"])
        volume_root = f"https://{_OFFICIAL_HOST}/v{volume}"
        if str(volumes[0].get("url") or "").rstrip("/") != volume_root:
            return _unverified("PMLR catalog volume link is not canonical")
        index_url = f"{volume_root}/"
        index = _read_official_page(resolve_mod, index_url, cache=True)
        if index is None:
            return _unanswered("PMLR official volume index unavailable")
        matches = [
            entry for entry in _paper_entries(index, index_url, year, qualify_legacy_pdf=True)
            if resolve_mod._titles_exactly_match(entry["title"], title)
            and _exact_first_author(ref, entry.get("authors"), source_fields)
        ]
        if len(matches) != 1:
            return _unverified("no unique exact PMLR title and first-author match")
        candidate = matches[0]
        slug = _canonical_landing_slug(candidate.get("landing"), volume)
        if not slug:
            return _unverified("PMLR index did not bind a canonical landing page")
        canonical_pdf = f"https://{_OFFICIAL_HOST}/v{volume}/{slug}/{slug}.pdf"
        if not _canonical_pdf_url_matches(candidate.get("pdf"), canonical_pdf):
            return _unverified("PMLR index did not bind the canonical paper PDF")
        landing_body = _read_official_page(resolve_mod, candidate["landing"])
        if landing_body is None:
            return _unverified("PMLR official landing page unavailable at its exact URL")
        if "citation_title" not in landing_body.casefold():
            return _unanswered("PMLR official landing page unreadable")
        metadata = _landing_metadata(landing_body, candidate["landing"])
        if metadata is None:
            return _unverified("PMLR landing publisher metadata is incomplete or contradictory")
        cited_editions = _icml_editions(
            ref.get("venue"), ref.get("booktitle"), ref.get("journal"),
            _bibtex_value(source_fields, "booktitle") if source_fields is not None else raw,
            _bibtex_value(source_fields, "journal"),
        )
        published_editions = metadata["edition_numbers"] | _icml_editions(volumes[0]["label"])
        if len(published_editions) > 1 or (cited_editions and cited_editions != published_editions):
            return _unverified("PMLR publisher edition number conflicts with the citation")
        declared_pages, pages_unambiguous = _declared_pages(ref, source_fields)
        if not pages_unambiguous:
            return _unverified("cited page range is ambiguous")
        if not (
            resolve_mod._titles_exactly_match(metadata["title"], title)
            and metadata["year"] == year
            and metadata["volume"] == volume
            and (declared_pages is None or declared_pages == metadata["page"])
            and _exact_first_author(ref, metadata["authors"], source_fields)
            and metadata["landing_url"] == candidate["landing"]
            and metadata["pdf_url"] == canonical_pdf
        ):
            return _unverified("PMLR landing metadata did not corroborate the cited ICML edition")
        shared = _exact_first_author(ref, metadata["authors"], source_fields)
        profile = resolve_mod._metadata_match_profile(
            {**ref, "first_author": shared},
            {
                "title": [metadata["title"]],
                "author": [{"family": shared}],
                "published": {"date-parts": [[metadata["year"]]]},
                "container-title": [metadata["venue"]],
            },
            metadata["title"],
        )
        if profile.get("author_match") is not True or profile.get("year_match") is not True:
            return _unverified("PMLR publisher metadata profile did not confirm author and year")
        qualified_authors = metadata.get("qualified_author_records")
        if qualified_authors:
            index_title = edition_title_key(candidate.get("title"))
            landing_title = edition_title_key(metadata["title"])
            index_title_matches = index_title is not None and index_title == landing_title
            index_author_matches = _edition_index_author_matches(
                candidate.get("authors"), qualified_authors[0].get("name"),
            )
        else:
            index_title_matches = index_author_matches = True
        if qualified_authors and not (index_title_matches and index_author_matches):
            metadata.pop("qualified_author_records", None)
        projected = _projected_proceedings_fields(ref)
        if projected is not None:
            from ..bibliographic_reconciliation import _authors_status

            author_status, _ = _authors_status(
                _projected_byline(ref, projected), metadata.get("qualified_author_records"),
            )
            if author_status != "match":
                return _unverified("PMLR did not corroborate the complete cited author list in the selected ICML edition")
        return _resolved_candidate(metadata, slug, profile)
    except Exception as exc:
        return {"status": "unresolved", "via": RESOLVE_NAME, "reason": f"network: {type(exc).__name__}"}
