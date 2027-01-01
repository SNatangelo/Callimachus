# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Corroborate an OpenAlex-selected arXiv work against official PMLR records."""

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from html.parser import HTMLParser
from itertools import combinations
import json
import re
import unicodedata

from core.selected_metadata_receipt import validate_selected_metadata_receipt
from core.resolve.providers import pmlr
from . import proceedings_venue as venue


_ARXIV_DOI = re.compile(r"10\.48550/arxiv\.(\d{4}\.\d{4,5})", re.ASCII)
_PMLR_ARTICLE = re.compile(r"https://proceedings\.mlr\.press/v(\d+)/[a-z0-9]+\.html")
_ICML = "International Conference on Machine Learning"


@dataclass
class _Section:
    tag: str
    depth: int = 1
    text: str = ""
    links: list[str] = field(default_factory=list)


class _PublicationPage(HTMLParser):
    def __init__(self, body: bytes):
        super().__init__()
        self.meta: dict[str, list[str | None]] = {}
        self.canonical = []
        self.sections: dict[str, list[_Section]] = {}
        self.active: list[_Section] = []
        self.anchor: list[str] | None = None
        source = body.decode("utf-8", "strict")
        if not source.rstrip().casefold().endswith("</html>"):
            raise ValueError("Incomplete publication page")
        self.feed(source)
        self.close()
        if self.active or self.anchor is not None:
            raise ValueError("Incomplete publication record")

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and "name" in attrs:
            self.meta.setdefault(attrs["name"], []).append(attrs.get("content"))
        if tag == "link" and attrs.get("rel") == "canonical":
            self.canonical.append(attrs.get("href"))
        for section in self.active:
            if tag == section.tag:
                section.depth += 1
        classes = (attrs.get("class") or "").split()
        name = None
        if tag in {"div", "span"} and "authors" in classes:
            name = "authors"
        elif tag == "div" and attrs.get("id") in {"abstract", "info"}:
            name = attrs["id"]
        if name is not None:
            section = _Section(tag)
            self.sections.setdefault(name, []).append(section)
            self.active.append(section)
        if tag == "a" and self.active and attrs.get("href"):
            self.anchor = []

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor is not None:
            for section in self.active:
                section.links.append("".join(self.anchor).strip())
            self.anchor = None
        for section in self.active[:]:
            if section.tag == tag:
                section.depth -= 1
                if section.depth == 0:
                    self.active.remove(section)

    def handle_data(self, data):
        for section in self.active:
            section.text += data
        if self.anchor is not None:
            self.anchor.append(data)

    def one(self, name: str) -> str:
        values = self.meta.get(name, [])
        if len(values) != 1 or not isinstance(values[0], str) or not values[0].strip():
            raise ValueError(f"Missing or ambiguous {name}")
        return values[0].strip()

    def section(self, name: str) -> _Section:
        sections = self.sections.get(name, [])
        if len(sections) != 1:
            raise ValueError(f"Missing or ambiguous {name} section")
        return sections[0]

    def bylines(self, *, linked: bool) -> tuple[list[str], list[str]]:
        names = self.meta.get("citation_author", [])
        byline = self.section("authors")
        if linked:
            visible = byline.links
            text, count = re.subn(r"^\s*Authors:\s*", "", byline.text, count=1)
            expected = ", ".join(" ".join(name.split()) for name in visible)
            if count != 1 or re.sub(r"\s*,\s*", ", ", " ".join(text.split())) != expected:
                raise ValueError("Unlinked or ambiguous author text")
        else:
            visible = [name.strip() for name in byline.text.split(",")]
        if not venue._author_lists_compatible(names, visible):
            raise ValueError("Publication metadata and complete visible byline disagree")
        return names, visible


def _title(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def titles_match(left: str, right: str) -> bool:
    """Compare work titles without erasing meaningful punctuation or symbols."""
    return _title(left) == _title(right)


def _tokens(text: str) -> tuple[str, ...]:
    scientific_text = unicodedata.normalize("NFKC", text).casefold().replace("−", "-")
    return tuple(re.findall(r"[\w%]+|[=<>+±≤≥]|-(?=\d)", scientific_text))


def _long_sentences(text: str) -> set[tuple[str, ...]]:
    sentences = (_tokens(sentence) for sentence in re.split(r"(?<=[.!?])(?:\s+|(?=[A-Z]))", text))
    return {tokens for tokens in sentences if len(tokens) >= 12}


def _shared_research_content(title: str, left: str, right: str) -> bool:
    if len(_long_sentences(left) & _long_sentences(right)) < 2:
        return False
    first, second = _tokens(left), _tokens(right)
    blocks = SequenceMatcher(None, first, second, autojunk=False).get_matching_blocks()
    if 2 * sum(block.size for block in blocks) <= max(len(first), len(second)):
        return False
    from core.resolve import sources

    words = _tokens(title)
    phrases = {pair for pair in zip(words, words[1:])
               if all(len(word) >= 4 and word not in sources._STOP for word in pair)}
    for block in blocks:
        if block.size < 12:
            continue
        shared = first[block.a:block.a + block.size]
        if phrases.intersection(zip(shared, shared[1:])):
            return True
    return False


def selected_preprint(result: dict) -> tuple[str, list[str]] | None:
    """Identify the selected metadata record without making a Resolve identity claim."""
    via = result.get("via")
    evidence = result.get("evidence_profile") or {}
    if not isinstance(evidence, dict):
        return None
    if isinstance(via, str) and via.startswith("fetch_repair:"):
        repair = evidence.get("fetch_repair")
        via = repair.get("original_via") if isinstance(repair, dict) else None
    if via != "openalex_search":
        return None
    if result.get("status") != "resolved" or result.get("retracted") or result.get("matched_venue"):
        return None
    adjudication = evidence.get("bibliographic_adjudication") or {}
    if (not isinstance(adjudication, dict) or adjudication.get("refutations")
            or adjudication.get("outcome") in {"refuted", "identified_with_errors"}):
        return None
    try:
        receipt = validate_selected_metadata_receipt(result.get("selected_metadata_receipt"))
    except (TypeError, ValueError):
        return None
    if not receipt or receipt["provider"] != "openalex" or receipt["selected_title"] != result.get("matched_title"):
        return None
    identity = receipt["record_identity"]
    match = _ARXIV_DOI.fullmatch(identity["value"].casefold()) if identity["scheme"] == "doi" else None
    if not match or receipt["venue_variants"] or receipt["selected_identifiers"] != [identity]:
        return None
    # The selected-record receipt is a lookup anchor. Reject inconsistent
    # native identifier claims even when the result itself has no admitted ID.
    resolver_identity = result.get("identity") or {}
    resolver_id = result.get("resolved_identifier") or {}
    identifiers = result.get("identifiers") or {}
    if not all(isinstance(record, dict) for record in (resolver_identity, resolver_id, identifiers)):
        return None
    if resolver_identity.get("is_strong") or resolver_identity.get("value"):
        if resolver_identity.get("scheme") != "doi" or venue._doi(resolver_identity.get("value")) != match[0]:
            return None
    if resolver_id and (resolver_id.get("type") != "doi" or venue._doi(resolver_id.get("value")) != match[0]):
        return None
    for doi in (result.get("doi"), identifiers.get("doi")):
        if doi is not None and venue._doi(doi) != match[0]:
            return None
    if any(identifiers.get(key) not in (None, match[1]) for key in ("arxiv", "arxiv_id")):
        return None
    authors = receipt["author_projection"]
    if (authors["source_field"] != "authorships" or not authors["projection_lossless"]
            or not authors["order_preserved"] or not authors["source_array_present"]
            or authors["records"] != result.get("matched_author_records")):
        return None
    names = [item["name"] for item in authors["records"]]
    return (match[1], names) if names else None


def _verify_documents(arxiv_body: bytes, published_body: bytes, article_url: str, year: int,
                      arxiv_id: str, matched_title: str, selected_authors: list[str],
                      extra_bylines: tuple[list[str], ...] = ()) -> bool:
    arxiv = _PublicationPage(arxiv_body)
    article = _PublicationPage(published_body)
    if arxiv.canonical != [f"https://arxiv.org/abs/{arxiv_id}"] or arxiv.one("citation_arxiv_id") != arxiv_id:
        return False
    identifier = _PMLR_ARTICLE.fullmatch(article_url)
    if (identifier is None or article.one("citation_publisher") != "PMLR"
            or article.one("citation_abstract_html_url") != article_url
            or _title(article.one("citation_conference_title")) != _title(_ICML)
            or not article.one("citation_publication_date").startswith(f"{year}/")):
        return False
    info = " ".join(article.section("info").text.split())
    if not re.fullmatch(
        rf"Proceedings of (?:the )?(?:\d+(?:st|nd|rd|th) )?{_ICML},\s*"
        rf"PMLR\s+{identifier[1]}:\s*\d+[-–]\d+,\s*{year}\.",
        info, re.I,
    ):
        return False
    title = arxiv.one("citation_title")
    bylines = (selected_authors, *arxiv.bylines(linked=True), *article.bylines(linked=False), *extra_bylines)
    # An omitted middle initial cannot reconcile two contradictory initials.
    return (
        _title(title) == _title(article.one("citation_title")) == _title(matched_title)
        and all(venue._author_lists_compatible(left, right) for left, right in combinations(bylines, 2))
        and _shared_research_content(title, arxiv.one("citation_abstract"), article.section("abstract").text)
    )


def validate_icml_evidence(body: bytes, documented: dict, catalog_body: bytes, consulted: dict,
                          reference: dict | None, result: dict) -> bool:
    """Bind the captured primary records and catalog to the current citation."""
    try:
        citation = venue._citation(reference, stored=True)
        selected = selected_preprint(result)
        if citation is None or selected is None:
            return False
        arxiv_id, authors = selected
        selected_doi = f"10.48550/arxiv.{arxiv_id}"
        if ((citation["venue"], citation["year"], citation["catalog"].url)
                != (consulted["venue"], consulted["year"], consulted["url"])
                or citation["doi"] not in (None, selected_doi)
                or not titles_match(citation["title"], result["matched_title"])):
            return False
        records = venue._parse_catalog(
            catalog_body, consulted["url"], consulted["venue"],
            consulted["year"], citation["catalog"],
        )
        if records is None or venue._catalog_candidate_exists(citation, records, selected_doi):
            return False
        fields = json.loads(body)
        if type(fields) is not dict or set(fields) != {"version", "arxiv_html", "pmlr_html"}:
            return False
        if type(fields["version"]) is not int or fields["version"] != 1:
            return False
        if any(type(fields[key]) is not str for key in ("arxiv_html", "pmlr_html")):
            return False
        return _verify_documents(
            fields["arxiv_html"].encode(), fields["pmlr_html"].encode(),
            documented["url"], documented["year"], arxiv_id, result["matched_title"], authors,
            extra_bylines=(citation["authors"],),
        )
    except (AttributeError, KeyError, TypeError, ValueError, UnicodeError):
        return False


def corroborate_icml(citation, result, selected, get):
    """Locate a unique main ICML article, then corroborate it from primary documents."""
    arxiv_id, authors = selected
    if not venue._author_lists_compatible(citation["authors"], authors):
        return None
    year = citation["year"]
    catalog = venue._get_bytes(get, pmlr.CATALOG_URL)
    if catalog is None:
        return None
    volumes = [
        entry for entry in pmlr._catalog_volumes(catalog[0].decode("utf-8", "strict"))
        if " ".join(entry["label"].split()) == f"Volume {entry['volume']} Proceedings of ICML {year}"
        and entry["url"] == f"https://proceedings.mlr.press/v{entry['volume']}"
    ]
    if len(volumes) != 1:
        return None
    volume = volumes[0]
    index_url = volume["url"] + "/"
    index = venue._get_bytes(get, index_url)
    if index is None:
        return None
    articles = []
    for entry in pmlr._paper_entries(index[0].decode("utf-8", "strict"), index_url, year):
        article_url = entry["landing"]
        match = _PMLR_ARTICLE.fullmatch(article_url)
        if match is None or int(match[1]) != volume["volume"] or not titles_match(entry["title"], citation["title"]):
            continue
        index_authors = [name.strip() for name in entry["authors"].split(",")]
        if venue._author_lists_compatible(citation["authors"], index_authors):
            articles.append((article_url, index_authors))
    if len(articles) != 1:
        return None
    article_url, index_authors = articles[0]
    landing = venue._get_bytes(get, article_url)
    arxiv = venue._get_bytes(get, f"https://arxiv.org/abs/{arxiv_id}") if landing else None
    if arxiv is None:
        return None
    if not _verify_documents(
        arxiv[0], landing[0], article_url, year, arxiv_id, result["matched_title"], authors,
        extra_bylines=(citation["authors"], index_authors),
    ):
        return None
    proof = json.dumps(
        {"version": 1, "arxiv_html": arxiv[0].decode("utf-8", "strict"),
         "pmlr_html": landing[0].decode("utf-8", "strict")},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode()
    return article_url, proof
