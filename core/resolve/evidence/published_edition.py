# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Document a published edition without refuting the edition cited.

The proof profiles consume authentic arXiv DataCite registration JSON with
canonical PMLR HTML, NeurIPS Main HTML, or an accepted public OpenReview API1 ICLR note. The
capture mappings belong to the audited transport boundary: a digest by itself
is not an authentication of an arbitrary input.
"""
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException
from itertools import combinations
import json
import re
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

from core.selected_metadata_receipt import validate_selected_metadata_receipt
from core.shared.typed_canonical import encode as _typed_canonical_encode
from core.resolve.http import ProviderCooldownDeferred
from core.shared.http_body_limits import HTTPBodyLimitError
from . import preprint_edition as primary
from . import proceedings_venue as venue
from . import doi_venue_observation as doi_venue
from .doi_venue_observation import _explicit_bibliography, _verified_advisory_parse
from .frontmatter_comparison import (
    _cited_neurips_series,
    cited_venue_names_documented_edition,
    _known_normalized_text,
    _same_cited_author_lists,
    _same_cited_title,
    _same_complete_author_lists,
    _same_frontmatter_title,
)

_ARXIV = re.compile(r"10\.48550/arxiv\.(\d{4}\.\d{4,5})", re.ASCII)
_PMLR = re.compile(r"https://proceedings\.mlr\.press/v([1-9]\d*)/[a-z0-9]+\.html", re.ASCII)
_NEURIPS_VENUE = "Advances in Neural Information Processing Systems"
_OPENREVIEW_NOTE_ID = re.compile(r"[A-Za-z0-9_-]+", re.ASCII)
_OPENREVIEW_FORUM = re.compile(r"https://openreview\.net/forum\?id=([A-Za-z0-9_-]+)", re.ASCII)
_OPENREVIEW_API = "https://api.openreview.net/notes"
_HASH = re.compile(r"[a-f0-9]{64}", re.ASCII)
_ROLE_COMPONENT = re.compile(r"[^\W\d_]+(?:['’‘\-\u2010-\u2015][^\W\d_]+)*\.?", re.UNICODE)
_CAPTURE = {"request_url", "final_url", "http_status", "complete", "body", "body_sha256"}
_KEYS = {"version", "status", "selected_identity", "selected_receipt_sha256", "reference_sha256", "cited", "publication", "sources", "binding_basis"}
_BASIS = "primary_title_complete_byline_and_shared_research_content"
_ALTERNATE_TITLE_BASIS = "publisher_linked_pdf_alternate_title"
_ALTERNATE_TITLE_VALIDATED_VIA = "datacite:publisher_linked_pdf_relation"
_ALTERNATE_TITLE_DISCOVERY_VIA = "publisher_linked_pdf_relation_discovery"
_NEURIPS_FOOTER_VENUE = "Conference on Neural Information Processing Systems"


@dataclass(frozen=True)
class _NativeDataCiteProofFingerprint:
    kind: str
    requested_doi: str
    request_url: str
    http_status: int
    response_sha256: str


@dataclass(frozen=True)
class _SelectedWork:
    doi: str
    arxiv_id: str
    receipt: dict | None
    selected_title: str
    selected_authors: list[str] | None
    native_proof: dict | None = None
    native_fingerprint: _NativeDataCiteProofFingerprint | None = None


def _digest(value):
    return sha256(_typed_canonical_encode(value)).hexdigest()


def _reference_digest(reference):
    return _digest({k: reference.get(k) for k in ("raw_entry", "title", "year", "doi", "bibliographic_parse")})


def _capture(value, url, *, registration=False, allow_unknown_final_url=False):
    if type(value) is not dict or set(value) != _CAPTURE:
        raise ValueError("invalid primary capture")
    if (value["request_url"] != url or value["http_status"] != 200
            or type(value["http_status"]) is not int or value["complete"] is not True
            or type(value["body"]) is not bytes or not value["body"]
            or type(value["body_sha256"]) is not str or not _HASH.fullmatch(value["body_sha256"])
            or sha256(value["body"]).hexdigest() != value["body_sha256"]):
        raise ValueError("unqualified primary capture")
    if value["final_url"] != url and not (
        (registration or allow_unknown_final_url) and value["final_url"] is None
    ):
        raise ValueError("unqualified primary final URL")
    return value["body"]


def _openreview_request(url):
    if type(url) is not str:
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != "api.openreview.net" or parsed.fragment:
            return None
        query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    if parsed.path == "/notes":
        note_ids = query.get("id")
        if (set(query) != {"id"} or not note_ids or len(note_ids) != 1
                or _OPENREVIEW_NOTE_ID.fullmatch(note_ids[0]) is None):
            return None
        return "note", note_ids[0]
    if parsed.path == "/notes/search":
        terms = query.get("term")
        if (not terms or len(terms) != 1 or not terms[0].strip()
                or query.get("source") != ["forum"]):
            return None
        return "search", None
    return None


def _openreview_lead_id(url):
    if type(url) is not str:
        return None
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc != "openreview.net"
                or parsed.path not in {"/forum", "/pdf"} or parsed.fragment):
            return None
        query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    note_ids = query.get("id")
    if (set(query) != {"id"} or not note_ids or len(note_ids) != 1
            or _OPENREVIEW_NOTE_ID.fullmatch(note_ids[0]) is None):
        return None
    return note_ids[0]


def _openreview_presentation_id(url):
    match = _OPENREVIEW_FORUM.fullmatch(url) if isinstance(url, str) else None
    return match[1] if match else None


def _openreview_notes(capture):
    url = capture.get("request_url") if type(capture) is dict else None
    request = _openreview_request(url)
    if request is None:
        raise ValueError("not an official OpenReview API1 note request")
    raw = _capture(capture, url, allow_unknown_final_url=True)
    response = json.loads(raw.decode("utf-8", "strict"))
    notes = response.get("notes") if type(response) is dict else None
    if type(notes) is not list:
        raise ValueError("OpenReview response lacks its notes list")
    unique = {}
    for note in notes:
        if type(note) is not dict:
            continue
        note_id = note.get("id")
        if type(note_id) is not str or _OPENREVIEW_NOTE_ID.fullmatch(note_id) is None:
            continue
        prior = unique.get(note_id)
        if prior is not None and prior != note:
            raise ValueError("OpenReview response repeats a note id with conflicting content")
        unique[note_id] = note
    if request[0] == "note" and set(unique) != {request[1]}:
        raise ValueError("OpenReview note response differs from the requested id")
    return list(unique.values())


def _openreview_bibtex_title_matches(value, title):
    """Recognize forward case-protection spellings, preserving the JSON title."""
    if not isinstance(value, str) or not isinstance(title, str):
        return False
    if primary.titles_match(value, title):
        return True
    # Uppercase protection is part of OpenReview's bibliography export.
    # The escaped spelling also occurs in captured API1 exports. Copy all
    # other characters; do not strip braces, scientific operators or indices.
    for opening, closing in (("{", "}"), (r"{\{}", r"{\}}")):
        protected = re.sub(r"[A-Z]{2,}", lambda match: opening + match[0] + closing, title)
        if primary.titles_match(value, protected):
            return True
    return False


def _openreview_publication(note):
    from core.resolve.providers import openreview as provider
    from . import doi_venue_observation as registered_venue

    if type(note) is not dict:
        return None
    note_id = note.get("id")
    content = note.get("content")
    if (type(note_id) is not str or _OPENREVIEW_NOTE_ID.fullmatch(note_id) is None
            or type(content) is not dict or note.get("forum") != note_id):
        return None

    bibtex = provider._field_value(content.get("_bibtex"))
    fields = venue._read_closed_bibtex_fields(bibtex) if isinstance(bibtex, str) else None
    if fields is None:
        return None
    bib_title = venue._literal(fields, "title")
    bib_author_text = venue._literal(fields, "author")
    bib_booktitle = venue._literal(fields, "booktitle")
    bib_year = venue._literal(fields, "year")
    bib_url = venue._literal(fields, "url", required=False)
    bib_authors = venue._bibtex_authors(bib_author_text) if bib_author_text else None
    title = provider._field_value(content.get("title"))
    authors = provider._field_value(content.get("authors"))
    abstract = provider._field_value(content.get("abstract"))
    publisher_venue = provider._field_value(content.get("venue"))
    venueid = provider._field_value(content.get("venueid"))
    source_year = provider._note_year(content)
    iclr_aliases = next((aliases for aliases in registered_venue._SERIES if "ICLR" in aliases), ())
    booktitle_matches_venue = any(
        registered_venue._exact_text(bib_booktitle) == registered_venue._exact_text(alias)
        for alias in iclr_aliases
    ) if isinstance(bib_booktitle, str) else False
    withdrawn = provider._field_value(content.get("withdrawn"))
    if (
        not isinstance(title, str) or not title.strip()
        or not isinstance(authors, list) or not authors
        or not isinstance(abstract, str) or not abstract.strip()
        or not isinstance(publisher_venue, str) or not publisher_venue.strip()
        or not isinstance(venueid, str)
        or type(source_year) is not int
        or not isinstance(bib_year, str) or not re.fullmatch(r"\d{4}", bib_year)
        or int(bib_year) != source_year
        or venueid != f"ICLR.cc/{source_year}/Conference"
        or withdrawn not in (None, False, 0, "")
        or not provider._has_public_accepted_conference_byline(note, content, source_year)
        or not _openreview_bibtex_title_matches(bib_title, title)
        or not bib_authors or not venue._author_lists_compatible(bib_authors, authors)
        or not booktitle_matches_venue
    ):
        return None

    url = f"https://openreview.net/forum?id={note_id}"
    if bib_url not in (None, url):
        return None
    return {
        "url": url, "title": title, "authors": authors,
        "venue": bib_booktitle, "year": source_year,
        "volume": None, "pages": None,
    }, authors, abstract


def _selection(resolution):
    if resolution.get("status") != "resolved" or resolution.get("retracted"):
        raise ValueError("no current selected work")
    receipt = validate_selected_metadata_receipt(resolution.get("selected_metadata_receipt"))
    identifier = resolution.get("resolved_identifier") or {}
    # A DataCite receipt only projects the native proof's creators; the proof
    # itself stays the authority, so both re-derive from it below.
    if receipt is None or receipt["provider"] == "datacite":
        if (resolution.get("via") != "datacite"
                or identifier.get("validated_via") != "datacite:native_doi_metadata"
                or identifier.get("type") != "doi"):
            raise ValueError("no bound selected metadata")
        doi = str(identifier.get("value") or "").casefold()
        if receipt is not None and (receipt["record_identity"]["scheme"] != "doi"
                                    or receipt["record_identity"]["value"].casefold() != doi):
            raise ValueError("selected DataCite receipt is bound to another DOI")
        match = _ARXIV.fullmatch(doi)
        if match is None:
            raise ValueError("selected DataCite DOI is not one arXiv DOI")
        current = resolution.get("identity")
        if current is not None and (
            type(current) is not dict or current.get("is_strong") is not True
            or current.get("scheme") != "doi"
            or str(current.get("value", "")).casefold() != doi
        ):
            raise ValueError("current selected identity differs")
        if resolution.get("doi") not in (None, "") and str(resolution["doi"]).casefold() != doi:
            raise ValueError("selected DOI differs")
        identifiers = resolution.get("identifiers") or {}
        if type(identifiers) is not dict or (
            identifiers.get("doi") is not None and str(identifiers["doi"]).casefold() != doi
        ) or any(identifiers.get(key) not in (None, match[1]) for key in ("arxiv", "arxiv_id")):
            raise ValueError("current identifier projections disagree")
        proof, fingerprint = _selected_datacite_proof(resolution, identifier["value"])
        from core.resolve.providers.datacite import _native_doi_record_from_proof

        record = _native_doi_record_from_proof(proof, expected_doi=identifier["value"])
        attributes = record.get("attributes") or {}
        titles = attributes.get("titles") or []
        if (len(titles) != 1 or not isinstance(titles[0], dict)
                or not isinstance(titles[0].get("title"), str) or not titles[0]["title"].strip()):
            raise ValueError("selected DataCite title is missing or ambiguous")
        title = titles[0]["title"]
        if not primary.titles_match(title, str(resolution.get("matched_title") or "")):
            raise ValueError("current selected title differs from its DataCite proof")
        selected_authors = _datacite_creator_names(attributes.get("creators"))
        if (resolution.get("matched_authors") is not None
                and not venue._author_lists_compatible(resolution["matched_authors"], selected_authors)):
            raise ValueError("current selected authors differ from the DataCite proof")
        author_records = resolution.get("matched_author_records")
        if author_records is not None:
            projected_names = [
                item.get("name") for item in author_records
                if type(item) is dict and isinstance(item.get("name"), str)
            ] if type(author_records) is list else []
            if (len(projected_names) != len(author_records)
                    or not venue._author_lists_compatible(projected_names, selected_authors)):
                raise ValueError("current selected author records differ from the DataCite proof")
        return _SelectedWork(
            doi=doi, arxiv_id=match[1], receipt=None, selected_title=title,
            selected_authors=selected_authors, native_proof=proof, native_fingerprint=fingerprint,
        )

    if receipt["provider"] != "openalex" or receipt["selected_title"] != resolution.get("matched_title"):
        raise ValueError("no bound selected metadata")
    identity = receipt["record_identity"]
    doi = identity["value"].casefold() if identity["scheme"] == "doi" else ""
    match = _ARXIV.fullmatch(doi)
    if not match or receipt["selected_identifiers"] != [identity]:
        raise ValueError("selected record is not one arXiv DOI")
    current = resolution.get("identity")
    if identifier.get("validated_via") != "datacite:native_doi_metadata":
        raise ValueError("no durable native DataCite validation")
    if current is not None:
        if (type(current) is not dict or current.get("is_strong") is not True
                or current.get("scheme") != "doi" or str(current.get("value", "")).casefold() != doi):
            raise ValueError("current selected identity differs")
    elif identifier.get("validated_via") != "datacite:native_doi_metadata":
        # Reopened native results retain this exact authoritative validation
        # marker, not a synthetic strong identity rebuilt from the receipt.
        raise ValueError("no native selected DOI validation")
    if identifier.get("type") != "doi" or str(identifier.get("value", "")).casefold() != doi:
        raise ValueError("selected identifier differs")
    if resolution.get("doi") not in (None, "") and str(resolution["doi"]).casefold() != doi:
        raise ValueError("selected DOI differs")
    identifiers = resolution.get("identifiers") or {}
    if type(identifiers) is not dict or (
        identifiers.get("doi") is not None and str(identifiers["doi"]).casefold() != doi
    ) or any(identifiers.get(k) not in (None, match[1]) for k in ("arxiv", "arxiv_id")):
        raise ValueError("current identifier projections disagree")
    projection = receipt["author_projection"]
    if (not projection["source_array_present"] or not projection["projection_lossless"]
            or not projection["order_preserved"] or projection["source_field"] != "authorships"
            or not projection["records"]):
        raise ValueError("incomplete selected byline")
    if (resolution.get("matched_author_records") is not None
            and resolution["matched_author_records"] != projection["records"]):
        raise ValueError("current byline differs from selected receipt")
    names = [r["name"] for r in projection["records"]]
    if (resolution.get("matched_authors") is not None
            and not venue._author_lists_compatible(resolution["matched_authors"], names)):
        raise ValueError("current author projection disagrees")
    return _SelectedWork(
        doi=doi, arxiv_id=match[1], receipt=receipt,
        selected_title=receipt["selected_title"], selected_authors=names,
    )


def _selected_datacite_proof(resolution, expected_doi):
    from core.resolve.providers.datacite import (
        DATACITE_NATIVE_DOI_PROOF_FIELD,
        _validate_native_doi_proof,
    )

    attempts = resolution.get("attempts")
    if type(attempts) is not list:
        raise ValueError("selected DataCite proof attempts are missing")
    candidates = {}
    for attempt in attempts:
        if type(attempt) is not dict or DATACITE_NATIVE_DOI_PROOF_FIELD not in attempt:
            continue
        proof = _validate_native_doi_proof(attempt[DATACITE_NATIVE_DOI_PROOF_FIELD])
        if proof["requested_doi"].casefold() != str(expected_doi).casefold():
            continue
        if (attempt.get("via") != "identifier_validation:datacite"
                or attempt.get("status") != "resolved"
                or attempt.get("identifier_type") != "doi"
                or str(attempt.get("identifier_value") or "").casefold() != proof["requested_doi"].casefold()):
            raise ValueError("DataCite proof is not attached to its selected DOI validation")
        _validate_native_doi_proof(proof, expected_doi=expected_doi)
        key = json.dumps(proof, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        candidates[key] = proof
    if len(candidates) != 1:
        raise ValueError("selected DataCite proof is missing or ambiguous")
    proof = next(iter(candidates.values()))
    fingerprint = _NativeDataCiteProofFingerprint(
        kind="native_datacite_doi_proof",
        requested_doi=proof["requested_doi"],
        request_url=proof["request_url"],
        http_status=proof["http_status"],
        response_sha256=proof["response_sha256"],
    )
    return proof, fingerprint


def _citation(reference):
    raw = reference.get("raw_entry")
    if isinstance(raw, str) and venue._BIBTEX_TYPE.match(raw):
        fields = venue._read_closed_bibtex_fields(raw)
        parsed = venue._citation_fields(reference, stored=True)
        if fields and parsed:
            cited_venue = venue._literal(fields, "booktitle")
            if isinstance(cited_venue, str) and cited_venue.strip():
                _check_cited_venue_projections(reference, cited_venue)
                return {key: parsed[key] for key in ("title", "authors", "year", "doi")} | {"venue": cited_venue}
        raise ValueError("BibTeX citation is not source attested")
    bibliography = _explicit_bibliography(reference)
    raw = reference["raw_entry"]
    parsed = _verified_advisory_parse(reference, raw)
    if bibliography is None and parsed:
        # Persisted references omit transient authors/booktitle projections.
        # The source-spanned native Parse remains the attestation; do not
        # manufacture those projections merely to satisfy another matcher.
        fields = parsed["fields"]
        cited_venue = (fields.get("booktitle") or fields.get("journal") or {}).get("value")
        title = (fields.get("title") or {}).get("value")
        authors = (fields.get("authors") or {}).get("value")
        declared_doi = (fields.get("doi") or {}).get("value")
        doi = venue._doi(declared_doi)
        if (not isinstance(cited_venue, str) or not isinstance(title, str)
                or not primary.titles_match(title, reference.get("title", ""))
                or type(authors) is not list or not authors
                or reference.get("authors") is not None
                and not venue._author_lists_compatible(authors, reference["authors"])
                or declared_doi not in (None, "") and doi is None
                or reference.get("doi") not in (None, "") and venue._doi(reference["doi"]) is None
                or venue._doi(reference.get("doi")) != venue._doi(doi)):
            raise ValueError("citation fields are not source attested")
    elif bibliography is not None:
        cited_venue, title, authors, doi = bibliography
    else:
        raise ValueError("citation is not source attested")
    _check_cited_venue_projections(reference, cited_venue)
    year = ((parsed or {}).get("fields", {}).get("year") or {}).get("value")
    if type(year) is not int or type(reference.get("year")) is not int or year != reference["year"]:
        raise ValueError("citation year is not source attested")
    return {"title": title, "authors": authors, "venue": cited_venue, "year": year, "doi": doi or None}


def _check_cited_venue_projections(reference, literal):
    from .doi_venue_observation import _shares_series

    for key in ("venue", "booktitle", "journal"):
        projected = reference.get(key)
        if projected not in (None, "") and (
            not isinstance(projected, str) or venue._norm(projected) != venue._norm(literal)
            and not _shares_series(projected, {literal})
        ):
            raise ValueError("cited venue projection disagrees with literal source")


def _registration(capture, selected):
    from core.resolve.providers.datacite import _native_doi_record_from_proof, _native_doi_request_url

    native_proof = selected.native_proof
    url = native_proof["request_url"] if native_proof is not None else _native_doi_request_url(selected.doi)
    body = _capture(capture, url, registration=True)
    if native_proof is not None:
        if (capture["http_status"] != native_proof["http_status"]
                or body.decode("utf-8", "strict") != native_proof["response_body"]
                or capture["body_sha256"] != selected.native_fingerprint.response_sha256):
            raise ValueError("DataCite source body differs from the selected native proof")
        record = _native_doi_record_from_proof(
            native_proof, expected_doi=native_proof["requested_doi"],
        )
    else:
        record = _native_doi_record_from_proof({
            "version": 1, "requested_doi": selected.doi, "request_url": url, "http_status": 200,
            "response_body": body.decode("utf-8", "strict"), "response_sha256": capture["body_sha256"],
        }, expected_doi=selected.doi)
    attrs = record["attributes"]
    relationships = record.get("relationships") or {}
    if (attrs.get("publisher") != "arXiv"
            or (relationships.get("client", {}).get("data") or {}).get("id") != "arxiv.content"):
        raise ValueError("not an arXiv-supplied registration")
    arxiv_ids = [r.get("identifier") for r in attrs.get("identifiers", []) if r.get("identifierType") == "arXiv"]
    arxiv_ids += [r.get("alternateIdentifier") for r in attrs.get("alternateIdentifiers", []) if r.get("alternateIdentifierType") == "arXiv"]
    if not arxiv_ids or any(value != selected.arxiv_id for value in arxiv_ids):
        raise ValueError("registration lacks the exact arXiv ID")
    titles = attrs.get("titles") or []
    abstracts = [r["description"] for r in attrs.get("descriptions", []) if r.get("descriptionType") == "Abstract"]
    creators = attrs.get("creators") or []
    if len(titles) != 1 or len(abstracts) != 1 or not creators:
        raise ValueError("ambiguous registration content")
    names = _datacite_creator_names(creators)
    return titles[0]["title"], names, abstracts[0], creators


def _datacite_creator_names(creators):
    if not isinstance(creators, list) or not creators:
        raise ValueError("selected DataCite byline is missing")
    names = []
    for creator in creators:
        if not isinstance(creator, dict):
            raise ValueError("invalid DataCite creator")
        name = (f"{creator['givenName']} {creator['familyName']}"
                if creator.get("givenName") and creator.get("familyName") else creator["name"])
        literal = creator.get("name")
        if literal is not None:
            pieces = literal.split(",") if isinstance(literal, str) else []
            literal_name = " ".join(reversed([piece.strip() for piece in pieces])) if len(pieces) == 2 and all(p.strip() for p in pieces) else literal
            if not venue._author_lists_compatible([literal_name], [name]):
                raise ValueError("registration creator representations disagree")
        names.append(name)
    return names


class _PublisherPage(primary._PublicationPage):
    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == "h1":
            section = primary._Section(tag)
            self.sections.setdefault("visible_title", []).append(section)
            self.active.append(section)


def _publication(capture):
    url = capture.get("request_url") if type(capture) is dict else None
    match = _PMLR.fullmatch(url) if isinstance(url, str) else None
    if match is None:
        raise ValueError("not a canonical PMLR article")
    page = _PublisherPage(_capture(capture, url))
    if page.one("citation_publisher") != "PMLR" or page.one("citation_abstract_html_url") != url:
        raise ValueError("publisher record identity differs")
    from datetime import date

    publication_date = page.one("citation_publication_date")
    date_value = date.fromisoformat(publication_date.replace("/", "-"))
    conference = page.one("citation_conference_title")
    info = " ".join(page.section("info").text.split())
    # Coordinate agreement is internal to this publisher record, independent
    # of the possibly incorrect citation year or conference.
    coordinate = re.fullmatch(
        rf"Proceedings of (?:the )?(?:\d+(?:st|nd|rd|th) )?{re.escape(conference)},\s*"
        rf"PMLR\s+{match[1]}:\s*(\d+[-–]\d+),\s*{date_value.year}\.", info, re.I,
    )
    if coordinate is None:
        raise ValueError("publisher edition coordinates disagree")
    first, last = re.split(r"[-–]", coordinate[1])
    if int(first) > int(last):
        raise ValueError("reversed publisher page range")
    for field, expected in (("citation_firstpage", first), ("citation_lastpage", last),
                            ("citation_inbook_title", conference)):
        if field in page.meta and primary._title(page.one(field)) != primary._title(expected):
            raise ValueError("publisher metadata and visible edition disagree")
    title = page.one("citation_title")
    if "visible_title" in page.sections and not primary.titles_match(page.section("visible_title").text, title):
        raise ValueError("publisher visible and metadata titles disagree")
    if page.canonical and page.canonical != [url]:
        raise ValueError("publisher canonical URL disagrees")
    byline, visible = page.bylines(linked=False)
    return {
        "url": url, "title": title, "authors": byline,
        "venue": conference, "year": date_value.year, "volume": int(match[1]), "pages": coordinate[1],
    }, visible, page.section("abstract").text


class _NeurIPSPage(primary._PublicationPage):
    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        name = None
        if tag == "h1" and "paper-title" in classes:
            name = "visible_title"
        elif tag == "p" and "paper-authors" in classes:
            name = "authors"
        elif tag == "p" and "paper-abstract" in classes:
            name = "abstract"
        elif tag == "p" and "paper-meta" in classes:
            name = "paper_meta"
        if name is not None:
            section = primary._Section(tag)
            self.sections.setdefault(name, []).append(section)
            self.active.append(section)


def _neurips_publication(capture):
    from core.resolve.providers import neurips as neurips_provider

    url = capture.get("request_url") if type(capture) is dict else None
    route = neurips_provider._official_route_identity(url)
    if route is None:
        raise ValueError("not a canonical NeurIPS article")
    page = _NeurIPSPage(_capture(capture, url))
    if page.one("citation_journal_title") != _NEURIPS_VENUE:
        raise ValueError("publisher record is not a NeurIPS Main paper")
    title = page.one("citation_title")
    if not primary.titles_match(page.section("visible_title").text, title):
        raise ValueError("NeurIPS visible and metadata titles disagree")
    metadata_authors = page.meta.get("citation_author") or []
    visible_authors = [name.strip() for name in page.section("authors").text.split(",")]
    if (not metadata_authors or any(not isinstance(name, str) or not name.strip() for name in metadata_authors)
            or not venue._author_lists_compatible(metadata_authors, visible_authors)):
        raise ValueError("NeurIPS metadata and complete visible byline disagree")
    publication_date = page.one("citation_publication_date")
    date_match = re.fullmatch(r"(\d{4})(?:-\d{2}-\d{2})?", publication_date)
    if date_match is None:
        raise ValueError("NeurIPS publication date is invalid")
    year = int(date_match[1])
    volume_text = page.one("citation_volume")
    first, last = page.one("citation_firstpage"), page.one("citation_lastpage")
    if not volume_text.isdecimal() or not first.isdecimal() or not last.isdecimal():
        raise ValueError("NeurIPS coordinates are invalid")
    volume, first_page, last_page = int(volume_text), int(first), int(last)
    if volume < 1 or first_page > last_page:
        raise ValueError("NeurIPS coordinates are reversed or empty")
    visible_edition = " ".join(page.section("paper_meta").text.split())
    expected_edition = f"{_NEURIPS_VENUE} {volume} (NeurIPS {year})"
    if visible_edition != expected_edition:
        raise ValueError("NeurIPS visible edition and metadata disagree")
    pdf_url = page.one("citation_pdf_url")
    if (pdf_url != neurips_provider._paper_url(url)
            or neurips_provider._official_route_identity(pdf_url, pdf=True) != route):
        raise ValueError("NeurIPS page does not identify its exact official PDF")
    anchors = neurips_provider._AnchorHrefParser()
    anchors.feed(capture["body"].decode("utf-8", "strict"))
    anchors.close()
    visible_pdf_anchors = [
        urljoin(url, href)
        for href in anchors.hrefs
        if neurips_provider._official_route_identity(urljoin(url, href), pdf=True) is not None
    ]
    if not visible_pdf_anchors or set(visible_pdf_anchors) != {pdf_url}:
        raise ValueError("NeurIPS metadata PDF URL is not the visible official PDF anchor")
    if page.canonical and page.canonical != [url]:
        raise ValueError("NeurIPS canonical URL disagrees")
    authors = [name.strip() for name in metadata_authors]
    return {
        "url": url, "title": title, "authors": authors,
        "venue": _NEURIPS_VENUE, "year": year, "volume": volume,
        "pages": f"{first_page}-{last_page}",
    }, visible_authors, page.section("abstract").text


def _exact_neurips_catalog_record(catalog_capture, title, authors, year):
    from core.resolve.providers import neurips as neurips_provider

    index_url = catalog_capture.get("request_url") if type(catalog_capture) is dict else None
    body = catalog_capture.get("body") if type(catalog_capture) is dict else None
    if (type(catalog_capture) is not dict or type(body) is not str
            or catalog_capture.get("http_status") != 200
            or type(catalog_capture.get("http_status")) is not int
            or index_url != f"https://proceedings.neurips.cc/paper/{year}"):
        return None
    records = {}
    for entry in neurips_provider._parse_index_entries(body):
        url = urljoin(index_url.rstrip("/") + "/", entry.get("href") or "")
        route = neurips_provider._official_route_identity(url)
        raw_authors = entry.get("authors")
        authors_from_index = (
            [name.strip() for name in raw_authors.split(",")]
            if isinstance(raw_authors, str) else None
        )
        if (route is None or route[0] != year
                or not _same_cited_title(title, entry.get("title"))
                or not _same_cited_author_lists(authors, authors_from_index)):
            continue
        prior = records.get(route)
        item = (url, entry)
        if prior is not None and prior[1] != entry:
            return None
        records.setdefault(route, item)
    if len(records) != 1:
        return None
    return next(iter(records.values()))


def _alternate_relation_selected(reference, resolution):
    cited = _citation(reference)
    doi = cited.get("doi")
    identifier = resolution.get("resolved_identifier") if type(resolution) is dict else None
    match = _ARXIV.fullmatch(doi.casefold()) if isinstance(doi, str) else None
    if (not isinstance(doi, str) or match is None
            or type(identifier) is not dict or identifier.get("type") != "doi"
            or str(identifier.get("value") or "").casefold() != doi.casefold()):
        raise ValueError("alternate-title relation has no citation-bound arXiv DOI")
    if (resolution.get("doi") not in (None, "")
            and str(resolution["doi"]).casefold() != doi.casefold()):
        raise ValueError("selected DOI projection differs from the citation")
    identifiers = resolution.get("identifiers") or {}
    if (type(identifiers) is not dict
            or identifiers.get("doi") is not None
            and str(identifiers["doi"]).casefold() != doi.casefold()
            or any(
                identifiers.get(key) not in (None, match[1])
                for key in ("arxiv", "arxiv_id")
            )):
        raise ValueError("selected DOI or arXiv identifier projections disagree")
    receipt = resolution.get("selected_metadata_receipt")
    if receipt is not None:
        if type(receipt) is not dict:
            raise ValueError("selected metadata receipt differs from the citation DOI")
        receipt_identity = receipt.get("record_identity")
        if receipt_identity is not None and (
            type(receipt_identity) is not dict
            or receipt_identity.get("scheme") != "doi"
            or str(receipt_identity.get("value") or "").casefold() != doi.casefold()
        ):
            raise ValueError("selected metadata receipt differs from the citation DOI")
        receipt_identifiers = receipt.get("selected_identifiers")
        if type(receipt_identifiers) is list and any(
            type(item) is dict and (
                item.get("scheme") == "doi"
                and item.get("value") is not None
                and str(item["value"]).casefold() != doi.casefold()
                or item.get("scheme") == "arxiv_id"
                and item.get("value") is not None
                and item["value"] != match[1]
            )
            for item in receipt_identifiers
        ):
            raise ValueError("selected metadata receipt DOI or arXiv identifiers disagree")
    proof, fingerprint = _selected_datacite_proof(resolution, doi)
    from core.resolve.providers.datacite import _native_doi_record_from_proof

    record = _native_doi_record_from_proof(proof, expected_doi=doi)
    attributes = record.get("attributes") or {}
    if (attributes.get("types", {}).get("resourceTypeGeneral") != "Preprint"
            or type(attributes.get("publicationYear")) is not int
            or attributes["publicationYear"] < 1
            or type(attributes.get("relatedIdentifiers")) is not list):
        raise ValueError("DataCite registration is not a typed preprint record")
    selected = _SelectedWork(
        doi=doi.casefold(), arxiv_id=match[1], receipt=None,
        selected_title="", selected_authors=None,
        native_proof=proof, native_fingerprint=fingerprint,
    )
    return cited, selected, attributes


def _alternate_receipt_digest(doi, registration_sha256):
    return _digest({
        "scheme": "doi", "value": doi,
        "native_datacite_registration_sha256": registration_sha256,
    })


def qualify_publisher_linked_pdf_relation(
    reference, resolution, registration_capture, publisher_capture, pdf_capture,
):
    """Qualify the native preprint/page/linked-PDF relation without selection."""
    try:
        cited, selected, attributes = _alternate_relation_selected(reference, resolution)
        registration_title, registration_authors, _abstract, creators = _registration(
            registration_capture, selected,
        )
        if not _same_frontmatter_title(registration_title, registration_title):
            return None
        if (not creators or len(creators) != len(registration_authors)
                or any(
                    type(creator) is not dict
                    or creator.get("nameType") != "Personal"
                    or not isinstance(creator.get("name"), str)
                    or not isinstance(creator.get("givenName"), str)
                    or not isinstance(creator.get("familyName"), str)
                    or not _same_complete_author_lists(
                        [creator.get("name")],
                        [f"{creator.get('givenName')} {creator.get('familyName')}"],
                    )
                    for creator in creators
                )):
            return None
        publication, visible_authors, _published_abstract = _neurips_publication(
            publisher_capture,
        )
        from core.resolve.evidence.publisher_pdf import _extract_pdf_frontmatter

        pdf_body = _capture(
            pdf_capture,
            _pdf_url_from_publisher_capture(publisher_capture),
        )
        pdf_title, pdf_authors, footer_venue, footer_year, _footer_ordinal = (
            _extract_pdf_frontmatter(pdf_body)
        )
        cited_authors = cited["authors"]
        if (not _same_cited_title(cited["title"], publication["title"])
                or not _same_frontmatter_title(registration_title, pdf_title)
                or _same_cited_title(cited["title"], pdf_title)
                or cited["year"] != publication["year"]
                or cited["year"] != footer_year
                or footer_venue != _NEURIPS_FOOTER_VENUE
                or not doi_venue._shares_series(
                    _cited_neurips_series(cited["venue"]), {publication["venue"]},
                )
                or not all(
                    _same_cited_author_lists(cited_authors, authors)
                    for authors in (
                        publication["authors"], visible_authors,
                        registration_authors, pdf_authors,
                    )
                )):
            return None
        sources = [
            {"role": role, **{key: item[key] for key in _CAPTURE if key != "body"}}
            for role, item in (
                ("preprint_registration", registration_capture),
                ("publisher_record", publisher_capture),
                ("publisher_pdf", pdf_capture),
            )
        ]
        observation = {
            "version": 2,
            "status": "published_edition_documented",
            "selected_identity": {"scheme": "doi", "value": selected.doi},
            "selected_receipt_sha256": _alternate_receipt_digest(
                selected.doi, registration_capture["body_sha256"],
            ),
            "reference_sha256": _reference_digest(reference),
            "cited": cited,
            "publication": publication,
            "sources": sources,
            "binding_basis": _ALTERNATE_TITLE_BASIS,
        }
        return validate_observation(observation)
    except (AttributeError, KeyError, TypeError, ValueError, UnicodeError):
        return None


def _pdf_url_from_publisher_capture(capture):
    from core.resolve.providers import neurips as neurips_provider

    url = capture.get("request_url") if type(capture) is dict else None
    if neurips_provider._official_route_identity(url) is None:
        raise ValueError("publisher page URL is not an official NeurIPS route")
    return neurips_provider._paper_url(url)


def _neurips_catalog_leads(catalogs, title, authors):
    from core.resolve.providers import neurips as neurips_provider

    def byline_names(value):
        if (not isinstance(value, str)
                or re.search(r"\bet\s+al\.?|\band\s+others\b|\.\.\.|…|\banonymous\b", value, re.I)):
            return None
        names = [name.strip() for name in value.split(",")]
        return names if names and all(names) else None

    def compatible(left, right):
        left_authors = byline_names(left[1])
        right_authors = byline_names(right[1])
        return bool(
            isinstance(left[0], str) and isinstance(right[0], str)
            and primary.titles_match(left[0], right[0])
            and left_authors is not None and right_authors is not None
            and venue._author_lists_compatible(left_authors, right_authors)
        )

    records = {}
    observed_urls = {}
    conflicts = set()
    for catalog in catalogs:
        if type(catalog) is not dict:
            continue
        index_url = catalog.get("request_url")
        body = catalog.get("body")
        try:
            parsed = urlsplit(index_url)
            port = parsed.port
        except (TypeError, ValueError):
            continue
        if (parsed.scheme != "https" or parsed.hostname != "proceedings.neurips.cc"
                or port is not None or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment
                or re.fullmatch(r"/paper/\d{4}", parsed.path) is None
                or catalog.get("http_status") != 200 or type(body) is not str):
            continue
        for entry in neurips_provider._parse_index_entries(body):
            observed_url = urljoin(index_url.rstrip("/") + "/", entry.get("href") or "")
            route = neurips_provider._official_route_identity(observed_url)
            if route is None:
                continue
            observed_urls.setdefault(route, set()).add(observed_url)
            current = (entry.get("title"), entry.get("authors"))
            observations = records.setdefault(route, [])
            if current in observations:
                continue
            if any(not compatible(prior, current) for prior in observations):
                conflicts.add(route)
            observations.append(current)

    matches = []
    for route, observations in records.items():
        if route in conflicts:
            continue
        qualifies = True
        for candidate_title, raw_authors in observations:
            candidate_authors = byline_names(raw_authors)
            if (not isinstance(candidate_title, str) or not primary.titles_match(candidate_title, title)
                    or candidate_authors is None
                    or not venue._author_lists_compatible(candidate_authors, authors)):
                qualifies = False
                break
        if qualifies:
            # Group aliases for conflict checks, but request only a URL that
            # the catalog actually supplied; never fabricate a transport alias.
            matches.append(min(observed_urls[route], key=lambda url: (
                "/paper_files/paper/" not in url, url,
            )))
    return matches if len(matches) == 1 else []


def _role_safe_author_tokens(name, given, family):
    if (not isinstance(given, str) or not given.strip()
            or not isinstance(family, str) or not family.strip()
            or _ROLE_COMPONENT.fullmatch(given) is None
            or _ROLE_COMPONENT.fullmatch(family) is None):
        return None
    name_tokens = venue._author_tokens(name)
    role_tokens = venue._author_tokens(f"{given} {family}")
    if (name_tokens is None or len(name_tokens) != 2
            or role_tokens is None or len(role_tokens) != 2
            or role_tokens != name_tokens):
        return None
    return role_tokens


def _structured_author_records_match_names(
    names, records, *, given_key, family_key, require_complete, name_key="name",
):
    if type(names) not in {list, tuple} or type(records) not in {list, tuple} or len(names) != len(records):
        return False
    for name, record in zip(names, records):
        if type(record) is not dict:
            return False
        if name_key is not None and record.get(name_key) not in (None, name):
            return False
        if require_complete and "nameType" in record and record["nameType"] != "Personal":
            return False
        has_given, has_family = given_key in record, family_key in record
        if has_given != has_family or require_complete and not (has_given and has_family):
            return False
        if has_given:
            if _role_safe_author_tokens(name, record[given_key], record[family_key]) is None:
                return False
    return True


def _edition_byline_lists_compatible(
    left, right, *, selected_names=None, selected_records=None,
    registration_names=None, registration_creators=None,
):
    """Use the existing comparison first, then allow one narrow given-name hyphen variant.

    This fallback is limited to documentary published-edition binding. Native
    resolution, identity admission, Parse, and general author matching keep the
    existing stricter comparison.
    """
    if venue._author_lists_compatible(left, right):
        return True
    if (type(left) not in {list, tuple} or type(right) not in {list, tuple}
            or not left or len(left) != len(right)):
        return False
    if selected_records is not None and (
        selected_names not in (left, right)
        or not _structured_author_records_match_names(
            selected_names, selected_records, given_key="given", family_key="family",
            require_complete=False,
        )
    ):
        return False
    if registration_names is not None and registration_names in (left, right) and not _structured_author_records_match_names(
        registration_names, registration_creators, given_key="givenName", family_key="familyName",
        require_complete=True, name_key=None,
    ):
        return False

    left_tokens = [venue._author_tokens(name) for name in left]
    right_tokens = [venue._author_tokens(name) for name in right]
    if any(tokens is None or len(tokens) != 2 for tokens in left_tokens + right_tokens):
        return False

    def given_without_hyphen(given):
        if given.count("-") != 1:
            return None
        first, second = given.split("-")
        if (re.fullmatch(r"[a-z]{2,}", first) is None
                or re.fullmatch(r"[a-z]{2,}", second) is None):
            return None
        return first + second

    def canonical_given(given):
        return given_without_hyphen(given) or given

    left_keys = [(canonical_given(tokens[0]), tokens[1]) for tokens in left_tokens]
    right_keys = [(canonical_given(tokens[0]), tokens[1]) for tokens in right_tokens]
    if len(set(left_keys)) != len(left_keys) or len(set(right_keys)) != len(right_keys):
        return False

    for (left_given, left_family), (right_given, right_family) in zip(left_tokens, right_tokens):
        if left_family != right_family:
            return False
        if left_given == right_given:
            continue
        left_joined, right_joined = given_without_hyphen(left_given), given_without_hyphen(right_given)
        if (left_joined is not None and "-" not in right_given and right_given == left_joined
                or right_joined is not None and "-" not in left_given and left_given == right_joined):
            continue
        return False
    return True


def qualify_published_edition(reference, resolution, registration_capture, publisher_captures):
    """Return documentary corroboration; never change a native result.

    Distinct qualifying publisher records remain ambiguous. Candidate URLs
    are leads only and do not establish a publication relationship themselves.
    """
    try:
        publisher_captures = list(publisher_captures)
        selected = _selection(resolution)
        native_neurips_profile = selected.native_proof is not None
        cited = _citation(reference)
        if cited["doi"] not in (None, selected.doi):
            return None
        title, authors, abstract, registration_creators = _registration(registration_capture, selected)
        if (not primary.titles_match(title, selected.selected_title)
                or not primary.titles_match(title, cited["title"])):
            return None
        selected_authors = selected.selected_authors or authors
        candidates = {}
        candidate_captures = {}
        publisher_records = []
        openreview_records = {}
        conflicting_note_ids = set()
        for capture in publisher_captures:
            request = _openreview_request(capture.get("request_url") if type(capture) is dict else None)
            if request is not None:
                if native_neurips_profile:
                    continue
                try:
                    notes = _openreview_notes(capture)
                except (AttributeError, KeyError, TypeError, ValueError, UnicodeError):
                    continue
                capture_key = (capture["request_url"], capture["body_sha256"], capture["final_url"] or "")
                for note in notes:
                    note_id = note["id"]
                    note_key = json.dumps(note, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                    prior = openreview_records.get(note_id)
                    if prior is None:
                        openreview_records[note_id] = {
                            "note": note, "note_key": note_key, "capture": capture, "capture_key": capture_key,
                        }
                    elif prior["note_key"] != note_key:
                        conflicting_note_ids.add(note_id)
                    elif capture_key < prior["capture_key"]:
                        # Keep one complete authentic response, with a stable transport receipt.
                        openreview_records[note_id] = {
                            "note": note, "note_key": note_key, "capture": capture, "capture_key": capture_key,
                        }
                continue
            try:
                url = capture.get("request_url") if type(capture) is dict else None
                if native_neurips_profile:
                    publication, visible, published_abstract = _neurips_publication(capture)
                elif isinstance(url, str) and _PMLR.fullmatch(url):
                    publication, visible, published_abstract = _publication(capture)
                else:
                    continue
                publisher_records.append((capture, publication, visible, published_abstract))
            except (AttributeError, KeyError, TypeError, ValueError, UnicodeError):
                continue

        for note_id, record in openreview_records.items():
            if note_id in conflicting_note_ids:
                continue
            try:
                publication = _openreview_publication(record["note"])
            except (AttributeError, KeyError, TypeError, ValueError, UnicodeError):
                continue
            if publication is not None:
                publisher_records.append((record["capture"], *publication))

        for capture, publication, visible, published_abstract in publisher_records:
            bylines = (authors, selected_authors, cited["authors"], publication["authors"], visible)
            selected_author_records = resolution.get("matched_author_records")
            if selected_author_records is None and selected.receipt is not None:
                selected_author_records = selected.receipt["author_projection"]["records"]
            byline_match = all(
                _edition_byline_lists_compatible(
                    bylines[left_index], bylines[right_index],
                    selected_names=selected_authors if 1 in (left_index, right_index) else None,
                    selected_records=selected_author_records if 1 in (left_index, right_index) else None,
                    registration_names=authors if 0 in (left_index, right_index) else None,
                    registration_creators=registration_creators if 0 in (left_index, right_index) else None,
                )
                for left_index, right_index in combinations(range(len(bylines)), 2)
            )
            if (not primary.titles_match(title, publication["title"])
                    or not byline_match
                    or not primary._shared_research_content(title, abstract, published_abstract)):
                continue
            sources = [
                {"role": role, **{k: value for k, value in source.items() if k != "body"}}
                for role, source in (("preprint_registration", registration_capture), ("publisher_record", capture))
            ]
            observation = {
                "version": 2, "status": "published_edition_documented",
                "selected_identity": {"scheme": "doi", "value": selected.doi},
                "selected_receipt_sha256": _digest(selected.receipt), "reference_sha256": _reference_digest(reference),
                "cited": cited, "publication": publication, "sources": sources, "binding_basis": _BASIS,
            }
            existing = candidates.get(publication["url"])
            if existing is not None and existing != observation:
                return {"version": 2, "status": "ambiguous_published_edition"}
            candidates[publication["url"]] = observation
            candidate_captures[publication["url"]] = capture
        if len(candidates) > 1:
            return {"version": 2, "status": "ambiguous_published_edition"}
        observation = next(iter(candidates.values()), None)
        if observation is not None and len(publisher_captures) > 1:
            # Only this complete publisher response is persisted. It must be
            # sufficient on its own: discarded snapshots cannot silently
            # supply disambiguation that disappears when the DB is reopened.
            source = candidate_captures[observation["publication"]["url"]]
            if qualify_published_edition(reference, resolution, registration_capture, [source]) != observation:
                return None
        return observation
    except (AttributeError, KeyError, TypeError, ValueError, UnicodeError):
        return None


def validate_observation(value):
    """Validate the closed stored DTO; proof verification remains mandatory."""
    if value is None:
        return None
    if (type(value) is not dict or set(value) != _KEYS or type(value["version"]) is not int
            or value["version"] != 2 or value["status"] != "published_edition_documented"
            or value["binding_basis"] not in {_BASIS, _ALTERNATE_TITLE_BASIS}):
        raise ValueError("invalid published edition observation")
    for key in ("selected_receipt_sha256", "reference_sha256"):
        if type(value[key]) is not str or not _HASH.fullmatch(value[key]):
            raise ValueError("invalid observation binding digest")
    if (type(value["selected_identity"]) is not dict or set(value["selected_identity"]) != {"scheme", "value"}
            or value["selected_identity"]["scheme"] != "doi"
            or type(value["selected_identity"]["value"]) is not str
            or not _ARXIV.fullmatch(value["selected_identity"]["value"])):
        raise ValueError("invalid observation selected record")
    if type(value["cited"]) is not dict or set(value["cited"]) != {"title", "authors", "venue", "year", "doi"}:
        raise ValueError("invalid observation citation")
    publication = value["publication"]
    if type(publication) is not dict or set(publication) != {"url", "title", "authors", "venue", "year", "volume", "pages"}:
        raise ValueError("invalid documented publication")
    for record in (value["cited"], publication):
        if (any(type(record[k]) is not str or not record[k].strip() or "\x00" in record[k] for k in ("title", "venue"))
                or type(record["year"]) is not int or not 1 <= record["year"] <= 9999
                or type(record["authors"]) is not list or not record["authors"]
                or any(type(n) is not str or not n.strip() or "\x00" in n for n in record["authors"])):
            raise ValueError("invalid publication bibliographic fields")
    pmlr_publication = type(publication["url"]) is str and _PMLR.fullmatch(publication["url"])
    from core.resolve.providers import neurips as neurips_provider
    neurips_publication = (
        type(publication["url"]) is str
        and neurips_provider._official_route_identity(publication["url"]) is not None
    )
    openreview_id = _openreview_presentation_id(publication["url"])
    if pmlr_publication or neurips_publication:
        if (type(publication["volume"]) is not int or publication["volume"] < 1
                or type(publication["pages"]) is not str
                or not re.fullmatch(r"\d+[-–]\d+", publication["pages"])):
            raise ValueError("invalid PMLR publication coordinates")
        if neurips_publication and publication["venue"] != _NEURIPS_VENUE:
            raise ValueError("invalid NeurIPS publication venue")
    elif openreview_id is not None:
        if publication["volume"] is not None or publication["pages"] is not None:
            raise ValueError("OpenReview publication cannot claim PMLR coordinates")
    else:
        raise ValueError("invalid documented publication URL")
    sources = value["sources"]
    expected_roles = (
        ("preprint_registration", "publisher_record", "publisher_pdf")
        if value["binding_basis"] == _ALTERNATE_TITLE_BASIS
        else ("preprint_registration", "publisher_record")
    )
    if type(sources) is not list or len(sources) != len(expected_roles):
        raise ValueError("invalid observation proof roles")
    for source, role in zip(sources, expected_roles):
        if type(source) is not dict or set(source) != (_CAPTURE - {"body"}) | {"role"} or source["role"] != role:
            raise ValueError("invalid observation proof source")
        if (type(source["body_sha256"]) is not str or not _HASH.fullmatch(source["body_sha256"])
                or type(source["request_url"]) is not str or source["http_status"] != 200
                or type(source["http_status"]) is not int or source["complete"] is not True):
            raise ValueError("invalid observation proof metadata")
    registration, publisher = sources[:2]
    registration_prefix = "https://api.datacite.org/dois/"
    from core.resolve.providers.datacite import _native_doi_request_url
    registration_doi = (
        unquote(registration["request_url"][len(registration_prefix):])
        if registration["request_url"].startswith(registration_prefix) else ""
    )
    if (not registration_doi
            or _native_doi_request_url(registration_doi) != registration["request_url"]
            or registration_doi.casefold() != value["selected_identity"]["value"].casefold()
            or registration["final_url"] not in (None, registration["request_url"])):
        raise ValueError("invalid observation registration URL")
    if value["binding_basis"] == _ALTERNATE_TITLE_BASIS:
        if (not neurips_publication
                or publisher["request_url"] != publication["url"]
                or publisher["final_url"] != publication["url"]):
            raise ValueError("invalid alternate-title publisher proof URL")
        from core.resolve.providers import neurips as neurips_provider

        pdf_source = sources[2]
        expected_pdf_url = neurips_provider._paper_url(publication["url"])
        if (pdf_source["request_url"] != expected_pdf_url
                or pdf_source["final_url"] != expected_pdf_url):
            raise ValueError("invalid publisher-linked PDF source URL")
    elif pmlr_publication:
        if publisher["request_url"] != publication["url"] or publisher["final_url"] != publication["url"]:
            raise ValueError("invalid PMLR publication proof URL")
    elif neurips_publication:
        if publisher["request_url"] != publication["url"] or publisher["final_url"] != publication["url"]:
            raise ValueError("invalid NeurIPS publication proof URL")
    else:
        request = _openreview_request(publisher["request_url"])
        if (request is None
                or request[0] == "note" and request[1] != openreview_id
                or publisher["final_url"] not in (None, publisher["request_url"])):
            raise ValueError("invalid OpenReview publication proof URL")
    return json.loads(json.dumps(value, ensure_ascii=False))


def validate_bound_observation(reference, resolution, observation, payloads):
    try:
        observation = validate_observation(observation)
        if observation is None or type(payloads) is not dict:
            return False
        sources = observation["sources"]
        if set(payloads) != {s["body_sha256"] for s in sources}:
            return False
        captures = [{k: v for k, v in source.items() if k != "role"} | {"body": payloads[source["body_sha256"]]} for source in sources]
        if observation["binding_basis"] == _ALTERNATE_TITLE_BASIS:
            return bool(
                _alternate_relation_context_is_valid(reference, resolution, observation)
                and qualify_publisher_linked_pdf_relation(
                reference, resolution, captures[0], captures[1], captures[2],
                ) == observation
            )
        return qualify_published_edition(reference, resolution, captures[0], captures[1:]) == observation
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return False


def _alternate_relation_context_is_valid(reference, resolution, observation):
    if (type(resolution) is not dict or resolution.get("status") != "resolved"
            or resolution.get("via") != "datacite"
            or resolution.get("resolution_basis") not in (None, "metadata_search")
            or observation["binding_basis"] != _ALTERNATE_TITLE_BASIS):
        return False
    identifier = resolution.get("resolved_identifier")
    if (type(identifier) is not dict or identifier.get("type") != "doi"
            or identifier.get("validated_via") != _ALTERNATE_TITLE_VALIDATED_VIA
            or str(identifier.get("value") or "").casefold()
            != observation["selected_identity"]["value"].casefold()):
        return False
    attempts = resolution.get("attempts")
    if type(attempts) is not list:
        return False
    from core.resolve.providers.datacite import DATACITE_NATIVE_DOI_PROOF_FIELD

    doi = observation["selected_identity"]["value"]
    native_attempts = [
        item for item in attempts
        if type(item) is dict
        and item.get("via") == "identifier_validation:datacite"
        and item.get("status") == "resolved"
        and item.get("identifier_type") == "doi"
        and str(item.get("identifier_value") or "").casefold() == doi.casefold()
        and DATACITE_NATIVE_DOI_PROOF_FIELD in item
    ]
    discovery_attempts = [
        item for item in attempts
        if type(item) is dict
        and item.get("via") == _ALTERNATE_TITLE_DISCOVERY_VIA
    ]
    if len(native_attempts) != 1 or len(discovery_attempts) != 1:
        return False
    attempt = native_attempts[0]
    discovery = discovery_attempts[0]
    try:
        selected_proof, _fingerprint = _selected_datacite_proof(resolution, doi)
        from core.resolve.decision import (
            _matching_doi_handle_attempt,
            _datacite_native_doi_decision_issue,
            _datacite_native_doi_evidence,
        )

        authority_attempt = _matching_doi_handle_attempt(doi, attempts)
        if authority_attempt is None or authority_attempt.get("status") != "resolved":
            return False
        profile, native_title, resource_type, issue = _datacite_native_doi_evidence(
            reference, doi, selected_proof,
        )
        if (issue != "DataCite DOI title is incompatible with the cited work"
                or profile is None or native_title is None
                or not isinstance(profile.get("title_overlap"), (int, float))
                or profile["title_overlap"] >= 0.85
                or resource_type != "Preprint"
                or attempt.get("matched_title") != native_title
                or attempt.get("metadata_match") != profile
                or resolution.get("matched_title") != native_title
                or resolution.get("metadata_match") is not None
                and resolution.get("metadata_match") != profile):
            return False
        issue, relation = _datacite_native_doi_decision_issue(
            reference,
            {**resolution, "matched_title": native_title, "metadata_match": profile},
            doi, profile, native_title, resource_type,
        )
        if issue is not None or relation is not None:
            return False
        cited = observation["cited"]
        expected_index_url = f"https://proceedings.neurips.cc/paper/{cited['year']}"
        return bool(
            discovery.get("status") == "resolved"
            and discovery.get("record_id") == observation["publication"]["url"]
            and discovery.get("http_status") == 200
            and _same_cited_title(cited["title"], discovery.get("matched_title"))
            and discovery.get("matched_year") == cited["year"]
            and discovery.get("reason")
            == f"unique exact-year NeurIPS catalog entry; catalog={expected_index_url}"
            and _same_cited_author_lists(
                cited["authors"], discovery.get("matched_authors"),
            )
        )
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return False


def publisher_linked_pdf_relation_admission_is_valid(reference, result, attempts=None):
    """Revalidate the specialized marker against its proof DTO and raw bodies."""
    if type(result) is not dict:
        return False
    supplied_attempts = attempts if type(attempts) is list else result.get("attempts")
    if type(supplied_attempts) is not list:
        return False
    resolution = {**result, "attempts": supplied_attempts}
    observation = resolution.get("published_edition_observation")
    payloads = resolution.get("published_edition_payloads")
    return bool(
        type(observation) is dict
        and observation.get("binding_basis") == _ALTERNATE_TITLE_BASIS
        and validate_bound_observation(reference, resolution, observation, payloads)
    )


def _native_proof_matches_observation(selected, observation):
    fingerprint = selected.native_fingerprint
    if fingerprint is None:
        return True
    try:
        source = observation["sources"][0]
        proof_body = selected.native_proof["response_body"].encode("utf-8")
        return bool(
            fingerprint.kind == "native_datacite_doi_proof"
            and source["role"] == "preprint_registration"
            and source["request_url"] == fingerprint.request_url
            and source["http_status"] == fingerprint.http_status
            and source["body_sha256"] == fingerprint.response_sha256
            and sha256(proof_body).hexdigest() == fingerprint.response_sha256
        )
    except (AttributeError, KeyError, TypeError, UnicodeError, RecursionError):
        return False


def observation_matches_context(reference, resolution, observation):
    """Check the current presentation context of an already verified receipt."""
    try:
        observation = validate_observation(observation)
        if observation and observation["binding_basis"] == _ALTERNATE_TITLE_BASIS:
            cited = _citation(reference)
            identifier = resolution.get("resolved_identifier") or {}
            return bool(
                identifier.get("validated_via") == _ALTERNATE_TITLE_VALIDATED_VIA
                and identifier.get("type") == "doi"
                and str(identifier.get("value") or "").casefold()
                == observation["selected_identity"]["value"].casefold()
                and observation["selected_identity"]
                == {"scheme": "doi", "value": cited["doi"]}
                and observation["selected_receipt_sha256"] == _alternate_receipt_digest(
                    observation["selected_identity"]["value"],
                    observation["sources"][0]["body_sha256"],
                )
                and observation["reference_sha256"] == _reference_digest(reference)
                and observation["cited"] == cited
            )
        selected = _selection(resolution)
        return bool(observation
                    and observation["selected_identity"] == {"scheme": "doi", "value": selected.doi}
                    and observation["selected_receipt_sha256"] == _digest(selected.receipt)
                    and _native_proof_matches_observation(selected, observation)
                    and observation["reference_sha256"] == _reference_digest(reference)
                    and observation["cited"] == _citation(reference))
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return False


def edition_data_differ(observation):
    """Compare cited and documented edition coordinates for presentation only."""
    try:
        value = validate_observation(observation)
        if value is None:
            return False
        cited, publication = value["cited"], value["publication"]
        if cited["year"] != publication["year"]:
            return True
        return not cited_venue_names_documented_edition(
            cited["venue"], publication["venue"], publication["url"],
        )
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return False


def published_edition_notice(reference, resolution, get, *, neurips_catalogs=()):
    """Corroborate existing selected-source publication leads after Resolve.

    The ordinary audited transport supplies these optional advisory requests.
    No candidate becomes an admitted identifier or replaces selected metadata.
    """
    try:
        selected = _selection(resolution)
        _citation(reference)
        links = []
        note_ids = set()
        if selected.native_proof is None:
            for key in ("fulltext_links", "auxiliary_fulltext_links"):
                for link in resolution.get(key) or []:
                    if isinstance(link, dict):
                        url = link.get("url")
                        if isinstance(url, str) and _PMLR.fullmatch(url):
                            links.append(url)
                        if key == "fulltext_links":
                            note_id = _openreview_lead_id(url)
                            if note_id is not None:
                                note_ids.add(note_id)
        urls = sorted(set(links))
        if selected.native_proof is not None:
            registration_body = selected.native_proof["response_body"].encode("utf-8")
            registration_capture = {
                "request_url": selected.native_fingerprint.request_url,
                "final_url": None,
                "http_status": selected.native_fingerprint.http_status,
                "complete": True,
                "body": registration_body,
                "body_sha256": selected.native_fingerprint.response_sha256,
            }
            selected_title, registration_authors, _abstract, _registration_creators = _registration(
                registration_capture, selected,
            )
            if not primary.titles_match(selected_title, selected.selected_title):
                return {}
            neurips_urls = _neurips_catalog_leads(
                neurips_catalogs, selected_title, registration_authors,
            )
        else:
            registration_capture = None
            neurips_urls = []
        if not urls and not note_ids and not neurips_urls:
            return {}
        captures = []
        if registration_capture is not None:
            captures.append(registration_capture)
        requests = [(url, venue._HTML_ACCEPT) for url in sorted(set(urls + neurips_urls))]
        requests.extend(
            (f"{_OPENREVIEW_API}?{urlencode({'id': note_id})}", "application/json")
            for note_id in sorted(note_ids)
        )
        if registration_capture is None:
            requests.insert(0, (
                "https://api.datacite.org/dois/" + quote(selected.doi),
                "application/vnd.api+json",
            ))
        for url, accept in requests:
            try:
                response = get(url, accept=accept)
            except (OSError, HTTPException, HTTPBodyLimitError, ProviderCooldownDeferred):
                if not captures:
                    return {}
                continue
            if (type(response) is not tuple or len(response) != 3 or response[0] != 200
                    or type(response[0]) is not int or type(response[1]) is not bytes or not response[1]):
                if not captures:
                    return {}
                continue
            captures.append({"request_url": url, "final_url": response[2], "http_status": 200,
                             "complete": True, "body": response[1], "body_sha256": sha256(response[1]).hexdigest()})
        observation = qualify_published_edition(reference, resolution, captures[0], captures[1:])
        if observation is None or observation["status"] != "published_edition_documented":
            return {}
        hashes = {s["body_sha256"] for s in observation["sources"]}
        return {"published_edition_observation": observation,
                "published_edition_payloads": {c["body_sha256"]: c["body"] for c in captures if c["body_sha256"] in hashes}}
    except (AttributeError, KeyError, OSError, TypeError, ValueError, UnicodeError, RecursionError):
        return {}
